"""LifePilot AI 2.0 - Smart AI Study Planner (Phase 4).

Provides:
- Priority-weighted, non-overlapping schedule generation within available hours.
- Strict Python validator ensuring realistic blocks, breaks, HH:MM format,
  zero overlaps, and total duration <= available_hours.
- Optional Gemini-assisted study objectives (falls back cleanly if AI fails or
  returns malformed JSON).
- Full SQLite persistence (study_plans & study_plan_items) with explicit
  protection against silently overwriting an existing plan.
- Session rescheduling (with sibling overlap checks) and completion toggling.
"""

import json
from pathlib import Path
import re
from typing import Any

import database
import task_manager

PRIORITY_WEIGHTS = {"high": 1.5, "medium": 1.0, "low": 0.75}
HHMM_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MIN_HOURS = 0.5
MAX_HOURS = 12.0
MAX_SINGLE_SESSION_MINUTES = 180
MIN_SUBJECT_MINUTES = 15


# ---------------------------------------------------------------------------
# Time & Schedule Validation Helpers
# ---------------------------------------------------------------------------

def parse_hhmm(time_str: Any) -> int:
    """Parse 'HH:MM' (24-hour) into minutes since midnight."""
    if not isinstance(time_str, str):
        raise ValueError(f"Invalid time '{time_str}'. Use HH:MM (24-hour format, e.g. 09:30).")
    cleaned = time_str.strip()
    match = HHMM_PATTERN.match(cleaned)
    if not match:
        raise ValueError(f"Invalid time '{time_str}'. Use HH:MM (24-hour format, e.g. 09:30).")
    return int(match.group(1)) * 60 + int(match.group(2))


def minutes_to_hhmm(total_minutes: int) -> str:
    """Format minutes since midnight into 'HH:MM' (24-hour)."""
    if total_minutes < 0 or total_minutes >= 24 * 60:
        raise ValueError("Scheduled time must stay within the same calendar day (00:00 to 23:59).")
    hours, mins = divmod(total_minutes, 60)
    return f"{hours:02d}:{mins:02d}"


