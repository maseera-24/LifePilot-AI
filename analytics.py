"""LifePilot AI 2.0 - SQL-Backed Productivity Analytics & Streak Engine (Phase 5).

All numbers are computed directly from actual SQLite data (tasks & daily_activity).
Zero fabricated data and zero Gemini API calls.

Streak Rule:
- A streak increases on every consecutive calendar day where at least 1 task
  was completed (daily_activity.completed_count > 0).
- Future dates are never counted.
- Current streak remains active if the user completed a task today or yesterday.
"""

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import database
import task_manager

STREAK_RULE = "Consecutive calendar days with at least 1 completed task (future dates excluded)."


def normalize_period(period: str | None) -> tuple[str, str | None, int]:
    """Normalize period string to (name, start_date_iso_or_none, chart_days)."""
    raw = (period or "week").strip().lower()
    today = date.today()
    if raw in ("today", "day", "daily"):
        return "today", today.isoformat(), 1
    if raw in ("week", "weekly", "7d"):
        return "week", (today - timedelta(days=6)).isoformat(), 7
    if raw in ("month", "monthly", "30d"):
        return "month", (today - timedelta(days=29)).isoformat(), 30
    if raw in ("all", "all_time", "overall"):
        return "all", None, 30
    raise ValueError(f"Invalid period '{period}'. Allowed values: today, week, month, all.")


