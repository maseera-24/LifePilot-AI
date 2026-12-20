"""Phase 5 tests: analytics.py SQL aggregation, streaks (no future dates), trends, and /api/stats."""

from datetime import date, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import analytics
import app as flask_app
import database
import task_manager


class TestAnalyticsAndStreaks(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "analytics_test.db"
        database.init_db(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_empty_database_behavior(self) -> None:
        stats = analytics.get_stats("week", db_path=self.db_path)
        self.assertEqual(stats["total_tasks"], 0)
        self.assertEqual(stats["completed_tasks"], 0)
        self.assertEqual(stats["pending_tasks"], 0)
        self.assertEqual(stats["overdue_tasks"], 0)
        self.assertEqual(stats["completion_percentage"], 0.0)
        self.assertEqual(stats["current_streak"], 0)
        self.assertEqual(stats["longest_streak"], 0)
        self.assertEqual(len(stats["daily_series"]), 7)
        self.assertEqual(len(stats["monthly_trend"]), 30)

    def test_streaks_exclude_future_dates_and_track_longest(self) -> None:
        today = date.today()
        future = (today + timedelta(days=2)).isoformat()
        now_iso = database.utc_now_iso()

        # Past 3-day run (10, 9, 8 days ago) + current 2-day run (yesterday, today) + ignored future row.
        dates_and_counts = [
            ((today - timedelta(days=10)).isoformat(), 2),
            ((today - timedelta(days=9)).isoformat(), 1),
            ((today - timedelta(days=8)).isoformat(), 3),
            ((today - timedelta(days=1)).isoformat(), 1),
            (today.isoformat(), 2),
            (future, 5),  # MUST NOT be counted in streak!
        ]
        with database.db_transaction(self.db_path) as conn:
            for d_str, cnt in dates_and_counts:
                conn.execute(
                    "INSERT INTO daily_activity (activity_date, completed_count, created_at) VALUES (?, ?, ?)",
                    (d_str, cnt, now_iso),
                )

        streak = analytics.get_streaks(db_path=self.db_path)
        self.assertEqual(streak["current_streak"], 2)
        self.assertEqual(streak["longest_streak"], 3)
        self.assertEqual(streak["active_days_total"], 5)
        self.assertTrue(streak["completed_today"])

    def test_stats_counts_completion_percentage_and_periods(self) -> None:
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()

        t1 = task_manager.create_task("Done 1", priority="high", category="study", db_path=self.db_path)
        t2 = task_manager.create_task("Done 2", priority="medium", category="coding", db_path=self.db_path)
        task_manager.create_task("Overdue", priority="high", category="study", due_date=yesterday, db_path=self.db_path)
        task_manager.create_task("Upcoming", priority="low", category="personal", due_date=tomorrow, db_path=self.db_path)

        task_manager.complete_task(t1["id"], db_path=self.db_path)
        task_manager.complete_task(t2["id"], db_path=self.db_path)

        stats = analytics.get_stats("today", db_path=self.db_path)
        self.assertEqual(stats["total_tasks"], 4)
        self.assertEqual(stats["completed_tasks"], 2)
        self.assertEqual(stats["pending_tasks"], 2)
        self.assertEqual(stats["overdue_tasks"], 1)
        self.assertEqual(stats["completion_percentage"], 50.0)
        self.assertEqual(stats["completed_today"], 2)
        self.assertEqual(stats["completed_in_period"], 2)
        self.assertEqual(stats["by_priority"]["high"], 2)

        completed_list = analytics.get_completed_tasks("today", db_path=self.db_path)
        self.assertEqual(len(completed_list), 2)

        with self.assertRaises(ValueError):
            analytics.get_stats("decade", db_path=self.db_path)


class TestAnalyticsApiRoutes(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "api_analytics.db")
        self.env_patcher = patch.dict(os.environ, {"LIFEPILOT_DB_PATH": self.db_path})
        self.env_patcher.start()
        database.init_db()
        self.client = flask_app.app.test_client()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.temp_dir.cleanup()

    def test_stats_streak_and_completed_endpoints(self) -> None:
        t = task_manager.create_task("Finish DBMS quiz", category="study")
        task_manager.complete_task(t["id"])

        r_stats = self.client.get("/api/stats?period=week")
        self.assertEqual(r_stats.status_code, 200)
        self.assertEqual(r_stats.get_json()["completed_tasks"], 1)

        self.assertEqual(self.client.get("/api/stats?period=bad").status_code, 400)

        r_streak = self.client.get("/api/streak")
        self.assertEqual(r_streak.status_code, 200)
        self.assertEqual(r_streak.get_json()["current_streak"], 1)

        r_comp = self.client.get("/api/analytics/completed?period=today")
        self.assertEqual(r_comp.status_code, 200)
        self.assertEqual(r_comp.get_json()["count"], 1)


if __name__ == "__main__":
    unittest.main()
