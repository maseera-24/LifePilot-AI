"""LifePilot AI - Lightweight SQLite Database Layer (Phase 1).

Uses Python's built-in sqlite3 module with:
- Automatic schema initialization in instance/lifepilot.db.
- Parameterized SQL queries only (SQL-injection safe).
- Short-lived connections wrapped in transactions (minimal RAM, atomic writes).
- Foreign key enforcement and targeted indexes.

Daily Activity Consistency Rules:
- Pending -> Completed: sets completed_at (UTC ISO) and increments daily_activity
  for that task's local calendar date by +1.
- Completed -> Completed (duplicate call): no change to tasks or daily_activity.
- Completed -> Pending (reopened): clears completed_at and decrements
  daily_activity for its original completion date (floored at 0).
- Delete Pending task: removes task only; daily_activity unchanged.
- Delete Completed task: removes task and decrements daily_activity for its
  original completion date (floored at 0).
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "instance" / "lifepilot.db"


def get_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the active SQLite database file path.

    Priority:
    1. Explicit db_path argument (used by isolated unit tests).
    2. LIFEPILOT_DB_PATH environment variable (useful on Render persistent disks).
    3. Default instance/lifepilot.db inside the project folder.
    """
    if db_path is not None:
        return Path(db_path)

    env_path = os.getenv("LIFEPILOT_DB_PATH", "").strip()
    if env_path:
        return Path(env_path)

    return DEFAULT_DB_PATH


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format (seconds precision)."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def local_today_iso() -> str:
    """Return today's local calendar date as YYYY-MM-DD."""
    return datetime.now().date().isoformat()


def activity_date_from_iso(timestamp_iso: str | None) -> str:
    """Convert an ISO timestamp into its local calendar date (YYYY-MM-DD)."""
    if not timestamp_iso:
        return local_today_iso()

    try:
        parsed = datetime.fromisoformat(timestamp_iso.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone()
        return parsed.date().isoformat()
    except ValueError:
        return timestamp_iso[:10] if len(timestamp_iso) >= 10 else local_today_iso()


def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection, creating parent directories if needed."""
    resolved = get_db_path(db_path)
    resolved.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(resolved), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def db_transaction(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Provide a transactional SQLite connection that commits on success and rolls back on error."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> Path:
    """Create all Phase 1–5 tables and indexes if they do not already exist."""
    resolved = get_db_path(db_path)
    with db_transaction(resolved) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                title        TEXT    NOT NULL,
                description  TEXT    NOT NULL DEFAULT '',
                priority     TEXT    NOT NULL DEFAULT 'medium'
                                     CHECK(priority IN ('low', 'medium', 'high')),
                category     TEXT    NOT NULL DEFAULT 'general',
                due_date     TEXT,
                status       TEXT    NOT NULL DEFAULT 'pending'
                                     CHECK(status IN ('pending', 'completed')),
                created_at   TEXT    NOT NULL,
                completed_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_tasks_status_due
                ON tasks(status, due_date);
            CREATE INDEX IF NOT EXISTS idx_tasks_completed_at
                ON tasks(completed_at);

            CREATE TABLE IF NOT EXISTS conversations (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role       TEXT NOT NULL CHECK(role IN ('user', 'model')),
                message    TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_conversations_session
                ON conversations(session_id, id DESC);

            CREATE TABLE IF NOT EXISTS study_plans (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_date   TEXT NOT NULL UNIQUE,
                title       TEXT NOT NULL,
                total_hours REAL NOT NULL CHECK(total_hours > 0),
                created_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS study_plan_items (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_id     INTEGER NOT NULL,
                subject     TEXT    NOT NULL,
                start_time  TEXT    NOT NULL,
                end_time    TEXT    NOT NULL,
                description TEXT    NOT NULL DEFAULT '',
                status      TEXT    NOT NULL DEFAULT 'pending'
                                    CHECK(status IN ('pending', 'completed')),
                FOREIGN KEY (plan_id) REFERENCES study_plans(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_plan_items_plan_id
                ON study_plan_items(plan_id);

            CREATE TABLE IF NOT EXISTS daily_activity (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                activity_date   TEXT    NOT NULL UNIQUE,
                completed_count INTEGER NOT NULL DEFAULT 0 CHECK(completed_count >= 0),
                created_at      TEXT    NOT NULL
            );
            """
        )
    return resolved


# ---------------------------------------------------------------------------
# Internal helpers (must be called inside an open transaction)
# ---------------------------------------------------------------------------

def _adjust_daily_activity(
    conn: sqlite3.Connection,
    activity_date: str,
    delta: int,
    now_iso: str,
) -> None:
    """Atomically increment or decrement daily_activity.completed_count (never below 0)."""
    if delta > 0:
        conn.execute(
            """
            INSERT INTO daily_activity (activity_date, completed_count, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(activity_date) DO UPDATE SET
                completed_count = completed_count + excluded.completed_count
            """,
            (activity_date, delta, now_iso),
        )
    elif delta < 0:
        conn.execute(
            """
            UPDATE daily_activity
            SET completed_count = MAX(0, completed_count + ?)
            WHERE activity_date = ?
            """,
            (delta, activity_date),
        )