def get_streaks(db_path: str | Path | None = None) -> dict[str, Any]:
    """Calculate current streak, longest streak, and total active days from SQLite."""
    today = date.today()
    today_iso = today.isoformat()
    yesterday_iso = (today - timedelta(days=1)).isoformat()

    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT activity_date
            FROM daily_activity
            WHERE completed_count > 0 AND activity_date <= ?
            ORDER BY activity_date ASC
            """,
            (today_iso,),
        ).fetchall()
    finally:
        conn.close()

    active_dates = [row["activity_date"] for row in rows]
    if not active_dates:
        return {
            "current_streak": 0,
            "longest_streak": 0,
            "active_days_total": 0,
            "completed_today": False,
            "rule": STREAK_RULE,
        }

    # Longest streak across sorted unique YYYY-MM-DD dates.
    longest = 1
    run = 1
    for i in range(1, len(active_dates)):
        prev_d = date.fromisoformat(active_dates[i - 1])
        curr_d = date.fromisoformat(active_dates[i])
        if (curr_d - prev_d).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    active_set = set(active_dates)
    completed_today = today_iso in active_set
    if completed_today:
        cursor: date | None = today
    elif yesterday_iso in active_set:
        cursor = today - timedelta(days=1)
    else:
        cursor = None

    current = 0
    while cursor is not None and cursor.isoformat() in active_set:
        current += 1
        cursor -= timedelta(days=1)

    return {
        "current_streak": current,
        "longest_streak": longest,
        "active_days_total": len(active_dates),
        "completed_today": completed_today,
        "rule": STREAK_RULE,
    }


def get_daily_series(days: int = 7, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return a continuous list of {'date': YYYY-MM-DD, 'label': str, 'count': int} up to today."""
    safe_days = max(1, min(int(days), 90))
    today = date.today()
    start_date = today - timedelta(days=safe_days - 1)

    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT activity_date, completed_count
            FROM daily_activity
            WHERE activity_date >= ? AND activity_date <= ?
            """,
            (start_date.isoformat(), today.isoformat()),
        ).fetchall()
    finally:
        conn.close()

    counts_map = {row["activity_date"]: int(row["completed_count"]) for row in rows}
    series: list[dict[str, Any]] = []
    for offset in range(safe_days):
        d = start_date + timedelta(days=offset)
        iso = d.isoformat()
        label = d.strftime("%a") if safe_days <= 7 else d.strftime("%d %b")
        series.append({"date": iso, "label": label, "count": counts_map.get(iso, 0)})
    return series


def get_stats(period: str = "week", db_path: str | Path | None = None) -> dict[str, Any]:
    """Compute complete real productivity statistics via SQL aggregation."""
    norm_period, start_date, chart_days = normalize_period(period)
    today_iso = database.local_today_iso()

    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        totals_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END), 0) AS completed,
                COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) AS pending,
                COALESCE(SUM(CASE WHEN status = 'pending' AND due_date IS NOT NULL AND due_date < ? THEN 1 ELSE 0 END), 0) AS overdue
            FROM tasks
            """,
            (today_iso,),
        ).fetchone()

        if start_date is not None:
            completed_in_period = int(
                conn.execute(
                    """
                    SELECT COALESCE(SUM(completed_count), 0) AS cnt
                    FROM daily_activity
                    WHERE activity_date >= ? AND activity_date <= ?
                    """,
                    (start_date, today_iso),
                ).fetchone()["cnt"]
            )
        else:
            completed_in_period = int(
                conn.execute(
                    """
                    SELECT COALESCE(SUM(completed_count), 0) AS cnt
                    FROM daily_activity
                    WHERE activity_date <= ?
                    """,
                    (today_iso,),
                ).fetchone()["cnt"]
            )

        today_completed = int(
            conn.execute(
                "SELECT COALESCE(SUM(completed_count), 0) AS cnt FROM daily_activity WHERE activity_date = ?",
                (today_iso,),
            ).fetchone()["cnt"]
        )

        prio_rows = conn.execute(
            "SELECT priority, COUNT(*) AS cnt FROM tasks GROUP BY priority"
        ).fetchall()
        by_priority = {"high": 0, "medium": 0, "low": 0}
        for row in prio_rows:
            if row["priority"] in by_priority:
                by_priority[row["priority"]] = int(row["cnt"])

        cat_rows = conn.execute(
            "SELECT category, COUNT(*) AS cnt FROM tasks GROUP BY category ORDER BY cnt DESC LIMIT 8"
        ).fetchall()
        by_category = [{"category": row["category"], "count": int(row["cnt"])} for row in cat_rows]
    finally:
        conn.close()

    total = int(totals_row["total"])
    completed = int(totals_row["completed"])
    pending = int(totals_row["pending"])
    overdue = int(totals_row["overdue"])
    completion_pct = round((completed / total) * 100, 1) if total > 0 else 0.0
    streak = get_streaks(db_path=db_path)

    return {
        "period": norm_period,
        "total_tasks": total,
        "completed_tasks": completed,
        "pending_tasks": pending,
        "overdue_tasks": overdue,
        "completion_percentage": completion_pct,
        "completed_today": today_completed,
        "completed_in_period": completed_in_period,
        "current_streak": streak["current_streak"],
        "longest_streak": streak["longest_streak"],
        "active_days_total": streak["active_days_total"],
        "streak_rule": streak["rule"],
        "by_priority": by_priority,
        "by_category": by_category,
        "daily_series": get_daily_series(days=7, db_path=db_path),
        "monthly_trend": get_daily_series(days=30, db_path=db_path),
        "period_series": get_daily_series(days=chart_days, db_path=db_path),
    }


def get_completed_tasks(
    period: str = "week",
    limit: int = 50,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return tasks completed within the specified period (newest completion first)."""
    _, start_date, _ = normalize_period(period)
    today_iso = database.local_today_iso()
    safe_limit = max(1, min(int(limit), 200))

    completed = task_manager.list_tasks(
        status="completed",
        sort_by="created_at",
        sort_order="desc",
        limit=200,
        db_path=db_path,
    )
    if start_date is not None:
        filtered = [
            t
            for t in completed
            if start_date <= database.activity_date_from_iso(t.get("completed_at")) <= today_iso
        ]
    else:
        filtered = completed

    filtered.sort(key=lambda t: t.get("completed_at") or "", reverse=True)
    return filtered[:safe_limit]
