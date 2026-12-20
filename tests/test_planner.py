"""Phase 4 tests: planner.py validation, schedule generation, persistence, rescheduling, and /api/plans."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app as flask_app
import database
import planner
import task_manager


class TestStudyPlanner(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "planner_test.db"
        database.init_db(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_priority_weighted_schedule_respects_hours_and_breaks(self) -> None:
        items = planner.build_schedule(
            available_hours=3.0,
            subjects=["Python", "DBMS", "Computer Networks"],
            priorities={"Python": "high", "DBMS": "medium", "Computer Networks": "low"},
            preferences="morning",
        )
        # Contains breaks and no overlaps, total duration == 180 min
        study_items = [i for i in items if i["subject"] != "Short Break"]
        self.assertEqual(len(study_items), 3)
        self.assertEqual(study_items[0]["subject"], "Python")

        py_dur = planner.parse_hhmm(study_items[0]["end_time"]) - planner.parse_hhmm(study_items[0]["start_time"])
        cn_dur = planner.parse_hhmm(study_items[2]["end_time"]) - planner.parse_hhmm(study_items[2]["start_time"])
        self.assertGreater(py_dur, cn_dur)

        total_min = sum(planner.parse_hhmm(i["end_time"]) - planner.parse_hhmm(i["start_time"]) for i in items)
        self.assertEqual(total_min, 180)
        self.assertEqual(items[0]["start_time"], "09:00")

    def test_validator_catches_overlaps_excess_hours_and_bad_subjects(self) -> None:
        with self.assertRaises(ValueError):
            planner.create_plan("2026-12-21", 0.2, ["Python"], db_path=self.db_path)
        with self.assertRaises(ValueError):
            planner.create_plan("2026-12-21", 15, ["Python"], db_path=self.db_path)
        with self.assertRaises(ValueError):
            planner.create_plan("2026-12-21", 2, [], db_path=self.db_path)
        with self.assertRaises(ValueError):
            planner.create_plan("bad-date", 2, ["Python"], db_path=self.db_path)
        with self.assertRaises(ValueError):
            planner.build_schedule(0.5, ["A", "B", "C"])  # < 15 min per subject

        with self.assertRaises(ValueError):
            planner.validate_schedule_items(
                [
                    {"subject": "A", "start_time": "09:00", "end_time": "10:00"},
                    {"subject": "B", "start_time": "09:30", "end_time": "10:30"},
                ],
                available_hours=2,
            )
        with self.assertRaises(ValueError):
            planner.validate_schedule_items(
                [{"subject": "TooLong", "start_time": "09:00", "end_time": "13:00"}],
                available_hours=5,
            )
        with self.assertRaises(ValueError):
            planner.validate_schedule_items(
                [{"subject": "OverBudget", "start_time": "09:00", "end_time": "11:30"}],
                available_hours=2,
            )

    def test_save_no_silent_overwrite_reschedule_and_complete_session(self) -> None:
        plan = planner.create_plan(
            plan_date="2026-12-25",
            available_hours=2.0,
            subjects=["Python", "DBMS"],
            preferences="afternoon",
            db_path=self.db_path,
        )
        self.assertEqual(plan["plan_date"], "2026-12-25")
        self.assertEqual(plan["items"][0]["start_time"], "14:00")

        # Refuses silent overwrite
        with self.assertRaises(FileExistsError):
            planner.create_plan("2026-12-25", 1.5, ["OS"], db_path=self.db_path)

        # Explicit replace works
        replaced = planner.create_plan(
            "2026-12-25", 1.5, ["OS", "CN"], replace_existing=True, db_path=self.db_path
        )
        self.assertEqual(replaced["total_hours"], 1.5)

        first_item = replaced["items"][0]
        second_item = replaced["items"][1]

        # Overlapping reschedule rejected
        with self.assertRaises(ValueError):
            planner.update_plan_item(
                first_item["id"],
                start_time=second_item["start_time"],
                end_time=second_item["end_time"],
                db_path=self.db_path,
            )

        # Valid reschedule & complete
        updated = planner.update_plan_item(
            first_item["id"],
            start_time="08:00",
            end_time="08:40",
            status="completed",
            db_path=self.db_path,
        )
        self.assertEqual(updated["start_time"], "08:00")
        self.assertEqual(updated["status"], "completed")

        # Reschedule task helper
        task = task_manager.create_task("Revise OS", db_path=self.db_path)
        moved = planner.reschedule_task(task["id"], "2026-12-26", db_path=self.db_path)
        self.assertEqual(moved["due_date"], "2026-12-26")

        # Delete plan cascades
        self.assertTrue(planner.delete_plan(replaced["id"], db_path=self.db_path))
        self.assertIsNone(planner.get_plan_by_date("2026-12-25", db_path=self.db_path))


class TestPlannerApiRoutes(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "api_planner.db")
        self.env_patcher = patch.dict(os.environ, {"LIFEPILOT_DB_PATH": self.db_path})
        self.env_patcher.start()
        database.init_db()
        self.client = flask_app.app.test_client()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.temp_dir.cleanup()

    def test_planner_api_lifecycle(self) -> None:
        self.assertEqual(self.client.get("/api/plans").status_code, 200)
        self.assertEqual(self.client.get("/api/plans/2026-12-25").status_code, 404)

        resp = self.client.post(
            "/api/plans",
            json={
                "date": "2026-12-25",
                "available_hours": 3,
                "subjects": ["Python", "DBMS"],
                "priorities": {"Python": "high", "DBMS": "medium"},
                "preferences": "morning",
            },
        )
        self.assertEqual(resp.status_code, 201)
        plan = resp.get_json()["plan"]
        self.assertEqual(plan["plan_date"], "2026-12-25")

        # Duplicate without replace_existing -> 409 Conflict
        dup = self.client.post(
            "/api/plans",
            json={"date": "2026-12-25", "available_hours": 2, "subjects": ["OS"]},
        )
        self.assertEqual(dup.status_code, 409)

        # GET by date
        got = self.client.get("/api/plans/2026-12-25")
        self.assertEqual(got.status_code, 200)

        # PUT item completion
        item_id = plan["items"][0]["id"]
        upd = self.client.put(f"/api/plans/items/{item_id}", json={"status": "completed"})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.get_json()["item"]["status"], "completed")

        # DELETE plan
        dele = self.client.delete(f"/api/plans/{plan['id']}")
        self.assertEqual(dele.status_code, 200)
        self.assertEqual(self.client.delete(f"/api/plans/{plan['id']}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
