"""Phase 2 tests: task_manager validation, CRUD, filtering/sorting, SQL injection defense,
restart persistence, and Flask /api/tasks routes.

Run with:
    .\\venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

from datetime import date, timedelta
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import app as flask_app
import database
import task_manager


class TestTaskManager(unittest.TestCase):
    """Unit tests for task_manager.py using isolated temporary SQLite databases."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "tasks_test.db"
        database.init_db(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_create_task_defaults_and_full_fields(self) -> None:
        t1 = task_manager.create_task("  Practice Python  ", db_path=self.db_path)
        self.assertEqual(t1["title"], "Practice Python")
        self.assertEqual(t1["description"], "")
        self.assertEqual(t1["priority"], "medium")
        self.assertEqual(t1["category"], "general")
        self.assertIsNone(t1["due_date"])
        self.assertEqual(t1["status"], "pending")
        self.assertFalse(t1["is_overdue"])

        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        t2 = task_manager.create_task(
            title="DBMS Revision",
            description="Normalization and B-trees",
            priority="HIGH",
            category="Study",
            due_date=tomorrow,
            db_path=self.db_path,
        )
        self.assertEqual(t2["priority"], "high")
        self.assertEqual(t2["category"], "study")
        self.assertEqual(t2["due_date"], tomorrow)
        self.assertFalse(t2["is_overdue"])

    def test_validation_rejects_bad_inputs(self) -> None:
        for bad_title in ("", "   ", None, 123, "x" * 201):
            with self.assertRaises(ValueError):
                task_manager.create_task(bad_title, db_path=self.db_path)

        for bad_priority in ("urgent", "critical", 1):
            with self.assertRaises(ValueError):
                task_manager.create_task("Valid", priority=bad_priority, db_path=self.db_path)

        for bad_date in ("tomorrow", "2026-13-40", "21-12-2026", "2026-02-30", 12345):
            with self.assertRaises(ValueError):
                task_manager.create_task("Valid", due_date=bad_date, db_path=self.db_path)

        with self.assertRaises(ValueError):
            task_manager.create_task("Valid", category="c" * 51, db_path=self.db_path)

        with self.assertRaises(ValueError):
            task_manager.create_task("Valid", description="d" * 1001, db_path=self.db_path)

        for bad_id in (0, -3, True, False, "abc", 1.5, None, ""):
            with self.assertRaises(ValueError):
                task_manager.get_task(bad_id, db_path=self.db_path)

        t = task_manager.create_task("Editable", db_path=self.db_path)
        with self.assertRaises(ValueError):
            task_manager.update_task(t["id"], db_path=self.db_path)
        with self.assertRaises(ValueError):
            task_manager.update_task(t["id"], priority="", db_path=self.db_path)
        with self.assertRaises(ValueError):
            task_manager.update_task(t["id"], status="archived", db_path=self.db_path)
        with self.assertRaises(ValueError):
            task_manager.list_tasks(sort_order="sideways", db_path=self.db_path)

    def test_sql_injection_attempts_are_neutralized(self) -> None:
        task_manager.create_task("Safe Task", description="Keep me", category="study", db_path=self.db_path)

        # Injection in sort_by is blocked by strict allowlist.
        with self.assertRaises(ValueError):
            task_manager.list_tasks(sort_by="id; DROP TABLE tasks; --", db_path=self.db_path)

        # Injection strings in search/category are treated strictly as literal data.
        evil = "' OR 1=1 --"
        self.assertEqual(task_manager.list_tasks(search=evil, db_path=self.db_path), [])
        self.assertEqual(task_manager.list_tasks(category=evil, db_path=self.db_path), [])

        # Confirm table still intact.
        remaining = task_manager.list_tasks(db_path=self.db_path)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["title"], "Safe Task")

    def test_edit_complete_reopen_delete_activity_sync(self) -> None:
        today = database.local_today_iso()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        t = task_manager.create_task(
            title="Write lab report",
            priority="low",
            due_date=yesterday,
            db_path=self.db_path,
        )
        self.assertTrue(t["is_overdue"])

        # Edit fields, clear due_date explicitly, and mark completed.
        updated = task_manager.update_task(
            t["id"],
            title="Write DBMS lab report",
            description="Include ER diagram",
            priority="high",
            category="college",
            due_date=None,
            status="completed",
            db_path=self.db_path,
        )
        self.assertEqual(updated["title"], "Write DBMS lab report")
        self.assertEqual(updated["description"], "Include ER diagram")
        self.assertEqual(updated["priority"], "high")
        self.assertEqual(updated["category"], "college")
        self.assertIsNone(updated["due_date"])
        self.assertEqual(updated["status"], "completed")
        self.assertFalse(updated["is_overdue"])
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Updating while already completed must NOT double-increment daily_activity.
        task_manager.update_task(t["id"], priority="medium", status="completed", db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Reopening via update_task decrements daily_activity to 0.
        reopened = task_manager.update_task(t["id"], status="pending", db_path=self.db_path)
        self.assertEqual(reopened["status"], "pending")
        self.assertIsNone(reopened["completed_at"])
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 0)

        # Reopen helper on pending task is a safe no-op.
        _, was_completed = task_manager.reopen_task(t["id"], db_path=self.db_path)
        self.assertFalse(was_completed)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 0)

        # Complete -> reopen via reopen_task -> complete -> delete completed.
        task_manager.complete_task(t["id"], db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)
        _, was_completed = task_manager.reopen_task(t["id"], db_path=self.db_path)
        self.assertTrue(was_completed)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 0)
        task_manager.complete_task(t["id"], db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)
        task_manager.delete_task(t["id"], db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 0)

    def test_search_filter_sort_overdue_and_pagination(self) -> None:
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        next_week = (date.today() + timedelta(days=7)).isoformat()

        t_low = task_manager.create_task("Alpha notes", priority="low", category="notes", due_date=next_week, db_path=self.db_path)
        t_high = task_manager.create_task("Beta Python", priority="high", category="study", due_date=yesterday, db_path=self.db_path)
        t_med = task_manager.create_task("Gamma DBMS", description="SQL practice", priority="medium", category="study", due_date=tomorrow, db_path=self.db_path)
        task_manager.create_task("No deadline task", priority="low", category="personal", due_date=None, db_path=self.db_path)
        task_manager.complete_task(t_low["id"], db_path=self.db_path)

        # Status & category filters
        self.assertEqual(len(task_manager.list_tasks(status="pending", db_path=self.db_path)), 3)
        self.assertEqual(len(task_manager.list_tasks(status="completed", db_path=self.db_path)), 1)
        self.assertEqual(len(task_manager.list_tasks(category="study", db_path=self.db_path)), 2)
        self.assertEqual(task_manager.get_categories(db_path=self.db_path), ["notes", "personal", "study"])

        # Case-insensitive search across title & description
        self.assertEqual([t["id"] for t in task_manager.list_tasks(search="python", db_path=self.db_path)], [t_high["id"]])
        self.assertEqual([t["id"] for t in task_manager.list_tasks(search="sql", db_path=self.db_path)], [t_med["id"]])

        # Overdue only
        overdue = task_manager.list_tasks(overdue_only=True, db_path=self.db_path)
        self.assertEqual([t["id"] for t in overdue], [t_high["id"]])

        # Sort by priority (high -> medium -> low -> low)
        by_prio = task_manager.list_tasks(sort_by="priority", sort_order="asc", db_path=self.db_path)
        self.assertEqual([t["priority"] for t in by_prio], ["high", "medium", "low", "low"])

        # Sort by due_date ascending puts dated tasks first and NULL last
        by_due = task_manager.list_tasks(sort_by="due_date", sort_order="asc", db_path=self.db_path)
        self.assertEqual(by_due[0]["id"], t_high["id"])
        self.assertIsNone(by_due[-1]["due_date"])

        # Sort by created_at descending
        by_created = task_manager.list_tasks(sort_by="created_at", sort_order="desc", db_path=self.db_path)
        self.assertEqual(len(by_created), 4)

        # Pagination
        page1 = task_manager.list_tasks(limit=2, offset=0, db_path=self.db_path)
        page2 = task_manager.list_tasks(limit=2, offset=2, db_path=self.db_path)
        self.assertEqual(len(page1), 2)
        self.assertEqual(len(page2), 2)

    def test_persistence_across_process_restart(self) -> None:
        env = dict(os.environ, LIFEPILOT_DB_PATH=str(self.db_path))
        create_code = (
            "import task_manager; "
            "t = task_manager.create_task('Restart Task', description='Keep after reboot', priority='high', category='study', due_date='2026-12-30'); "
            "task_manager.update_task(t['id'], status='completed'); "
            "print(t['id'])"
        )
        r1 = subprocess.run([sys.executable, "-c", create_code], env=env, capture_output=True, text=True, check=True)
        task_id = int(r1.stdout.strip())

        read_code = (
            "import task_manager, database; "
            f"t = task_manager.get_task({task_id}); "
            "assert t is not None; "
            "assert t['title'] == 'Restart Task'; "
            "assert t['priority'] == 'high'; "
            "assert t['status'] == 'completed'; "
            "assert database.get_daily_activity_count() == 1; "
            "print('OK')"
        )
        r2 = subprocess.run([sys.executable, "-c", read_code], env=env, capture_output=True, text=True, check=True)
        self.assertEqual(r2.stdout.strip(), "OK")


