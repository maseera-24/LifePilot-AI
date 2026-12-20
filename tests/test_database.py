"""Phase 1 tests: SQLite schema, persistence, daily_activity consistency, migration, and agent wiring.

Run with:
    .\\venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from google.genai import types

import agent
import app as flask_app
import database


class TestDatabaseLayer(unittest.TestCase):
    """Tests for database.py using isolated temporary SQLite databases."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_lifepilot.db"
        database.init_db(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_schema_initializes_all_tables_and_indexes(self) -> None:
        conn = database.get_connection(self.db_path)
        try:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            indexes = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
        finally:
            conn.close()

        expected_tables = {
            "tasks",
            "conversations",
            "study_plans",
            "study_plan_items",
            "daily_activity",
        }
        expected_indexes = {
            "idx_tasks_status_due",
            "idx_tasks_completed_at",
            "idx_conversations_session",
            "idx_plan_items_plan_id",
        }
        self.assertTrue(expected_tables.issubset(tables))
        self.assertTrue(expected_indexes.issubset(indexes))

    def test_task_crud_and_persistence_across_connections(self) -> None:
        created = database.create_task(
            title="Practice SQL",
            description="Review joins and indexes",
            priority="high",
            category="study",
            due_date="2026-12-21",
            db_path=self.db_path,
        )
        self.assertEqual(created["id"], 1)
        self.assertEqual(created["status"], "pending")
        self.assertFalse(created["completed"])

        # Re-open from a fresh connection to simulate server restart.
        fetched = database.get_task_by_id(created["id"], db_path=self.db_path)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["title"], "Practice SQL")
        self.assertEqual(fetched["priority"], "high")
        self.assertEqual(fetched["category"], "study")
        self.assertEqual(fetched["due_date"], "2026-12-21")

        # Complete, verify persistence, then delete.
        completed, already = database.mark_task_completed(created["id"], db_path=self.db_path)
        self.assertFalse(already)
        self.assertEqual(completed["status"], "completed")
        self.assertIsNotNone(completed["completed_at"])

        deleted = database.delete_task_record(created["id"], db_path=self.db_path)
        self.assertIsNotNone(deleted)
        self.assertIsNone(database.get_task_by_id(created["id"], db_path=self.db_path))

    def test_daily_activity_consistency_complete_reopen_delete(self) -> None:
        today = database.local_today_iso()
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 0)

        t1 = database.create_task("Task 1", db_path=self.db_path)
        t2 = database.create_task("Task 2", db_path=self.db_path)
        t3 = database.create_task("Task 3", db_path=self.db_path)

        # Completing pending task increments count (+1).
        _, already = database.mark_task_completed(t1["id"], db_path=self.db_path)
        self.assertFalse(already)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Completing an already-completed task does NOT double-count.
        _, already = database.mark_task_completed(t1["id"], db_path=self.db_path)
        self.assertTrue(already)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Completing a second task increments to 2.
        database.mark_task_completed(t2["id"], db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 2)

        # Reopening a completed task decrements to 1 and clears completed_at.
        reopened, was_completed = database.reopen_task(t1["id"], db_path=self.db_path)
        self.assertTrue(was_completed)
        self.assertEqual(reopened["status"], "pending")
        self.assertIsNone(reopened["completed_at"])
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Reopening an already-pending task is a no-op.
        _, was_completed_again = database.reopen_task(t1["id"], db_path=self.db_path)
        self.assertFalse(was_completed_again)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Deleting a pending task leaves daily_activity unchanged.
        database.delete_task_record(t3["id"], db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 1)

        # Deleting a completed task decrements daily_activity to 0.
        database.delete_task_record(t2["id"], db_path=self.db_path)
        self.assertEqual(database.get_daily_activity_count(today, self.db_path), 0)

        # Deleting a missing task returns None safely.
        self.assertIsNone(database.delete_task_record(999, db_path=self.db_path))

    def test_constraints_and_foreign_key_cascade(self) -> None:
        # Invalid priority rejected by CHECK constraint.
        with self.assertRaises(sqlite3.IntegrityError):
            database.create_task("Bad priority", priority="urgent", db_path=self.db_path)

        # UNIQUE study_plans.plan_date and ON DELETE CASCADE on study_plan_items.
        with database.db_transaction(self.db_path) as conn:
            cur = conn.execute(
                "INSERT INTO study_plans (plan_date, title, total_hours, created_at) VALUES (?, ?, ?, ?)",
                ("2026-12-22", "Plan A", 3.0, database.utc_now_iso()),
            )
            plan_id = cur.lastrowid
            conn.execute(
                "INSERT INTO study_plan_items (plan_id, subject, start_time, end_time) VALUES (?, ?, ?, ?)",
                (plan_id, "Python", "09:00", "10:00"),
            )

        with self.assertRaises(sqlite3.IntegrityError):
            with database.db_transaction(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO study_plans (plan_date, title, total_hours, created_at) VALUES (?, ?, ?, ?)",
                    ("2026-12-22", "Duplicate Plan", 2.0, database.utc_now_iso()),
                )

        with database.db_transaction(self.db_path) as conn:
            conn.execute("DELETE FROM study_plans WHERE id = ?", (plan_id,))
            remaining = conn.execute(
                "SELECT COUNT(*) AS cnt FROM study_plan_items WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()["cnt"]
            self.assertEqual(remaining, 0)

    def test_transaction_rolls_back_on_error(self) -> None:
        with self.assertRaises(RuntimeError):
            with database.db_transaction(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO tasks (title, created_at) VALUES (?, ?)",
                    ("Should roll back", database.utc_now_iso()),
                )
                raise RuntimeError("Simulated crash before commit")

        self.assertEqual(database.list_tasks(db_path=self.db_path), [])

    def test_safe_legacy_in_memory_migration_is_idempotent(self) -> None:
        # Existing DB row must be preserved.
        database.create_task("Existing DB task", db_path=self.db_path)

        legacy = [
            {"id": 1, "title": "Practice Python", "completed": False},
            {"id": 2, "title": "Finish DBMS notes", "completed": True},
        ]
        first_run = database.migrate_in_memory_tasks(legacy, db_path=self.db_path)
        second_run = database.migrate_in_memory_tasks(legacy, db_path=self.db_path)

        self.assertEqual(first_run, 2)
        self.assertEqual(second_run, 0)

        all_tasks = database.list_tasks(db_path=self.db_path)
        titles = [t["title"] for t in all_tasks]
        self.assertEqual(titles, ["Existing DB task", "Practice Python", "Finish DBMS notes"])
        self.assertEqual(database.get_daily_activity_count(database.local_today_iso(), self.db_path), 1)


class TestAgentAndFlaskSQLiteIntegration(unittest.TestCase):
    """Tests that existing v1 agent tools and Flask routes persist via SQLite."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "agent_test.db")
        self.env_patcher = patch.dict(os.environ, {"LIFEPILOT_DB_PATH": self.db_path})
        self.env_patcher.start()
        database.init_db()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.temp_dir.cleanup()

    def test_existing_agent_tools_persist_to_sqlite(self) -> None:
        self.assertEqual(agent.view_tasks()["total"], 0)
        self.assertFalse(agent.add_task("   ")["success"])

        added = agent.add_task("Study Python decorators")
        self.assertTrue(added["success"])
        task_id = added["task"]["id"]

        viewed = agent.view_tasks()
        self.assertEqual(viewed["total"], 1)
        self.assertEqual(viewed["pending"], 1)

        completed = agent.complete_task(float(task_id))
        self.assertTrue(completed["success"])
        self.assertFalse(completed["already_completed"])

        completed_again = agent.complete_task(task_id)
        self.assertTrue(completed_again["already_completed"])

        self.assertFalse(agent.complete_task(True)["success"])
        self.assertFalse(agent.complete_task(999)["success"])
        self.assertEqual(database.get_daily_activity_count(), 1)

    def test_agent_initialize_storage_migrates_legacy_tasks(self) -> None:
        agent.tasks.clear()
        agent.tasks.append({"id": 1, "title": "Legacy Task", "completed": False})
        migrated = agent.initialize_storage()
        self.assertEqual(migrated, 1)
        self.assertEqual(agent.tasks, [])
        self.assertEqual([t["title"] for t in agent.get_tasks_snapshot()], ["Legacy Task"])

    def test_flask_chat_workflow_persists_with_mocked_gemini(self) -> None:
        client = flask_app.app.test_client()
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.post("/chat", json={"message": "  "}).status_code, 400)

        fc_part = types.Part.from_function_call(
            name="add_task", args={"title": "Revise Operating Systems"}
        )
        resp_tool = SimpleNamespace(
            function_calls=[fc_part.function_call],
            candidates=[SimpleNamespace(content=types.Content(role="model", parts=[fc_part]))],
            text=None,
        )
        resp_final = SimpleNamespace(
            function_calls=[],
            candidates=[
                SimpleNamespace(
                    content=types.Content(
                        role="model",
                        parts=[types.Part.from_text(text="Added your OS revision task!")],
                    )
                )
            ],
            text="Added your OS revision task!",
        )

        class FakeModels:
            def __init__(self, responses):
                self._responses = list(responses)

            def generate_content(self, model, contents, config):
                return self._responses.pop(0)

        fake_client = SimpleNamespace(models=FakeModels([resp_tool, resp_final]))
        with patch("agent.create_client", return_value=fake_client):
            res = client.post("/chat", json={"message": "Add a task to revise OS"})

        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        self.assertEqual(payload["tools_used"], ["add_task"])
        self.assertEqual(len(payload["tasks"]), 1)

        # Confirm task is persisted in SQLite on disk.
        persisted = database.list_tasks(db_path=self.db_path)
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["title"], "Revise Operating Systems")


if __name__ == "__main__":
    unittest.main()