def row_to_task_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a tasks table row to a dictionary (includes legacy 'completed' boolean)."""
    status = row["status"]
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "priority": row["priority"],
        "category": row["category"],
        "due_date": row["due_date"],
        "status": status,
        "completed": status == "completed",
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
    }


# ---------------------------------------------------------------------------
# Core Task & Activity Persistence Operations
# ---------------------------------------------------------------------------

def create_task(
    title: str,
    description: str = "",
    priority: str = "medium",
    category: str = "general",
    due_date: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Insert a new pending task into SQLite and return the created task dict."""
    clean_title = title.strip()
    now_iso = utc_now_iso()

    with db_transaction(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO tasks (title, description, priority, category, due_date, status, created_at, completed_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL)
            """,
            (clean_title, description.strip(), priority, category.strip() or "general", due_date, now_iso),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return row_to_task_dict(row)


def get_task_by_id(task_id: int, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Fetch a single task by ID, or return None if not found."""
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return row_to_task_dict(row) if row is not None else None
    finally:
        conn.close()


def list_tasks(
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return tasks ordered by ID with optional exact-match filters."""
    clauses: list[str] = []
    params: list[Any] = []

    if status:
        clauses.append("status = ?")
        params.append(status)
    if priority:
        clauses.append("priority = ?")
        params.append(priority)
    if category:
        clauses.append("category = ?")
        params.append(category)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM tasks {where_sql} ORDER BY id ASC"

    conn = get_connection(db_path)
    try:
        rows = conn.execute(query, params).fetchall()
        return [row_to_task_dict(row) for row in rows]
    finally:
        conn.close()


def mark_task_completed(
    task_id: int,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Mark a task completed and increment daily_activity atomically.

    Returns:
        (task_dict, already_completed) — task_dict is None if task_id does not exist.
    """
    now_iso = utc_now_iso()
    with db_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None, False

        if row["status"] == "completed":
            return row_to_task_dict(row), True

        conn.execute(
            "UPDATE tasks SET status = 'completed', completed_at = ? WHERE id = ?",
            (now_iso, task_id),
        )
        _adjust_daily_activity(conn, activity_date_from_iso(now_iso), +1, now_iso)
        updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return row_to_task_dict(updated), False


def reopen_task(
    task_id: int,
    db_path: str | Path | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Reopen a completed task (back to pending) and decrement daily_activity atomically.

    Returns:
        (task_dict, was_completed) — task_dict is None if task_id does not exist.
    """
    now_iso = utc_now_iso()
    with db_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None, False

        if row["status"] != "completed":
            return row_to_task_dict(row), False

        original_date = activity_date_from_iso(row["completed_at"])
        conn.execute(
            "UPDATE tasks SET status = 'pending', completed_at = NULL WHERE id = ?",
            (task_id,),
        )
        _adjust_daily_activity(conn, original_date, -1, now_iso)
        updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return row_to_task_dict(updated), True


def delete_task_record(
    task_id: int,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Delete a task and decrement daily_activity atomically if it was completed.

    Returns the deleted task dict, or None if task_id was not found.
    """
    now_iso = utc_now_iso()
    with db_transaction(db_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None

        task_dict = row_to_task_dict(row)
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        if row["status"] == "completed":
            original_date = activity_date_from_iso(row["completed_at"])
            _adjust_daily_activity(conn, original_date, -1, now_iso)
        return task_dict


def get_daily_activity_count(
    activity_date: str | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Return the recorded completed_count for a given YYYY-MM-DD date (defaults to today)."""
    target_date = activity_date or local_today_iso()
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT completed_count FROM daily_activity WHERE activity_date = ?",
            (target_date,),
        ).fetchone()
        return int(row["completed_count"]) if row is not None else 0
    finally:
        conn.close()


def migrate_in_memory_tasks(
    legacy_tasks: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> int:
    """Safely migrate legacy in-memory task dicts into SQLite without deleting or duplicating rows.

    Also increments daily_activity for migrated tasks that were already marked completed.
    Returns the number of tasks inserted.
    """
    if not legacy_tasks:
        return 0

    init_db(db_path)
    inserted = 0
    now_iso = utc_now_iso()

    with db_transaction(db_path) as conn:
        for item in legacy_tasks:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            if not title:
                continue

            status = (
                "completed"
                if item.get("completed") or item.get("status") == "completed"
                else "pending"
            )
            # Skip if an identical title + status task already exists in SQLite.
            existing = conn.execute(
                "SELECT id FROM tasks WHERE title = ? AND status = ? LIMIT 1",
                (title, status),
            ).fetchone()
            if existing is not None:
                continue

            created_at = str(item.get("created_at") or now_iso)
            completed_at = item.get("completed_at") or (now_iso if status == "completed" else None)
            priority = item.get("priority") if item.get("priority") in ("low", "medium", "high") else "medium"
            category = str(item.get("category") or "general").strip() or "general"

            conn.execute(
                """
                INSERT INTO tasks (title, description, priority, category, due_date, status, created_at, completed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (title, str(item.get("description") or "").strip(), priority, category, item.get("due_date"), status, created_at, completed_at),
            )
            if status == "completed":
                _adjust_daily_activity(conn, activity_date_from_iso(completed_at), +1, now_iso)
            inserted += 1

    return inserted
