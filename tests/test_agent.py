"""Phase 3 tests: Multi-tool Gemini agent, allowlist security, loop protection, and session memory."""

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from google.genai import errors as genai_errors, types

import agent
import app as flask_app
import database


class FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.seen_contents = []

    def generate_content(self, model, contents, config):
        self.seen_contents.append(list(contents))
        return self._responses.pop(0)


class TestAdvancedAgent(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "agent_v2_test.db")
        self.env_patcher = patch.dict(os.environ, {"LIFEPILOT_DB_PATH": self.db_path})
        self.env_patcher.start()
        database.init_db()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.temp_dir.cleanup()

    def test_all_11_tools_are_allowlisted_and_unknown_tool_blocked(self) -> None:
        expected = {
            "add_task", "view_tasks", "edit_task", "delete_task", "complete_task",
            "create_study_plan", "view_study_plan", "reschedule_task",
            "get_productivity_stats", "get_streak", "get_completed_tasks",
        }
        self.assertEqual(set(agent.TOOL_FUNCTIONS.keys()), expected)

        blocked = agent._execute_tool("exec_python", {"code": "import os"})
        self.assertFalse(blocked["success"])
        self.assertIn("not allowed", blocked["error"])

    def test_all_tool_functions_work_against_sqlite(self) -> None:
        # Task tools
        added = agent.add_task("Study Python", description="OOP basics", priority="high", category="study", due_date="2026-12-25")
        self.assertTrue(added["success"])
        tid = added["task"]["id"]

        viewed = agent.view_tasks(status="pending", priority="high")
        self.assertEqual(viewed["total"], 1)

        edited = agent.edit_task(tid, priority="medium", due_date="2026-12-26")
        self.assertTrue(edited["success"])
        self.assertEqual(edited["task"]["priority"], "medium")

        resched = agent.reschedule_task(tid, "2026-12-27")
        self.assertTrue(resched["success"])
        self.assertEqual(resched["task"]["due_date"], "2026-12-27")

        # Planner tools
        plan_res = agent.create_study_plan("2026-12-27", 2.0, ["Python", "DBMS"], preferences="morning")
        self.assertTrue(plan_res["success"])
        self.assertIsNotNone(agent.view_study_plan("2026-12-27")["plan"])
        # Duplicate plan blocked without replace_existing
        dup_plan = agent.create_study_plan("2026-12-27", 2.0, ["OS"])
        self.assertFalse(dup_plan["success"])

        # Complete & Analytics tools
        comp = agent.complete_task(tid)
        self.assertTrue(comp["success"])
        stats = agent.get_productivity_stats("week")
        self.assertEqual(stats["completed_tasks"], 1)
        streak = agent.get_streak()
        self.assertEqual(streak["current_streak"], 1)
        comp_list = agent.get_completed_tasks("today")
        self.assertEqual(comp_list["count"], 1)

        # Delete tool
        dele = agent.delete_task(tid)
        self.assertTrue(dele["success"])
        self.assertEqual(agent.view_tasks()["total"], 0)
        self.assertFalse(agent.delete_task(999)["success"])

    def test_multi_tool_sequential_execution_and_loop_limit(self) -> None:
        # Simulate: add_task -> view_tasks -> create_study_plan -> final answer
        fc1 = types.Part.from_function_call(name="add_task", args={"title": "DBMS Revision", "priority": "high"})
        fc2 = types.Part.from_function_call(name="view_tasks", args={"status": "pending"})
        fc3 = types.Part.from_function_call(
            name="create_study_plan",
            args={"date": "2026-12-28", "available_hours": 2, "subjects": ["DBMS Revision"]},
        )
        responses = [
            SimpleNamespace(function_calls=[fc1.function_call], candidates=[SimpleNamespace(content=types.Content(role="model", parts=[fc1]))], text=None),
            SimpleNamespace(function_calls=[fc2.function_call], candidates=[SimpleNamespace(content=types.Content(role="model", parts=[fc2]))], text=None),
            SimpleNamespace(function_calls=[fc3.function_call], candidates=[SimpleNamespace(content=types.Content(role="model", parts=[fc3]))], text=None),
            SimpleNamespace(function_calls=[], candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="All set!")]))], text="All set!"),
        ]
        fake_client = SimpleNamespace(models=FakeModels(responses))
        result = agent.run_agent("Add DBMS, check tasks, and plan 2 hours tomorrow", session_id="s1", client=fake_client)
        self.assertEqual(result["tools_used"], ["add_task", "view_tasks", "create_study_plan"])
        self.assertEqual(result["reply"], "All set!")
        self.assertIsNotNone(agent.view_study_plan("2026-12-28")["plan"])

        # Infinite loop cap
        loop_fc = types.Part.from_function_call(name="get_streak", args={})
        loop_resp = SimpleNamespace(
            function_calls=[loop_fc.function_call],
            candidates=[SimpleNamespace(content=types.Content(role="model", parts=[loop_fc]))],
            text=None,
        )
        loop_client = SimpleNamespace(models=FakeModels([loop_resp] * 10))
        loop_out = agent.run_agent("loop", client=loop_client)
        self.assertEqual(len(loop_out["tools_used"]), agent.MAX_TOOL_ITERATIONS)
        self.assertIn("maximum number of tool steps", loop_out["reply"])

    def test_session_isolated_bounded_memory_and_reset(self) -> None:
        agent.save_message("alice", "user", "Secret Alice note")
        agent.save_message("alice", "model", "Saved Alice note")
        agent.save_message("bob", "user", "Bob message")

        alice_hist = agent.get_recent_history("alice")
        bob_hist = agent.get_recent_history("bob")
        self.assertEqual(len(alice_hist), 2)
        self.assertEqual(len(bob_hist), 1)
        self.assertNotIn("Alice", bob_hist[0]["text"])

        # Bounded retrieval
        for i in range(15):
            agent.save_message("bob", "user", f"msg {i}")
        self.assertEqual(len(agent.get_recent_history("bob", limit=5)), 5)

        # Reset clears ONLY alice
        agent.clear_session_history("alice")
        self.assertEqual(agent.get_recent_history("alice"), [])
        self.assertGreater(len(agent.get_recent_history("bob")), 0)

    def test_chat_api_history_reset_and_api_failure_handling(self) -> None:
        client = flask_app.app.test_client()
        resp_final = SimpleNamespace(
            function_calls=[],
            candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="Remembered!")]))],
            text="Remembered!",
        )
        fake_client = SimpleNamespace(models=FakeModels([resp_final]))
        with patch("agent.create_client", return_value=fake_client):
            r = client.post("/chat", json={"message": "Hello"})
        self.assertEqual(r.status_code, 200)

        h = client.get("/api/chat/history")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(len(h.get_json()["history"]), 2)

        # 503 error mapped gracefully
        with patch("app.run_agent", side_effect=genai_errors.APIError(503, {"error": {"message": "high demand"}})):
            err = client.post("/chat", json={"message": "test"})
        self.assertEqual(err.status_code, 503)

        # Reset chat history
        rst = client.post("/api/chat/reset")
        self.assertEqual(rst.status_code, 200)
        self.assertEqual(client.get("/api/chat/history").get_json()["history"], [])


if __name__ == "__main__":
    unittest.main()
