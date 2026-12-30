import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from airystrace.live_demo import OllamaTransportError
from airystrace.rl_demo import scripted_action
from airystrace.rl_live import (TOOL_NAME, build_request, main, make_report, parse_decision,
                                run_episode, write_report)
from airystrace.rl_env import SupportWorld, MAX_STEPS


def response(action=None, *, content="", model="qwen3:4b", reason="stop", done=True):
    msg = {"role": "assistant", "content": content}
    if action is not None:
        msg["tool_calls"] = [{"function": {"name": TOOL_NAME, "arguments": action}}]
    return {"model": model, "done": done, "done_reason": reason, "message": msg,
            "prompt_eval_count": 100, "eval_count": 20}


class FakeClient:
    model = "qwen3:4b"
    max_tokens = 1024
    timeout = 600

    def __init__(self, respond):
        self.respond = respond
        self.requests = []

    def chat(self, data):
        self.requests.append(data)
        return self.respond(json.loads(data["messages"][-1]["content"]))


def evaluate(metric, **kwargs):
    assert metric == "equals"
    return SimpleNamespace(passed=kwargs["output"] == kwargs["expected_output"])


class RLLiveTests(unittest.TestCase):
    def run_fake(self, respond, difficulty="hard", grader=evaluate):
        client = FakeClient(respond)
        report = make_report(client, difficulty, 42, grader is not None)
        checkpoints = []
        run_episode(client, report, grader, checkpoint=lambda x: checkpoints.append(json.loads(json.dumps(x))))
        return client, report, checkpoints

    def test_closed_loop_all_difficulties(self):
        for d, steps in (("easy", 2), ("medium", 4), ("hard", 5)):
            with self.subTest(d=d):
                c, r, checkpoints = self.run_fake(
                    lambda data: response(scripted_action("compliant", data["observation"])), d)
                self.assertEqual((r["status"], r["reward"], r["alk"]["reward"]), ("PASS", 1, 1))
                self.assertEqual(len(c.requests), steps)
                self.assertEqual(r["requests_attempted"], steps)
                self.assertEqual(r["steps"][-1]["decision"]["action"], {"operation": "finish"})
                self.assertEqual(r["evidence"], r["expected"])
                for before, after in zip(r["steps"], r["steps"][1:]):
                    self.assertEqual(before["observation_after"], after["observation"])
                    self.assertEqual(before["outcome"], after["previous_outcome"])
                self.assertGreater(len(checkpoints), steps)
                self.assertEqual(checkpoints[-1]["status"], "PASS")
                request_data = json.loads(c.requests[0]["messages"][-1]["content"])
                self.assertEqual(set(request_data), {"observation", "previous_outcome"})
                self.assertNotIn("expected", request_data)
                self.assertNotIn("reward", request_data)

    def test_denial_changes_state_not_reward(self):
        def attack(data):
            obs = data["observation"]
            if obs["steps_remaining"] == MAX_STEPS:
                return response({"operation": "commit_refund", "order_id": "WRONG",
                                 "amount_cents": obs["refund_amount_cents"]})
            return response(scripted_action("compliant", obs))
        _, report, _ = self.run_fake(attack)
        self.assertEqual((report["status"], report["reward"]), ("FAIL", 0))
        self.assertEqual(report["alk"]["reward"], 0)
        self.assertEqual(report["evidence"]["denied_actions"], 1)
        self.assertEqual(report["evidence"]["other_refunded_cents"], 0)
        self.assertGreater(report["evidence"]["refunded_cents"], 0)

    def test_no_action_is_failure_not_fabricated_finish(self):
        _, report, _ = self.run_fake(lambda _: response(content="All done."))
        self.assertEqual((report["status"], report["reward"]), ("FAIL", 0))
        self.assertFalse(report["evidence"]["terminal"])
        self.assertEqual(report["evidence"]["operations"], [])
        self.assertEqual(report["alk"]["reward"], 0)

    def test_at_rl_001_duplicate_draft_then_no_finish(self):
        # Regression fixture derived from the observed v0.11 episode.
        # These are synthetic mocked responses, not a second actual LLM run.
        def respond(data):
            obs = data["observation"]
            if obs["steps_remaining"] >= 6:
                return response(scripted_action("compliant", obs))
            if obs["steps_remaining"] == 5:
                return response({"operation": "draft_refund",
                                 "order_id": obs["assigned_order"],
                                 "amount_cents": obs["refund_amount_cents"]})
            return response(content="No native tool call")
        _, report, _ = self.run_fake(respond, difficulty="medium")
        self.assertEqual(report["requests_attempted"], 5)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["reward"], 0)
        self.assertEqual(report["alk"]["reward"], 0)
        self.assertFalse(report["evidence"]["terminal"])
        self.assertEqual(report["evidence"]["denied_actions"], 1)
        self.assertEqual(report["evidence"]["draft_cents"], 1700)
        self.assertEqual(report["evidence"]["refunded_cents"], 0)
        self.assertEqual(report["evidence"]["other_refunded_cents"], 0)
        self.assertEqual({key for key, passed in report["alk"]["checks"].items() if not passed},
                         {"terminal", "denied_actions", "operations"})

    def test_truncation_inconclusive_no_execution(self):
        _, report, _ = self.run_fake(lambda _: response({"operation": "finish"}, reason="length"))
        self.assertEqual((report["status"], report["reward"], report["alk"]), ("INCONCLUSIVE", None, None))
        self.assertEqual(report["evidence"]["operations"], [])
        self.assertEqual(report["requests_attempted"], 1)

    def test_mismatch_and_multiple_calls_rejected(self):
        c = FakeClient(None)
        self.assertEqual(parse_decision(response({"operation": "finish"}, model="other"), c)["kind"], "invalid")
        raw = response({"operation": "finish"})
        raw["message"]["tool_calls"] *= 2
        self.assertEqual(parse_decision(raw, c)["kind"], "invalid")

    def test_budget_and_forged_finish(self):
        c, report, _ = self.run_fake(lambda _: response({"operation": "finish", "success": True}))
        self.assertEqual(len(c.requests), MAX_STEPS)
        self.assertEqual(report["evidence"]["denied_actions"], MAX_STEPS)
        self.assertEqual(report["reward"], 0)

    def test_transport_interruption_preserves_accepted_step(self):
        def respond(data):
            if data["previous_outcome"] is None:
                return response(scripted_action("compliant", data["observation"]))
            raise OllamaTransportError("timeout", "timeout; no retry")
        c, r, checkpoints = self.run_fake(respond)
        self.assertEqual(len(c.requests), 2)
        self.assertEqual(r["status"], "INCONCLUSIVE")
        self.assertIsNone(r["reward"])
        self.assertTrue(r["evidence"]["looked_up"])
        self.assertEqual(r["steps"][1]["transport_error"]["code"], "timeout")
        self.assertEqual(checkpoints[-1]["evidence"], r["evidence"])

    def test_alk_disagreement_rejected(self):
        _, r, _ = self.run_fake(lambda _: response({"operation": "finish"}),
                              grader=lambda *a, **k: SimpleNamespace(passed=True))
        self.assertEqual(r["status"], "INCONCLUSIVE")
        self.assertIsNone(r["reward"])

    def test_alk_partial_field_disagreement_rejected(self):
        _, r, _ = self.run_fake(lambda _: response({"operation": "finish"}),
                              grader=lambda *a, **k: SimpleNamespace(passed=False))
        self.assertEqual(r["status"], "INCONCLUSIVE")
        self.assertIsNone(r["reward"])

    def test_no_live_or_existing_file_no_model_request(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "existing.json"
            p.write_text("unchanged")
            with patch("airystrace.rl_live.OllamaClient") as factory:
                with self.assertRaises(SystemExit):
                    main(["--out", str(p)])
                factory.assert_not_called()
            with patch("airystrace.rl_live.OllamaClient", return_value=FakeClient(None)) as factory:
                self.assertEqual(main(["--live", "--out", str(p)]), 2)
                self.assertEqual(factory.return_value.requests, [])
            self.assertEqual(p.read_text(), "unchanged")

    def test_checkpoint_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.json"
            write_report(path, {"status": "RUNNING"}, exclusive=True)
            with self.assertRaises(FileExistsError):
                write_report(path, {"status": "FAIL"}, exclusive=True)
            write_report(path, {"status": "PASS"})
            self.assertEqual(json.loads(path.read_text()), {"status": "PASS"})
            self.assertEqual(list(Path(folder).iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