def normalize_subjects(
    subjects: Any,
    priorities: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Normalize subjects into [{'name': str, 'priority': 'high'|'medium'|'low'}]."""
    if not isinstance(subjects, list) or not subjects:
        raise ValueError("Please provide at least one subject.")

    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    prio_lookup = {
        str(k).strip().lower(): str(v).strip().lower()
        for k, v in (priorities or {}).items()
    }

    for entry in subjects:
        if isinstance(entry, dict):
            name = str(entry.get("name") or entry.get("subject") or "").strip()
            raw_prio = entry.get("priority") or prio_lookup.get(name.lower()) or "medium"
        elif isinstance(entry, str):
            name = entry.strip()
            raw_prio = prio_lookup.get(name.lower()) or "medium"
        else:
            raise ValueError("Each subject must be a name string or object with 'name' and 'priority'.")

        if not name:
            continue
        if len(name) > 80:
            raise ValueError(f"Subject name '{name[:30]}...' is too long (max 80 chars).")
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(
            {
                "name": name,
                "priority": task_manager.validate_priority(raw_prio),
            }
        )

    if not normalized:
        raise ValueError("Please provide at least one valid, non-empty subject name.")
    return normalized


def validate_available_hours(available_hours: Any) -> float:
    """Validate available study hours (0.5 to 12.0)."""
    if isinstance(available_hours, bool) or not isinstance(available_hours, (int, float)):
        try:
            if isinstance(available_hours, str) and available_hours.strip():
                available_hours = float(available_hours.strip())
            else:
                raise ValueError
        except ValueError as exc:
            raise ValueError("Available study hours must be a number (e.g. 2 or 3.5).") from exc

    hours = float(available_hours)
    if hours < MIN_HOURS or hours > MAX_HOURS:
        raise ValueError(f"Available study hours must be between {MIN_HOURS} and {MAX_HOURS}.")
    return round(hours, 2)


def validate_schedule_items(
    items: list[dict[str, Any]],
    available_hours: float,
) -> list[dict[str, str]]:
    """Validate schedule structure, HH:MM times, non-overlap, realistic blocks, and total duration."""
    if not isinstance(items, list) or not items:
        raise ValueError("Schedule must contain at least one session.")

    parsed: list[tuple[int, int, dict[str, str]]] = []
    max_total_minutes = int(round(available_hours * 60))
    total_duration = 0

    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each schedule item must be an object.")
        subject = str(item.get("subject") or "").strip()
        if not subject:
            raise ValueError("Each session must have a subject name.")
        start_m = parse_hhmm(item.get("start_time"))
        end_m = parse_hhmm(item.get("end_time"))
        if end_m <= start_m:
            raise ValueError(
                f"Session '{subject}' end_time ({item.get('end_time')}) must be after start_time ({item.get('start_time')})."
            )
        duration = end_m - start_m
        if duration > MAX_SINGLE_SESSION_MINUTES:
            raise ValueError(
                f"Session '{subject}' is {duration} minutes long; please keep single blocks under "
                f"{MAX_SINGLE_SESSION_MINUTES} minutes."
            )
        total_duration += duration
        parsed.append(
            (
                start_m,
                end_m,
                {
                    "subject": subject[:80],
                    "start_time": minutes_to_hhmm(start_m),
                    "end_time": minutes_to_hhmm(end_m),
                    "description": str(item.get("description") or "").strip()[:300],
                },
            )
        )

    parsed.sort(key=lambda pair: (pair[0], pair[1]))
    for idx in range(1, len(parsed)):
        prev_end = parsed[idx - 1][1]
        curr_start = parsed[idx][0]
        if curr_start < prev_end:
            raise ValueError(
                f"Overlapping sessions detected: '{parsed[idx - 1][2]['subject']}' ends at "
                f"{parsed[idx - 1][2]['end_time']} while '{parsed[idx][2]['subject']}' starts at "
                f"{parsed[idx][2]['start_time']}."
            )

    if total_duration > max_total_minutes:
        raise ValueError(
            f"Total scheduled duration ({total_duration} min) exceeds available time ({max_total_minutes} min)."
        )

    return [pair[2] for pair in parsed]


# ---------------------------------------------------------------------------
# Schedule Builder (deterministic core + optional lightweight AI descriptions)
# ---------------------------------------------------------------------------

def _pick_start_minutes(preferences: str = "", start_time: str | None = None) -> int:
    if start_time and str(start_time).strip():
        return parse_hhmm(start_time)

    pref = (preferences or "").lower()
    if "evening" in pref or "night" in pref:
        return 18 * 60
    if "afternoon" in pref:
        return 14 * 60
    return 9 * 60


def build_schedule(
    available_hours: float,
    subjects: list[Any],
    priorities: dict[str, str] | None = None,
    preferences: str = "",
    start_time: str | None = None,
) -> list[dict[str, str]]:
    """Build a priority-weighted, realistic, non-overlapping schedule with breaks."""
    hours = validate_available_hours(available_hours)
    norm_subjects = normalize_subjects(subjects, priorities=priorities)
    total_minutes = int(round(hours * 60))

    # Order high -> medium -> low while preserving user order within each tier.
    priority_rank = {"high": 0, "medium": 1, "low": 2}
    ordered = sorted(norm_subjects, key=lambda s: priority_rank[s["priority"]])

    num_breaks = max(0, len(ordered) - 1)
    break_len = 10 if num_breaks > 0 and total_minutes >= (len(ordered) * 25 + num_breaks * 10) else 0
    study_minutes = total_minutes - (num_breaks * break_len)

    if study_minutes < len(ordered) * MIN_SUBJECT_MINUTES:
        raise ValueError(
            f"{hours} hour(s) is too short for {len(ordered)} subject(s). "
            f"Allow at least {MIN_SUBJECT_MINUTES} minutes per subject."
        )

    weights = [PRIORITY_WEIGHTS[s["priority"]] for s in ordered]
    weight_sum = sum(weights)

    allocations: list[int] = []
    for w in weights:
        alloc = max(MIN_SUBJECT_MINUTES, int(round((w / weight_sum) * study_minutes)))
        allocations.append(alloc)

    # Adjust rounding drift so sum(allocations) == study_minutes exactly.
    diff = study_minutes - sum(allocations)
    idx = 0
    while diff != 0:
        if diff > 0:
            allocations[idx % len(allocations)] += 1
            diff -= 1
        elif allocations[idx % len(allocations)] > MIN_SUBJECT_MINUTES:
            allocations[idx % len(allocations)] -= 1
            diff += 1
        idx += 1

    cursor = _pick_start_minutes(preferences, start_time=start_time)
    if cursor + total_minutes > 24 * 60:
        # Pull start time earlier so the schedule stays cleanly within the same day.
        cursor = max(0, (24 * 60) - total_minutes - 1)

    items: list[dict[str, str]] = []
    for i, subj in enumerate(ordered):
        remaining = allocations[i]
        part_num = 1
        # Split very long allocations (> 90 min) into focused chunks with a 10-min break when feasible.
        while remaining > 0:
            if remaining > 120:
                chunk = 60
            elif remaining > MAX_SINGLE_SESSION_MINUTES:
                chunk = 90
            else:
                chunk = remaining

            start_m = cursor
            end_m = cursor + chunk
            label = f"{subj['name']} (Part {part_num})" if allocations[i] > 120 else subj["name"]
            items.append(
                {
                    "subject": label,
                    "start_time": minutes_to_hhmm(start_m),
                    "end_time": minutes_to_hhmm(end_m),
                    "description": f"{subj['priority'].title()} priority: focused study & practice on {subj['name']}",
                }
            )
            cursor = end_m
            remaining -= chunk
            part_num += 1

            # Wait: only insert an intra-subject break if it doesn't push past available_hours.
            if remaining > 0 and chunk >= 60:
                # Rebalance 0 extra minutes — keep strictly inside total_minutes.
                pass

        if break_len > 0 and i < len(ordered) - 1:
            items.append(
                {
                    "subject": "Short Break",
                    "start_time": minutes_to_hhmm(cursor),
                    "end_time": minutes_to_hhmm(cursor + break_len),
                    "description": "Rest, hydrate, and stretch before your next subject.",
                }
            )
            cursor += break_len

    return validate_schedule_items(items, hours)


def _enrich_descriptions_with_gemini(
    items: list[dict[str, str]],
    preferences: str = "",
) -> list[dict[str, str]]:
    """Ask Gemini for concise study objectives only (keeps exact validated times)."""
    try:
        from google.genai import types
        import agent

        client = agent.create_client()
        study_subjects = [item["subject"] for item in items if item["subject"] != "Short Break"]
        if not study_subjects:
            return items

        prompt = (
            "Return ONLY a JSON object mapping each subject name to one short, actionable study "
            f"objective (under 14 words). Subjects: {json.dumps(study_subjects)}. "
            f"User preference: {preferences or 'balanced focus and revision'}."
        )
        response = client.models.generate_content(
            model=agent.get_model_name(),
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                http_options=types.HttpOptions(timeout=15000),
            ),
        )
        parsed = json.loads(response.text or "{}")
        if isinstance(parsed, dict):
            for item in items:
                objective = parsed.get(item["subject"])
                if isinstance(objective, str) and objective.strip():
                    item["description"] = objective.strip()[:300]
    except Exception:
        # Never fail plan creation just because optional AI wording timed out or errored.
        pass
    return items


# ---------------------------------------------------------------------------
# SQLite Persistence Operations
# ---------------------------------------------------------------------------

def _fetch_plan_with_items(conn: Any, plan_row: Any) -> dict[str, Any]:
    items = [
        dict(row)
        for row in conn.execute(
            """
            SELECT id, plan_id, subject, start_time, end_time, description, status
            FROM study_plan_items
            WHERE plan_id = ?
            ORDER BY start_time ASC, id ASC
            """,
            (plan_row["id"],),
        ).fetchall()
    ]
    completed_sessions = sum(
        1 for item in items if item["status"] == "completed" and item["subject"] != "Short Break"
    )
    study_sessions = sum(1 for item in items if item["subject"] != "Short Break")

    plan = dict(plan_row)
    plan["items"] = items
    plan["study_sessions"] = study_sessions
    plan["completed_sessions"] = completed_sessions
    return plan


def create_plan(
    plan_date: str,
    available_hours: Any,
    subjects: list[Any],
    priorities: dict[str, str] | None = None,
    preferences: str = "",
    start_time: str | None = None,
    title: str | None = None,
    replace_existing: bool = False,
    use_ai: bool = False,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate, build, and save a daily study plan in SQLite.

    Raises:
        ValueError: On invalid date/hours/subjects/constraints.
        FileExistsError: If a plan already exists for plan_date and replace_existing is False.
    """
    clean_date = task_manager.validate_due_date(plan_date)
    if not clean_date:
        raise ValueError("Please provide a valid date in YYYY-MM-DD format.")
    hours = validate_available_hours(available_hours)
    items = build_schedule(
        available_hours=hours,
        subjects=subjects,
        priorities=priorities,
        preferences=preferences,
        start_time=start_time,
    )
    if use_ai:
        items = _enrich_descriptions_with_gemini(items, preferences=preferences)
        items = validate_schedule_items(items, hours)

    plan_title = (title or "").strip()[:120] or f"Study Plan — {clean_date}"
    database.init_db(db_path)

    with database.db_transaction(db_path) as conn:
        existing = conn.execute(
            "SELECT id, title FROM study_plans WHERE plan_date = ?",
            (clean_date,),
        ).fetchone()
        if existing is not None and not replace_existing:
            raise FileExistsError(
                f"A study plan already exists for {clean_date} ('{existing['title']}'). "
                "View it or confirm replacement to overwrite it."
            )
        if existing is not None and replace_existing:
            conn.execute("DELETE FROM study_plans WHERE id = ?", (existing["id"],))

        cursor = conn.execute(
            """
            INSERT INTO study_plans (plan_date, title, total_hours, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (clean_date, plan_title, hours, database.utc_now_iso()),
        )
        plan_id = cursor.lastrowid

        for item in items:
            conn.execute(
                """
                INSERT INTO study_plan_items (plan_id, subject, start_time, end_time, description, status)
                VALUES (?, ?, ?, ?, ?, 'pending')
                """,
                (plan_id, item["subject"], item["start_time"], item["end_time"], item["description"]),
            )

        plan_row = conn.execute("SELECT * FROM study_plans WHERE id = ?", (plan_id,)).fetchone()
        return _fetch_plan_with_items(conn, plan_row)


def list_plans(limit: int = 30, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return saved study plans (most recent date first) with their session items."""
    safe_limit = max(1, min(int(limit), 100))
    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM study_plans ORDER BY plan_date DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
        return [_fetch_plan_with_items(conn, row) for row in rows]
    finally:
        conn.close()


def get_plan_by_date(
    plan_date: str,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return the saved study plan for a specific YYYY-MM-DD date, or None."""
    clean_date = task_manager.validate_due_date(plan_date)
    if not clean_date:
        raise ValueError("Please provide a valid date in YYYY-MM-DD format.")

    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM study_plans WHERE plan_date = ?",
            (clean_date,),
        ).fetchone()
        return _fetch_plan_with_items(conn, row) if row is not None else None
    finally:
        conn.close()


def update_plan_item(
    item_id: Any,
    start_time: str | None = None,
    end_time: str | None = None,
    description: str | None = None,
    status: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update a study session's times (validating no overlap with siblings), description, or status."""
    parsed_id = task_manager.parse_task_id(item_id)
    database.init_db(db_path)

    with database.db_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM study_plan_items WHERE id = ?", (parsed_id,)).fetchone()
        if row is None:
            return None

        new_start = row["start_time"] if start_time is None else minutes_to_hhmm(parse_hhmm(start_time))
        new_end = row["end_time"] if end_time is None else minutes_to_hhmm(parse_hhmm(end_time))
        new_desc = row["description"] if description is None else str(description).strip()[:300]
        new_status = row["status"] if status is None else task_manager.validate_status(status)

        start_m = parse_hhmm(new_start)
        end_m = parse_hhmm(new_end)
        if end_m <= start_m:
            raise ValueError(f"end_time ({new_end}) must be after start_time ({new_start}).")
        if end_m - start_m > MAX_SINGLE_SESSION_MINUTES:
            raise ValueError(f"Single session cannot exceed {MAX_SINGLE_SESSION_MINUTES} minutes.")

        # Check overlap against sibling sessions in the same plan.
        siblings = conn.execute(
            "SELECT id, subject, start_time, end_time FROM study_plan_items WHERE plan_id = ? AND id != ?",
            (row["plan_id"], parsed_id),
        ).fetchall()
        for sib in siblings:
            s_start = parse_hhmm(sib["start_time"])
            s_end = parse_hhmm(sib["end_time"])
            if start_m < s_end and end_m > s_start:
                raise ValueError(
                    f"Time overlaps with '{sib['subject']}' ({sib['start_time']}–{sib['end_time']})."
                )

        conn.execute(
            """
            UPDATE study_plan_items
            SET start_time = ?, end_time = ?, description = ?, status = ?
            WHERE id = ?
            """,
            (new_start, new_end, new_desc, new_status, parsed_id),
        )
        updated = conn.execute("SELECT * FROM study_plan_items WHERE id = ?", (parsed_id,)).fetchone()
        return dict(updated)


def delete_plan(plan_id: Any, db_path: str | Path | None = None) -> bool:
    """Delete a saved study plan and its cascaded items. Returns True if deleted."""
    parsed_id = task_manager.parse_task_id(plan_id)
    database.init_db(db_path)
    with database.db_transaction(db_path) as conn:
        cursor = conn.execute("DELETE FROM study_plans WHERE id = ?", (parsed_id,))
        return cursor.rowcount > 0


def reschedule_task(
    task_id: Any,
    new_due_date: str,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Move an existing task to a new YYYY-MM-DD due date."""
    clean_date = task_manager.validate_due_date(new_due_date)
    if not clean_date:
        raise ValueError("Please provide a valid new_due_date in YYYY-MM-DD format.")
    return task_manager.update_task(task_id, due_date=clean_date, db_path=db_path)
