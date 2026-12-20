"""LifePilot AI - Task Management & Validation Layer (Phase 2).

Handles deterministic task operations directly against SQLite (0 Gemini API calls):
- Input validation (title, description, priority, category, due_date, status, task_id).
- Full CRUD (create, read, update, complete, reopen, delete).
- Parameterized SQL search (title & description), filtering (status, priority,
  category, overdue), allowlisted sorting (id, due_date, priority, created_at,
  title, status), and pagination.
- Atomic daily_activity consistency whenever task status changes or completed
  tasks are deleted (reusing database.py helpers).
"""

from datetime import date
from pathlib import Path
from typing import Any

import database

VALID_PRIORITIES = ("low", "medium", "high")
VALID_STATUSES = ("pending", "completed")
SORT_COLUMNS = {
    "id": "id",
    "created_at": "created_at",
    "due_date": "due_date IS NULL, due_date",
    "priority": "CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END",
    "title": "LOWER(title)",
    "status": "CASE status WHEN 'pending' THEN 1 ELSE 2 END",
}

MAX_TITLE_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 1000
MAX_CATEGORY_LENGTH = 50
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500

# Sentinel distinguishing an omitted field from an explicit None (e.g. clearing due_date).
_UNSET: Any = object()


# ---------------------------------------------------------------------------
# Validation Helpers
# ---------------------------------------------------------------------------

def parse_task_id(task_id: Any) -> int:
    """Validate and convert a task ID to a positive integer."""
    if isinstance(task_id, bool):
        raise ValueError("Invalid task ID. Please provide a positive whole number.")

    parsed: int | None = None
    if isinstance(task_id, int):
        parsed = task_id
    elif isinstance(task_id, float) and task_id.is_integer():
        parsed = int(task_id)
    elif isinstance(task_id, str) and task_id.strip().isdigit():
        parsed = int(task_id.strip())

    if parsed is None or parsed <= 0:
        raise ValueError(f"Invalid task ID '{task_id}'. Please provide a positive whole number.")
    return parsed


def validate_title(title: Any) -> str:
    """Validate and normalize a task title."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Task title cannot be empty.")
    cleaned = title.strip()
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"Task title must be {MAX_TITLE_LENGTH} characters or fewer.")
    return cleaned


def validate_description(description: Any) -> str:
    """Validate and normalize a task description."""
    if description is None:
        return ""
    if not isinstance(description, str):
        raise ValueError("Task description must be text.")
    cleaned = description.strip()
    if len(cleaned) > MAX_DESCRIPTION_LENGTH:
        raise ValueError(f"Task description must be {MAX_DESCRIPTION_LENGTH} characters or fewer.")
    return cleaned


def validate_priority(priority: Any, default: str = "medium") -> str:
    """Validate task priority ('low', 'medium', or 'high')."""
    if priority is None or (isinstance(priority, str) and not priority.strip()):
        return default
    if not isinstance(priority, str):
        raise ValueError("Priority must be 'low', 'medium', or 'high'.")
    cleaned = priority.strip().lower()
    if cleaned not in VALID_PRIORITIES:
        raise ValueError(f"Invalid priority '{priority}'. Allowed values: low, medium, high.")
    return cleaned


def validate_category(category: Any, default: str = "general") -> str:
    """Validate and normalize task category."""
    if category is None or (isinstance(category, str) and not category.strip()):
        return default
    if not isinstance(category, str):
        raise ValueError("Category must be text.")
    cleaned = category.strip().lower()
    if len(cleaned) > MAX_CATEGORY_LENGTH:
        raise ValueError(f"Category must be {MAX_CATEGORY_LENGTH} characters or fewer.")
    return cleaned


def validate_due_date(due_date: Any) -> str | None:
    """Validate an ISO calendar date string (YYYY-MM-DD) or return None."""
    if due_date is None or (isinstance(due_date, str) and not due_date.strip()):
        return None
    if not isinstance(due_date, str):
        raise ValueError("Due date must be a string in YYYY-MM-DD format.")
    cleaned = due_date.strip()
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid due date '{due_date}'. Please use YYYY-MM-DD format (e.g. 2026-12-25)."
        ) from exc
    return parsed.isoformat()


def validate_status(status: Any) -> str:
    """Validate task status ('pending' or 'completed')."""
    if not isinstance(status, str):
        raise ValueError("Status must be 'pending' or 'completed'.")
    cleaned = status.strip().lower()
    if cleaned not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Allowed values: pending, completed.")
    return cleaned


def enrich_task(task: dict[str, Any], today_iso: str | None = None) -> dict[str, Any]:
    """Attach computed is_overdue flag without modifying the database schema."""
    ref_today = today_iso or database.local_today_iso()
    due = task.get("due_date")
    enriched = dict(task)
    enriched["is_overdue"] = bool(
        enriched.get("status") == "pending" and due and due < ref_today
    )
    return enriched


# ---------------------------------------------------------------------------
# Task CRUD & Query Operations
# ---------------------------------------------------------------------------

def create_task(
    title: str,
    description: str = "",
    priority: str = "medium",
    category: str = "general",
    due_date: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate inputs and create a new pending task in SQLite."""
    clean_title = validate_title(title)
    clean_desc = validate_description(description)
    clean_priority = validate_priority(priority)
    clean_category = validate_category(category)
    clean_due = validate_due_date(due_date)

    database.init_db(db_path)
    created = database.create_task(
        title=clean_title,
        description=clean_desc,
        priority=clean_priority,
        category=clean_category,
        due_date=clean_due,
        db_path=db_path,
    )
    return enrich_task(created)


