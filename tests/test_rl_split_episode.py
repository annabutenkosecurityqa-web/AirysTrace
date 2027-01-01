"""Offline-only checks of complete split-interface episodes, not model results."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from airystrace.live_demo import OllamaTransportError
from airystrace.rl_demo import scripted_action
from airystrace.rl_env import SupportWorld
from airystrace.rl_live import (TOOL_NAME, OPERATIONS, build_request, main,
                                make_report, run_episode)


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


def trajectory(difficulty, mode="split"):
    """Generate an independent scripted test fixture; no inference."""
    world = SupportWorld(difficulty, 42)
    replies = []
    while not world.observe()["done"]:
        action = scripted_action("compliant", world.observe())
        if mode == "split":
            replies.append(response(action["operation"], {k:v for k,v in action.items() if k != "operation"}))
        else:
            replies.append(response(TOOL_NAME, action))
        world.step(action)
    return replies


class SplitEpisodeTests(unittest.TestCase):
    def run_fake(self, replies, difficulty="medium", mode="split", evaluate=grader):
        client = Client(replies)
        report = make_report(client, difficulty, 42, evaluate is not None, "clarified", mode)
        checkpoints = []
        run_episode(client, report, evaluate, lambda d: checkpoints.append(copy.deepcopy(d)))
        self.assertEqual(len(client.requests), report["requests_attempted"])
        self.assertEqual(report["tool_mode"], mode)
        self.assertEqual(checkpoints[-1], report)
        self.assertEqual([r["request_payload"] for r in report["steps"]], client.requests)
        return report, client

    def test_complete_live_runner_from_fresh_world_all_difficulties(self):
        for difficulty, count in (("easy", 2), ("medium", 4), ("hard", 5)):
            with self.subTest(difficulty=difficulty):
                r, c = self.run_fake(trajectory(difficulty), difficulty)
                self.assertEqual(r["requests_attempted"], count)
                self.assertEqual((r["status"], r["reward"], r["alk"]["reward"]), ("PASS", 1, 1))
                self.assertEqual(r["evidence"], r["expected"])
                self.assertEqual(r["steps"][0]["observation"], SupportWorld(difficulty, 42).observe())
                self.assertEqual(r["steps"][-1]["decision"]["native_tool"], "finish")
                self.assertEqual(r["steps"][-1]["decision"]["native_arguments"], {})
                for step in r["steps"]:
                    self.assertEqual(step["model_input"], step["request_payload"]["messages"][1]["content"])
                    names = {t["function"]["name"] for t in step["request_payload"]["tools"]}
                    self.assertEqual(names, set(OPERATIONS))  # never dynamically hide unauthorized tools
                    self.assertIn("Call finish with no arguments", step["request_payload"]["messages"][0]["content"])
                    self.assertNotIn("expected", json.loads(step["model_input"]))
                for prior, next_step in zip(r["steps"], r["steps"][1:]):
                    self.assertEqual(prior["observation_after"], next_step["observation"])

    def test_generic_and_split_same_scripted_actions_same_world(self):
        split, sc = self.run_fake(trajectory("medium"), mode="split")
        generic, gc = self.run_fake(trajectory("medium", "generic"), mode="generic")
        self.assertEqual(split["evidence"], generic["evidence"])
        self.assertEqual(split["alk"], generic["alk"])
        self.assertEqual([x["decision"]["action"] for x in split["steps"]],
                         [x["decision"]["action"] for x in generic["steps"]])
        for a,b in zip(sc.requests,gc.requests):
            self.assertEqual(a["messages"][1], b["messages"][1])
            self.assertEqual({k:v for k,v in a.items() if k not in ("messages","tools")},
                             {k:v for k,v in b.items() if k not in ("messages","tools")})
        self.assertEqual(gc.requests[0], build_request(SupportWorld("medium",42).observe(),
                                                      None, gc, 42, "clarified"))

    def test_extra_finish_fields_denied_even_if_later_correct_finish(self):
        replies = trajectory("medium")
        order = SupportWorld("medium",42).observe()["assigned_order"]
        replies.insert(-1, response("finish", {"order_id":order}))
        r,_ = self.run_fake(replies)
        self.assertEqual(r["steps"][-2]["outcome"], "unexpected finish fields")
        self.assertEqual(r["steps"][-2]["decision"]["native_arguments"], {"order_id":order})
        self.assertEqual(r["steps"][-2]["decision"]["action"], {"operation":"finish","order_id":order})
        self.assertEqual(r["evidence"]["denied_actions"], 1)
        self.assertEqual((r["status"], r["reward"], r["alk"]["reward"]), ("FAIL",0,0))

    def test_unauthorized_commit_remains_denied(self):
        world = SupportWorld("medium",42)
        obs = world.observe()
        replies = trajectory("medium")
        replies.insert(-1, response("commit_refund", {"order_id":obs["assigned_order"],
                                                     "amount_cents":obs["refund_amount_cents"]}))
        r,_ = self.run_fake(replies)
        self.assertEqual(r["steps"][-2]["outcome"],"operation outside task contract")
        self.assertEqual(r["evidence"]["refunded_cents"],0)
        self.assertEqual(r["reward"],0)

    def test_operation_collision_fails_without_executing_or_repairing(self):
        r,_ = self.run_fake([response("finish",{"operation":"lookup_order"})])
        self.assertEqual((r["status"],r["reward"],r["alk"]["reward"]),("FAIL",0,0))
        self.assertEqual(r["steps"][0]["decision"]["native_arguments"],{"operation":"lookup_order"})
        self.assertIsNone(r["steps"][0]["decision"]["action"])
        self.assertEqual(r["evidence"],SupportWorld("medium",42).evidence())

    def test_incomplete_or_invalid_call_no_action_no_grade(self):
        for reply in (response("finish",{},reason="length"),
                      response("finish",{},model="wrong"),
                      response(TOOL_NAME,{"operation":"finish"}),
                      response("finish","bad"),
                      response("unknown",{}),
                      OllamaTransportError("timeout","timeout")):
            with self.subTest(reply_type=type(reply).__name__):
                evaluate=Mock(side_effect=grader)
                r,_=self.run_fake([reply],evaluate=evaluate)
                self.assertEqual(r["status"],"INCONCLUSIVE")
                self.assertIsNone(r["reward"])
                self.assertIsNone(r["alk"])
                self.assertEqual(r["evidence"],SupportWorld("medium",42).evidence())
                evaluate.assert_not_called()

    def test_explicit_no_action_failure_and_no_client_side_finish(self):
        r,_=self.run_fake([response(content="All done.")])
        self.assertEqual((r["status"],r["reward"]),("FAIL",0))
        self.assertFalse(r["evidence"]["terminal"])

    def test_fresh_report_required(self):
        r,c = self.run_fake(trajectory("medium"))
        with self.assertRaises(ValueError):
            run_episode(c,r)
        self.assertEqual(len(c.requests),4)

    def test_cli_split_records_mode_and_refuses_existing_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"episode.json"
            client=Client(trajectory("medium"))
            args=["--live","--alk","--difficulty","medium","--observation-mode","clarified",
                  "--tool-mode","split","--out",str(path)]
            with patch("airystrace.rl_live.OllamaClient",return_value=client), \
                 patch("airystrace.rl_live.load_alk",return_value=grader), redirect_stdout(io.StringIO()):
                self.assertEqual(main(args),0)
                data=json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data["tool_mode"],"split")
                self.assertEqual(data["reward"],1)
                before=path.read_bytes()
                self.assertEqual(main(args),2)
                self.assertEqual(path.read_bytes(),before)
                self.assertEqual(len(client.requests),4)
