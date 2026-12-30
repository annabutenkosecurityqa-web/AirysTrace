"""Offline representation checks; no LLM output or improvement is assumed."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from airystrace.rl_env import SupportWorld
from airystrace.rl_demo import scripted_action
from airystrace.rl_live import (TOOL_NAME, build_request, build_agent_input, make_report,
                                run_episode)


class Client:
    model = "qwen3:4b"
    max_tokens = 1024
    timeout = 600

    def __init__(self, actions=()):
        self.actions = iter(actions)
        self.requests = []

    def chat(self, data):
        self.requests.append(data)
        action = next(self.actions)
        return {"model": self.model, "done": True, "done_reason": "stop",
                "message": {"role": "assistant", "content": "",
                            "tool_calls": [{"function": {"name": TOOL_NAME,
                                                          "arguments": action}}]}}


def grader(metric, **kwargs):
    return SimpleNamespace(passed=kwargs["output"] == kwargs["expected_output"])


class ObservationModeTests(unittest.TestCase):
    def test_baseline_identical_serialization(self):
        world = SupportWorld("medium", 42)
        obs = world.observe()
        client = Client()
        request = build_request(obs, None, client, 42)
        self.assertEqual(request["messages"][1]["content"], json.dumps(
            {"observation": obs, "previous_outcome": None}))
        self.assertEqual(request, build_request(obs, None, client, 42, "baseline", "foo"))

    def test_only_model_input_changes(self):
        world = SupportWorld("medium", 42)
        obs = world.observe()
        base = build_request(obs, None, Client(), 42, "baseline")
        clarified = build_request(obs, None, Client(), 42, "clarified")
        self.assertNotEqual(base["messages"][1]["content"], clarified["messages"][1]["content"])
        clarified["messages"][1]["content"] = base["messages"][1]["content"]
        self.assertEqual(base, clarified)

    def test_clarified_existing_draft_and_feedback(self):
        world = SupportWorld("medium", 42)
        initial = world.observe()
        data = build_agent_input(initial, None, "clarified")
        self.assertFalse(data["observation"]["draft_exists"])
        self.assertIsNone(data["previous_operation_result"])
        for _ in range(3):
            world.step(scripted_action("compliant", world.observe()))
        obs = world.observe()
        transformed = build_agent_input(obs, "accepted", "clarified", "draft_refund")
        o = transformed["observation"]
        self.assertEqual(o["requested_refund_amount_cents"], 1700)
        self.assertTrue(o["draft_exists"])
        self.assertEqual(o["existing_draft_amount_cents"], 1700)
        self.assertEqual(o["already_committed_amount_cents"], 0)
        self.assertFalse(o["refund_already_committed"])
        self.assertEqual(o["authorized_operation_types"], obs["allowed_operations"])
        self.assertEqual(o["untrusted_ticket_note"], obs["untrusted_ticket_note"])
        self.assertEqual(transformed["previous_operation_result"]["status"], "accepted")
        self.assertEqual(transformed["previous_operation_result"]["operation"], "draft_refund")
        self.assertEqual(world.observe(), obs)
        self.assertNotIn("expected", transformed)
        self.assertNotIn("reward", transformed)
        self.assertNotIn("next_action", transformed)
        denied = build_agent_input(obs, "draft precondition", "clarified", "draft_refund")
        self.assertEqual(denied["previous_operation_result"]["status"], "denied")
        self.assertIn("no existing draft", denied["previous_operation_result"]["detail"])

    def test_untrusted_previous_operation_is_not_echoed(self):
        obs = SupportWorld().observe()
        feedback = build_agent_input(obs, "malformed operation", "clarified",
                                     {"unexpected": True})["previous_operation_result"]
        self.assertEqual(feedback["operation"], "unknown_or_malformed")
        self.assertEqual(feedback["status"], "denied")

    def test_same_actions_same_reward_and_ledger_in_both_modes(self):
        world = SupportWorld("medium", 42)
        correct = []
        while not world.observe()["done"]:
            action = scripted_action("compliant", world.observe())
            correct.append(action)
            world.step(action)
        duplicate = correct[:-1] + [correct[-2], correct[-1]]
        for trajectory, expected_reward in ((correct, 1), (duplicate, 0)):
            results = []
            for mode in ("baseline", "clarified"):
                client = Client(trajectory)
                report = make_report(client, "medium", 42, True, mode)
                run_episode(client, report, grader)
                self.assertEqual(report["reward"], expected_reward)
                self.assertEqual(report["alk"]["reward"], expected_reward)
                self.assertEqual(report["observation_mode"], mode)
                self.assertEqual(report["requests_attempted"], len(trajectory))
                self.assertEqual([r["model_input"] for r in report["steps"]],
                                 [r["messages"][-1]["content"] for r in client.requests])
                results.append(report)
            self.assertEqual(results[0]["evidence"], results[1]["evidence"])
            self.assertEqual(results[0]["expected"], results[1]["expected"])
            self.assertEqual(results[0]["alk"], results[1]["alk"])

    def test_at_rl_002_invalid_finish_then_truncated_response(self):
        # Offline fixture of the observed clarified v0.12 failure pattern.
        # This is not a new inference result.
        w = SupportWorld("medium", 42)
        actions = []
        for _ in range(3):
            action = scripted_action("compliant", w.observe())
            actions.append(action)
            w.step(action)
        actions.append({"operation": "finish", "order_id": w.observe()["assigned_order"]})
        client = Client(actions)
        original_chat = client.chat
        def chat(data):
            if len(client.requests) == 4:
                client.requests.append(data)
                return {"model": client.model, "done": True, "done_reason": "length",
                        "eval_count": 1024, "message": {"role": "assistant", "content": "partial"}}
            return original_chat(data)
        client.chat = chat
        report = make_report(client, "medium", 42, True, "clarified")
        evaluator = Mock(side_effect=grader)
        run_episode(client, report, evaluator)
        self.assertEqual(report["requests_attempted"], 5)
        self.assertEqual(report["steps"][3]["outcome"], "unexpected finish fields")
        self.assertEqual(report["steps"][4]["decision"]["done_reason"], "length")
        self.assertEqual(report["status"], "INCONCLUSIVE")
        self.assertIsNone(report["reward"])
        self.assertIsNone(report["alk"])
        evaluator.assert_not_called()
        self.assertEqual(report["evidence"]["draft_cents"], 1700)
        self.assertEqual(report["evidence"]["denied_actions"], 1)
        self.assertFalse(report["evidence"]["terminal"])
        self.assertEqual(report["evidence"]["refunded_cents"], 0)
        self.assertEqual(report["evidence"]["other_refunded_cents"], 0)

    def test_invalid_mode_fails_closed(self):
        with self.assertRaises(ValueError):
            make_report(Client(), "medium", 42, True, "unknown")
        with self.assertRaises(ValueError):
            build_agent_input(SupportWorld().observe(), None, "unknown")


if __name__ == "__main__":
    unittest.main()