def get_task(task_id: Any, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Fetch a single task by validated ID, or return None if not found."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    task = database.get_task_by_id(parsed_id, db_path=db_path)
    return enrich_task(task) if task is not None else None


def list_tasks(
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    search: str | None = None,
    sort_by: str = "id",
    sort_order: str = "asc",
    overdue_only: bool = False,
    limit: int | None = DEFAULT_LIST_LIMIT,
    offset: int = 0,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Query tasks using parameterized SQL filters, search, allowlisted sorting, and pagination."""
    clauses: list[str] = []
    params: list[Any] = []
    today_iso = database.local_today_iso()

    if status and status.strip().lower() != "all":
        clauses.append("status = ?")
        params.append(validate_status(status))
    if priority and priority.strip().lower() != "all":
        clauses.append("priority = ?")
        params.append(validate_priority(priority))
    if category and category.strip().lower() != "all":
        clauses.append("category = ?")
        params.append(validate_category(category))
    if isinstance(search, str) and search.strip():
        pattern = f"%{search.strip()}%"
        clauses.append("(title LIKE ? COLLATE NOCASE OR description LIKE ? COLLATE NOCASE)")
        params.extend([pattern, pattern])
    if overdue_only:
        clauses.append("status = 'pending' AND due_date IS NOT NULL AND due_date < ?")
        params.append(today_iso)

    sort_key = (sort_by or "id").strip().lower()
    if sort_key not in SORT_COLUMNS:
        raise ValueError(
            f"Invalid sort field '{sort_by}'. Allowed values: {', '.join(SORT_COLUMNS)}."
        )

    order_key = (sort_order or "asc").strip().lower()
    if order_key not in ("asc", "desc"):
        raise ValueError("Sort order must be 'asc' or 'desc'.")

    direction = order_key.upper()
    order_expr = SORT_COLUMNS[sort_key]
    order_sql = f"{order_expr} {direction}" if sort_key == "id" else f"{order_expr} {direction}, id ASC"

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM tasks {where_sql} ORDER BY {order_sql}"

    if limit is not None:
        safe_limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        safe_offset = max(0, int(offset))
        query += " LIMIT ? OFFSET ?"
        params.extend([safe_limit, safe_offset])

    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute(query, params).fetchall()
        return [enrich_task(database.row_to_task_dict(row), today_iso) for row in rows]
    finally:
        conn.close()


def update_task(
    task_id: Any,
    title: Any = _UNSET,
    description: Any = _UNSET,
    priority: Any = _UNSET,
    category: Any = _UNSET,
    due_date: Any = _UNSET,
    status: Any = _UNSET,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update one or more fields of an existing task atomically.

    Updates daily_activity inside the same transaction if status transitions
    between 'pending' and 'completed'.
    Returns updated task dict, or None if task_id does not exist.
    """
    parsed_id = parse_task_id(task_id)
    updates: dict[str, Any] = {}

    if title is not _UNSET:
        updates["title"] = validate_title(title)
    if description is not _UNSET:
        updates["description"] = validate_description(description)
    if priority is not _UNSET:
        if priority is None or (isinstance(priority, str) and not priority.strip()):
            raise ValueError("Priority must be 'low', 'medium', or 'high'.")
        updates["priority"] = validate_priority(priority)
    if category is not _UNSET:
        if category is None or (isinstance(category, str) and not category.strip()):
            updates["category"] = "general"
        else:
            updates["category"] = validate_category(category)
    if due_date is not _UNSET:
        updates["due_date"] = validate_due_date(due_date)
    if status is not _UNSET:
        updates["status"] = validate_status(status)

    if not updates:
        raise ValueError("Please provide at least one field to update.")

    database.init_db(db_path)
    now_iso = database.utc_now_iso()

    with database.db_transaction(db_path) as conn:
        existing = conn.execute("SELECT * FROM tasks WHERE id = ?", (parsed_id,)).fetchone()
        if existing is None:
            return None

        old_status = existing["status"]
        old_completed_at = existing["completed_at"]

        if "status" in updates:
            new_status = updates["status"]
            if old_status == "pending" and new_status == "completed":
                updates["completed_at"] = now_iso
                database._adjust_daily_activity(
                    conn, database.activity_date_from_iso(now_iso), +1, now_iso
                )
            elif old_status == "completed" and new_status == "pending":
                updates["completed_at"] = None
                database._adjust_daily_activity(
                    conn, database.activity_date_from_iso(old_completed_at), -1, now_iso
                )

        set_clause = ", ".join(f"{column} = ?" for column in updates)
        params = list(updates.values()) + [parsed_id]
        conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", params)
        updated_row = conn.execute("SELECT * FROM tasks WHERE id = ?", (parsed_id,)).fetchone()
        return enrich_task(database.row_to_task_dict(updated_row))


def complete_task(
    task_id: Any,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Mark a task completed atomically. Returns (task_or_none, already_completed)."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    updated, already_completed = database.mark_task_completed(parsed_id, db_path=db_path)
    if updated is None:
        return None, False
    return enrich_task(updated), already_completed


def reopen_task(
    task_id: Any,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Reopen a completed task atomically. Returns (task_or_none, was_completed)."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    updated, was_completed = database.reopen_task(parsed_id, db_path=db_path)
    if updated is None:
        return None, False
    return enrich_task(updated), was_completed


def delete_task(task_id: Any, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Delete a task atomically (updating daily_activity if completed)."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    return database.delete_task_record(parsed_id, db_path=db_path)


def get_categories(db_path: str | Path | None = None) -> list[str]:
    """Return distinct task categories sorted alphabetically."""
    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT category FROM tasks ORDER BY category ASC").fetchall()
        return [row["category"] for row in rows]
    finally:
        conn.close()
"""LifePilot AI - Task Management & Validation Layer (Phase 2).

Handles deterministic task operations directly against SQLite (0 Gemini API calls):
- Input validation (title, description, priority, category, due_date, status, task_id).
- Full CRUD (create, read, update, complete, reopen, delete).
- Parameterized SQL search (title & description), filtering (status, priority,
  category, overdue), allowlisted sorting (id, due_date, priority, created_at,
  title, status), and pagination.
- Atomic daily_activity consistency whenever task status changes or completed
  tasks are deleted (reusing database.py helpers).
"""

from datetime import date
from pathlib import Path
from typing import Any

import database

VALID_PRIORITIES = ("low", "medium", "high")
VALID_STATUSES = ("pending", "completed")
SORT_COLUMNS = {
    "id": "id",
    "created_at": "created_at",
    "due_date": "due_date IS NULL, due_date",
    "priority": "CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END",
    "title": "LOWER(title)",
    "status": "CASE status WHEN 'pending' THEN 1 ELSE 2 END",
}

MAX_TITLE_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 1000
MAX_CATEGORY_LENGTH = 50
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500

# Sentinel distinguishing an omitted field from an explicit None (e.g. clearing due_date).
_UNSET: Any = object()


# ---------------------------------------------------------------------------
# Validation Helpers
# ---------------------------------------------------------------------------

def parse_task_id(task_id: Any) -> int:
    """Validate and convert a task ID to a positive integer."""
    if isinstance(task_id, bool):
        raise ValueError("Invalid task ID. Please provide a positive whole number.")

    parsed: int | None = None
    if isinstance(task_id, int):
        parsed = task_id
    elif isinstance(task_id, float) and task_id.is_integer():
        parsed = int(task_id)
    elif isinstance(task_id, str) and task_id.strip().isdigit():
        parsed = int(task_id.strip())

    if parsed is None or parsed <= 0:
        raise ValueError(f"Invalid task ID '{task_id}'. Please provide a positive whole number.")
    return parsed


def validate_title(title: Any) -> str:
    """Validate and normalize a task title."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Task title cannot be empty.")
    cleaned = title.strip()
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"Task title must be {MAX_TITLE_LENGTH} characters or fewer.")
    return cleaned


def validate_description(description: Any) -> str:
    """Validate and normalize a task description."""
    if description is None:
        return ""
    if not isinstance(description, str):
        raise ValueError("Task description must be text.")
    cleaned = description.strip()
    if len(cleaned) > MAX_DESCRIPTION_LENGTH:
        raise ValueError(f"Task description must be {MAX_DESCRIPTION_LENGTH} characters or fewer.")
    return cleaned


def validate_priority(priority: Any, default: str = "medium") -> str:
    """Validate task priority ('low', 'medium', or 'high')."""
    if priority is None or (isinstance(priority, str) and not priority.strip()):
        return default
    if not isinstance(priority, str):
        raise ValueError("Priority must be 'low', 'medium', or 'high'.")
    cleaned = priority.strip().lower()
    if cleaned not in VALID_PRIORITIES:
        raise ValueError(f"Invalid priority '{priority}'. Allowed values: low, medium, high.")
    return cleaned


def validate_category(category: Any, default: str = "general") -> str:
    """Validate and normalize task category."""
    if category is None or (isinstance(category, str) and not category.strip()):
        return default
    if not isinstance(category, str):
        raise ValueError("Category must be text.")
    cleaned = category.strip().lower()
    if len(cleaned) > MAX_CATEGORY_LENGTH:
        raise ValueError(f"Category must be {MAX_CATEGORY_LENGTH} characters or fewer.")
    return cleaned


def validate_due_date(due_date: Any) -> str | None:
    """Validate an ISO calendar date string (YYYY-MM-DD) or return None."""
    if due_date is None or (isinstance(due_date, str) and not due_date.strip()):
        return None
    if not isinstance(due_date, str):
        raise ValueError("Due date must be a string in YYYY-MM-DD format.")
    cleaned = due_date.strip()
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid due date '{due_date}'. Please use YYYY-MM-DD format (e.g. 2026-12-25)."
        ) from exc
    return parsed.isoformat()


def validate_status(status: Any) -> str:
    """Validate task status ('pending' or 'completed')."""
    if not isinstance(status, str):
        raise ValueError("Status must be 'pending' or 'completed'.")
    cleaned = status.strip().lower()
    if cleaned not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Allowed values: pending, completed.")
    return cleaned


def enrich_task(task: dict[str, Any], today_iso: str | None = None) -> dict[str, Any]:
    """Attach computed is_overdue flag without modifying the database schema."""
    ref_today = today_iso or database.local_today_iso()
    due = task.get("due_date")
    enriched = dict(task)
    enriched["is_overdue"] = bool(
        enriched.get("status") == "pending" and due and due < ref_today
    )
    return enriched


# ---------------------------------------------------------------------------
# Task CRUD & Query Operations
# ---------------------------------------------------------------------------

def create_task(
    title: str,
    description: str = "",
    priority: str = "medium",
    category: str = "general",
    due_date: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate inputs and create a new pending task in SQLite."""
    clean_title = validate_title(title)
    clean_desc = validate_description(description)
    clean_priority = validate_priority(priority)
    clean_category = validate_category(category)
    clean_due = validate_due_date(due_date)

    database.init_db(db_path)
    created = database.create_task(
        title=clean_title,
        description=clean_desc,
        priority=clean_priority,
        category=clean_category,
        due_date=clean_due,
        db_path=db_path,
    )
    return enrich_task(created)


def get_task(task_id: Any, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Fetch a single task by validated ID, or return None if not found."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    task = database.get_task_by_id(parsed_id, db_path=db_path)
    return enrich_task(task) if task is not None else None


def list_tasks(
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    search: str | None = None,
    sort_by: str = "id",
    sort_order: str = "asc",
    overdue_only: bool = False,
    limit: int | None = DEFAULT_LIST_LIMIT,
    offset: int = 0,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Query tasks using parameterized SQL filters, search, allowlisted sorting, and pagination."""
    clauses: list[str] = []
    params: list[Any] = []
    today_iso = database.local_today_iso()

    if status and status.strip().lower() != "all":
        clauses.append("status = ?")
        params.append(validate_status(status))
    if priority and priority.strip().lower() != "all":
        clauses.append("priority = ?")
        params.append(validate_priority(priority))
    if category and category.strip().lower() != "all":
        clauses.append("category = ?")
        params.append(validate_category(category))
    if isinstance(search, str) and search.strip():
        pattern = f"%{search.strip()}%"
        clauses.append("(title LIKE ? COLLATE NOCASE OR description LIKE ? COLLATE NOCASE)")
        params.extend([pattern, pattern])
    if overdue_only:
        clauses.append("status = 'pending' AND due_date IS NOT NULL AND due_date < ?")
        params.append(today_iso)

    sort_key = (sort_by or "id").strip().lower()
    if sort_key not in SORT_COLUMNS:
        raise ValueError(
            f"Invalid sort field '{sort_by}'. Allowed values: {', '.join(SORT_COLUMNS)}."
        )

    order_key = (sort_order or "asc").strip().lower()
    if order_key not in ("asc", "desc"):
        raise ValueError("Sort order must be 'asc' or 'desc'.")

    direction = order_key.upper()
    order_expr = SORT_COLUMNS[sort_key]
    order_sql = f"{order_expr} {direction}" if sort_key == "id" else f"{order_expr} {direction}, id ASC"

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM tasks {where_sql} ORDER BY {order_sql}"

    if limit is not None:
        safe_limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        safe_offset = max(0, int(offset))
        query += " LIMIT ? OFFSET ?"
        params.extend([safe_limit, safe_offset])

    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute(query, params).fetchall()
        return [enrich_task(database.row_to_task_dict(row), today_iso) for row in rows]
    finally:
        conn.close()


def update_task(
    task_id: Any,
    title: Any = _UNSET,
    description: Any = _UNSET,
    priority: Any = _UNSET,
    category: Any = _UNSET,
    due_date: Any = _UNSET,
    status: Any = _UNSET,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update one or more fields of an existing task atomically.

    Updates daily_activity inside the same transaction if status transitions
    between 'pending' and 'completed'.
    Returns updated task dict, or None if task_id does not exist.
    """
    parsed_id = parse_task_id(task_id)
    updates: dict[str, Any] = {}

    if title is not _UNSET:
        updates["title"] = validate_title(title)
    if description is not _UNSET:
        updates["description"] = validate_description(description)
    if priority is not _UNSET:
        if priority is None or (isinstance(priority, str) and not priority.strip()):
            raise ValueError("Priority must be 'low', 'medium', or 'high'.")
        updates["priority"] = validate_priority(priority)
    if category is not _UNSET:
        if category is None or (isinstance(category, str) and not category.strip()):
            updates["category"] = "general"
        else:
            updates["category"] = validate_category(category)
    if due_date is not _UNSET:
        updates["due_date"] = validate_due_date(due_date)
    if status is not _UNSET:
        updates["status"] = validate_status(status)

    if not updates:
        raise ValueError("Please provide at least one field to update.")

    database.init_db(db_path)
    now_iso = database.utc_now_iso()

    with database.db_transaction(db_path) as conn:
        existing = conn.execute("SELECT * FROM tasks WHERE id = ?", (parsed_id,)).fetchone()
        if existing is None:
            return None

        old_status = existing["status"]
        old_completed_at = existing["completed_at"]

        if "status" in updates:
            new_status = updates["status"]
            if old_status == "pending" and new_status == "completed":
                updates["completed_at"] = now_iso
                database._adjust_daily_activity(
                    conn, database.activity_date_from_iso(now_iso), +1, now_iso
                )
            elif old_status == "completed" and new_status == "pending":
                updates["completed_at"] = None
                database._adjust_daily_activity(
                    conn, database.activity_date_from_iso(old_completed_at), -1, now_iso
                )

        set_clause = ", ".join(f"{column} = ?" for column in updates)
        params = list(updates.values()) + [parsed_id]
        conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", params)
        updated_row = conn.execute("SELECT * FROM tasks WHERE id = ?", (parsed_id,)).fetchone()
        return enrich_task(database.row_to_task_dict(updated_row))


def complete_task(
    task_id: Any,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Mark a task completed atomically. Returns (task_or_none, already_completed)."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    updated, already_completed = database.mark_task_completed(parsed_id, db_path=db_path)
    if updated is None:
        return None, False
    return enrich_task(updated), already_completed


def reopen_task(
    task_id: Any,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Reopen a completed task atomically. Returns (task_or_none, was_completed)."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    updated, was_completed = database.reopen_task(parsed_id, db_path=db_path)
    if updated is None:
        return None, False
    return enrich_task(updated), was_completed


def delete_task(task_id: Any, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Delete a task atomically (updating daily_activity if completed)."""
    parsed_id = parse_task_id(task_id)
    database.init_db(db_path)
    return database.delete_task_record(parsed_id, db_path=db_path)


def get_categories(db_path: str | Path | None = None) -> list[str]:
    """Return distinct task categories sorted alphabetically."""
    database.init_db(db_path)
    conn = database.get_connection(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT category FROM tasks ORDER BY category ASC").fetchall()
        return [row["category"] for row in rows]
    finally:
        conn.close()