class TestTaskApiRoutes(unittest.TestCase):
    """Integration tests for Flask /api/tasks endpoints."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "api_tasks_test.db")
        self.env_patcher = patch.dict(os.environ, {"LIFEPILOT_DB_PATH": self.db_path})
        self.env_patcher.start()
        database.init_db()
        self.client = flask_app.app.test_client()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.temp_dir.cleanup()

    def test_full_api_crud_lifecycle(self) -> None:
        # Initially empty
        r = self.client.get("/api/tasks")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["count"], 0)

        # Invalid POST bodies
        self.assertEqual(self.client.post("/api/tasks", data="bad", content_type="text/plain").status_code, 400)
        self.assertEqual(self.client.post("/api/tasks", json={"title": "   "}).status_code, 400)
        self.assertEqual(self.client.post("/api/tasks", json={"title": "Ok", "priority": "invalid"}).status_code, 400)
        self.assertEqual(self.client.post("/api/tasks", json={"title": "Ok", "due_date": "not-a-date"}).status_code, 400)

        # Create task
        created_resp = self.client.post(
            "/api/tasks",
            json={
                "title": "Build LifePilot API",
                "description": "Add CRUD endpoints",
                "priority": "high",
                "category": "coding",
                "due_date": "2026-12-30",
            },
        )
        self.assertEqual(created_resp.status_code, 201)
        task_id = created_resp.get_json()["task"]["id"]

        # Filter, search, sort, SQL-injection safety
        filtered = self.client.get(
            "/api/tasks?priority=high&category=coding&search=lifepilot&sort=priority&order=asc"
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.get_json()["count"], 1)
        self.assertEqual(filtered.get_json()["categories"], ["coding"])

        self.assertEqual(self.client.get("/api/tasks?limit=abc").status_code, 400)
        self.assertEqual(self.client.get("/api/tasks?sort=id;DROP%20TABLE%20tasks").status_code, 400)
        self.assertEqual(self.client.get("/api/tasks?priority=bogus").status_code, 400)
        self.assertEqual(self.client.get("/api/tasks?status=unknown").status_code, 400)

        # PUT update & complete
        upd = self.client.put(
            f"/api/tasks/{task_id}",
            json={"priority": "medium", "status": "completed", "due_date": None},
        )
        self.assertEqual(upd.status_code, 200)
        upd_task = upd.get_json()["task"]
        self.assertEqual(upd_task["priority"], "medium")
        self.assertEqual(upd_task["status"], "completed")
        self.assertIsNone(upd_task["due_date"])
        self.assertEqual(database.get_daily_activity_count(), 1)

        # PUT reopen -> daily_activity returns to 0
        reopen = self.client.put(f"/api/tasks/{task_id}", json={"status": "pending"})
        self.assertEqual(reopen.status_code, 200)
        self.assertEqual(database.get_daily_activity_count(), 0)

        # Complete again via PUT, then delete -> daily_activity returns to 0
        self.assertEqual(self.client.put(f"/api/tasks/{task_id}", json={"status": "completed"}).status_code, 200)
        self.assertEqual(database.get_daily_activity_count(), 1)

        # Invalid / missing PUT
        self.assertEqual(self.client.put("/api/tasks/999", json={"priority": "low"}).status_code, 404)
        self.assertEqual(self.client.put("/api/tasks/abc", json={"priority": "low"}).status_code, 400)
        self.assertEqual(self.client.put(f"/api/tasks/{task_id}", json={}).status_code, 400)
        self.assertEqual(self.client.put(f"/api/tasks/{task_id}", data="bad", content_type="text/plain").status_code, 400)

        # DELETE task
        dele = self.client.delete(f"/api/tasks/{task_id}")
        self.assertEqual(dele.status_code, 200)
        self.assertEqual(database.get_daily_activity_count(), 0)
        self.assertEqual(self.client.delete(f"/api/tasks/{task_id}").status_code, 404)
        self.assertEqual(self.client.delete("/api/tasks/notanumber").status_code, 400)


if __name__ == "__main__":
    unittest.main()

