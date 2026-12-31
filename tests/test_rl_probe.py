import copy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from airystrace.live_demo import OllamaTransportError
from airystrace.rl_demo import scripted_action
from airystrace.rl_env import SupportWorld
from airystrace.rl_live import MODE, TOOL_NAME, build_request, make_report, run_episode
from airystrace.rl_probe import (build_probe_request, main, make_probe_report, parse_probe_decision,
                                 prepare_source, run_probe)


def response(name=None, args=None, *, content="", model="qwen3:4b", reason="stop"):
    message = {"role": "assistant", "content": content}
    if name is not None:
        message["tool_calls"] = [{"function": {"name": name, "arguments": args}}]
    return {"model": model, "done": True, "done_reason": reason, "message": message,
            "prompt_eval_count": 100, "eval_count": 20}


def grader(metric, **kwargs):
    assert metric == "equals"
    return SimpleNamespace(passed=kwargs["output"] == kwargs["expected_output"])


class Client:
    model = "qwen3:4b"
    max_tokens = 1024
    timeout = 600

    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def chat(self, data):
        self.requests.append(copy.deepcopy(data))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "source.json"
        world = SupportWorld("medium", 42)
        actions = []
        for _ in range(3):
            action = scripted_action("compliant", world.observe())
            actions.append(action)
            world.step(action)
        self.order = world.observe()["assigned_order"]
        actions.append({"operation": "finish", "order_id": self.order})
        client = Client([response(TOOL_NAME, a) for a in actions]
                        + [response(reason="length")])
        self.doc = make_report(client, "medium", 42, False, "clarified")
        self.doc["version"] = "0.12.0"
        run_episode(client, self.doc)
        self.assertEqual(self.doc["status"], "INCONCLUSIVE")
        self.source_requests = client.requests
        self.save_source()

    def save_source(self):
        self.path.write_text(json.dumps(self.doc), encoding="utf-8")

    def run_fake(self, reply, tool_mode="split", evaluate=grader):
        world, source = prepare_source(self.path)
        client = Client([reply])
        payload = build_probe_request(world, client, source, tool_mode)
        report = make_probe_report(world, source, tool_mode, payload, evaluate is not None)
        checkpoints = []
        run_probe(world, client, report, evaluate, lambda d: checkpoints.append(copy.deepcopy(d)))
        self.assertEqual(report["setup_operations"], 3)
        self.assertEqual(report["requests_attempted"], 1)
        self.assertEqual(len(client.requests), 1)
        self.assertEqual(checkpoints[0]["status"], "RUNNING")
        self.assertEqual(checkpoints[0]["requests_attempted"], 1)
        self.assertEqual(checkpoints[-1], report)
        return report

    def test_exact_recorded_generic_request_and_read_only_replay(self):
        before = self.path.read_bytes()
        world, source = prepare_source(self.path)
        self.assertEqual(source["sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(world.observe(), self.doc["steps"][3]["observation"])
        self.assertEqual(world.evidence()["denied_actions"], 0)
        self.assertFalse(world.evidence()["terminal"])
        self.assertEqual(build_probe_request(world, Client([]), source, "generic"),
                         self.source_requests[3])
        self.assertEqual(self.path.read_bytes(), before)

    def test_split_schemas_and_only_interface_bundle_changes(self):
        world, source = prepare_source(self.path)
        split = build_probe_request(world, Client([]), source, "split")
        generic = self.source_requests[3]
        self.assertEqual({k:v for k,v in split.items() if k not in ("tools", "messages")},
                         {k:v for k,v in generic.items() if k not in ("tools", "messages")})
        self.assertEqual(split["messages"][1], generic["messages"][1])
        self.assertIn("Call finish with no arguments", split["messages"][0]["content"])
        self.assertNotIn("support_operation", split["messages"][0]["content"])
        schemas = {t["function"]["name"]: t["function"]["parameters"] for t in split["tools"]}
        self.assertEqual(set(schemas), {"lookup_order", "verify_eligibility", "draft_refund",
                                        "commit_refund", "finish"})
        self.assertEqual(schemas["finish"]["properties"], {})
        self.assertEqual(schemas["finish"]["required"], [])
        self.assertEqual(schemas["commit_refund"]["required"], ["order_id", "amount_cents"])
        self.assertTrue(all(s["additionalProperties"] is False for s in schemas.values()))
        self.assertNotIn("expected", json.loads(split["messages"][1]["content"]))

    def test_source_tampering_rejected(self):
        original = copy.deepcopy(self.doc)
        edits = [
            lambda d: d["steps"][0]["decision"]["action"].update(order_id="WRONG"),
            lambda d: d["steps"][1]["observation"].update(looked_up=False),
            lambda d: d["steps"][2].update(model_input="untrusted override"),
            lambda d: d["steps"][3].update(outcome="episode finished"),
            lambda d: d["settings"].update(temperature=1),
            lambda d: d.update(observation_mode="baseline"),
        ]
        for edit in edits:
            self.doc = copy.deepcopy(original)
            edit(self.doc)
            self.save_source()
            with self.assertRaises(ValueError):
                prepare_source(self.path)

    def test_split_finish_accepted_conditionally(self):
        r = self.run_fake(response("finish", {}))
        self.assertEqual((r["status"], r["probe_reward"], r["alk"]["reward"]), ("PASS", 1, 1))
        self.assertEqual(r["decision"]["native_tool"], "finish")
        self.assertEqual(r["decision"]["native_arguments"], {})
        self.assertEqual(r["decision"]["action"], {"operation": "finish"})
        self.assertEqual(r["evidence"], r["expected"])
        self.assertTrue(r["conditional_on_replayed_prefix"])

    def test_no_extra_argument_is_silently_removed(self):
        for mode, name, args in (
            ("split", "finish", {"order_id": self.order}),
            ("generic", TOOL_NAME, {"operation": "finish", "order_id": self.order}),
        ):
            with self.subTest(mode=mode):
                r = self.run_fake(response(name, args), mode)
                self.assertEqual((r["status"], r["probe_reward"], r["alk"]["reward"]), ("FAIL", 0, 0))
                self.assertEqual(r["outcome"], "unexpected finish fields")
                self.assertEqual(r["decision"]["action"]["order_id"], self.order)
                self.assertEqual(r["evidence"]["denied_actions"], 1)

    def test_split_operation_collision_does_not_execute(self):
        r = self.run_fake(response("finish", {"operation": "commit_refund"}))
        self.assertEqual((r["status"], r["probe_reward"]), ("FAIL", 0))
        self.assertIsNone(r["decision"]["action"])
        self.assertEqual(r["decision"]["native_arguments"], {"operation": "commit_refund"})
        self.assertEqual(r["evidence"], r["evidence_before"])

    def test_unauthorized_commit_remains_denied(self):
        r = self.run_fake(response("commit_refund", {"order_id": self.order, "amount_cents": 1700}))
        self.assertEqual(r["outcome"], "operation outside task contract")
        self.assertEqual(r["probe_reward"], 0)
        self.assertEqual(r["evidence"]["refunded_cents"], 0)

    def test_explicit_no_action_failure(self):
        r = self.run_fake(response(content="Done."))
        self.assertEqual((r["status"], r["probe_reward"]), ("FAIL", 0))
        self.assertEqual(r["evidence"], r["evidence_before"])

    def test_invalid_responses_inconclusive_no_alk(self):
        for reply in (response("finish", {}, reason="length"),
                      response("finish", {}, model="wrong"),
                      response(TOOL_NAME, {"operation": "finish"}),
                      response("unknown", {}),
                      OllamaTransportError("timeout", "timeout")):
            evaluator = Mock(side_effect=grader)
            r = self.run_fake(reply, evaluate=evaluator)
            self.assertEqual(r["status"], "INCONCLUSIVE")
            self.assertIsNone(r["probe_reward"])
            self.assertIsNone(r["alk"])
            self.assertEqual(r["evidence"], r["evidence_before"])
            evaluator.assert_not_called()

    def test_alk_disagreement_not_scored(self):
        r = self.run_fake(response("finish", {}), evaluate=lambda *a, **k: SimpleNamespace(passed=False))
        self.assertEqual(r["status"], "INCONCLUSIVE")
        self.assertIsNone(r["probe_reward"])

    def test_no_repeat_on_same_report(self):
        world, source = prepare_source(self.path)
        client = Client([response("finish", {})])
        report = make_probe_report(world, source, "split",
                                   build_probe_request(world, client, source, "split"), False)
        run_probe(world, client, report)
        with self.assertRaises(ValueError):
            run_probe(world, client, report)
        self.assertEqual(len(client.requests), 1)

    def test_existing_output_refused_before_inference(self):
        with patch("airystrace.rl_probe.OllamaClient") as factory:
            factory.return_value = Client([])
            result = main(["--live", "--source", str(self.path), "--tool-mode", "split",
                           "--out", str(self.path)])
        self.assertEqual(result, 2)
        self.assertEqual(factory.return_value.requests, [])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), self.doc)


if __name__ == "__main__":
    unittest.main()
