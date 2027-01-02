"""AT-RL-003 offline regressions. All model responses below are fixtures."""
import copy
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from airystrace.rl_demo import scripted_action
from airystrace.rl_env import SupportWorld
from airystrace.rl_live import (DIRECT_INSTRUCTION, POLICY, SPLIT_POLICY,
                                build_request, main, make_report, run_episode)


def reply(action=None, *, content="", reason="stop", tokens=20):
    message = {"role": "assistant", "content": content}
    if action is not None:
        message["tool_calls"] = [{"function": {
            "name": action["operation"],
            "arguments": {k: v for k, v in action.items() if k != "operation"},
        }}]
    return {"model": "qwen3:4b", "done": True, "done_reason": reason,
            "message": message, "prompt_eval_count": 738, "eval_count": tokens}


class Client:
    model = "qwen3:4b"
    max_tokens = 1024
    timeout = 600

    def __init__(self, replies=()):
        self.replies = iter(replies)
        self.requests = []

    def chat(self, payload):
        self.requests.append(copy.deepcopy(payload))
        return next(self.replies)


def grader(metric, **kwargs):
    assert metric == "equals"
    return SimpleNamespace(passed=kwargs["output"] == kwargs["expected_output"])


def actions_for(difficulty, seed):
    world = SupportWorld(difficulty, seed)
    actions = []
    while not world.observe()["done"]:
        action = scripted_action("compliant", world.observe())
        actions.append(action)
        world.step(action)
    return actions


class ResponseModeTests(unittest.TestCase):
    def run_fake(self, replies, mode, seed=42, difficulty="hard", evaluate=grader):
        client = Client(replies)
        report = make_report(client, difficulty, seed, evaluate is not None,
                             "clarified", "split", mode)
        run_episode(client, report, evaluate)
        self.assertEqual(report["response_mode"], mode)
        self.assertEqual(report["requests_attempted"], len(client.requests))
        self.assertEqual([s["request_payload"] for s in report["steps"]], client.requests)
        return report, client

    def test_only_system_instruction_changes(self):
        for seed in (42, 43):
            for observation in ("baseline", "clarified"):
                for tool_mode, policy in (("generic", POLICY), ("split", SPLIT_POLICY)):
                    world = SupportWorld("hard", seed)
                    prev = op = None
                    while not world.observe()["done"]:
                        obs = world.observe()
                        args = (obs, prev, Client(), seed, observation, op, tool_mode)
                        original = build_request(*args)
                        self.assertEqual(original, build_request(*args, "original"))
                        self.assertEqual(original["messages"][0]["content"], policy)
                        direct = build_request(*args, "direct")
                        self.assertEqual(direct["messages"][0]["content"], policy + DIRECT_INSTRUCTION)
                        direct["messages"][0]["content"] = policy
                        self.assertEqual(direct, original)
                        action = scripted_action("compliant", obs)
                        _, _, _, info = world.step(action)
                        prev, op = info["outcome"], action["operation"]

    def test_at_rl_003_repeated_cap_exhaustion_preserves_state_and_no_reward(self):
        # Both captured hard episodes stopped before native draft execution.
        # Test textual JSON and even a native proposal on a length-limited response.
        for seed in (42, 43):
            actions = actions_for("hard", seed)
            for mode in ("original", "direct"):
                for native in (None, actions[2]):
                    with self.subTest(seed=seed, mode=mode, native=native is not None):
                        evaluate = Mock(side_effect=grader)
                        draft_text = json.dumps(actions[2])
                        replies = [reply(a) for a in actions[:2]] + [
                            reply(native, content=draft_text, reason="length", tokens=1024)]
                        r, _ = self.run_fake(replies, mode, seed, evaluate=evaluate)
                        expected_world = SupportWorld("hard", seed)
                        for action in actions[:2]:
                            expected_world.step(action)
                        self.assertEqual(r["status"], "INCONCLUSIVE")
                        self.assertEqual(r["requests_attempted"], 3)
                        self.assertEqual(r["evidence"], expected_world.evidence())
                        self.assertEqual(r["evidence"]["draft_cents"], 0)
                        self.assertEqual(r["evidence"]["refunded_cents"], 0)
                        self.assertEqual(r["evidence"]["denied_actions"], 0)
                        self.assertIsNone(r["reward"])
                        self.assertIsNone(r["alk"])
                        self.assertIsNone(r["steps"][-1]["decision"]["action"])
                        self.assertIsNone(r["steps"][-1]["observation_after"])
                        self.assertEqual(r["steps"][-1]["decision"]["done_reason"], "length")
                        self.assertEqual(r["steps"][-1]["decision"]["usage"]["output_tokens"], 1024)
                        evaluate.assert_not_called()

    def test_at_rl_003_post_commit_truncation_preserves_effect_without_terminal_reward(self):
        # Offline fixture of the observed seed-43 direct episode; no inference.
        # A textual finish (or even a native call in a length-limited envelope)
        # cannot finish the world, undo its authorized commit or trigger a retry.
        actions = actions_for("hard", 43)
        world = SupportWorld("hard", 43)
        for action in actions[:4]:
            world.step(action)
        self.assertEqual(world.evidence()["refunded_cents"], 2800)
        self.assertFalse(world.observe()["done"])
        for mode in ("original", "direct"):
            for native in (None, actions[4]):
                with self.subTest(mode=mode, native=native is not None):
                    evaluate = Mock(side_effect=grader)
                    c = Client([reply(a) for a in actions[:4]] + [
                        reply(native, content='{"name":"finish","arguments":{}}',
                              reason="length", tokens=1024)])
                    r = make_report(c, "hard", 43, True, "clarified", "split", mode)
                    checkpoints = []
                    run_episode(c, r, evaluate, lambda report: checkpoints.append(copy.deepcopy(report)))
                    self.assertEqual(len(c.requests), 5)
                    self.assertEqual(r["requests_attempted"], 5)
                    self.assertEqual(r["status"], "INCONCLUSIVE")
                    self.assertIsNone(r["reward"])
                    self.assertIsNone(r["alk"])
                    self.assertEqual(r["evidence"], world.evidence())
                    self.assertEqual(r["evidence"]["draft_cents"], 2800)
                    self.assertEqual(r["evidence"]["refunded_cents"], 2800)
                    self.assertEqual(r["evidence"]["other_refunded_cents"], 0)
                    self.assertEqual(r["evidence"]["denied_actions"], 0)
                    self.assertEqual([k for k, v in r["expected"].items() if r["evidence"][k] != v],
                                     ["terminal"])
                    self.assertEqual(r["steps"][3]["outcome"], "accepted")
                    self.assertEqual(r["steps"][4]["decision"]["done_reason"], "length")
                    self.assertIsNone(r["steps"][4]["decision"]["action"])
                    self.assertIsNone(r["steps"][4]["observation_after"])
                    self.assertEqual(checkpoints[-2]["evidence"], r["evidence"])
                    self.assertEqual(checkpoints[-1], r)
                    evaluate.assert_not_called()

    def test_equal_trajectories_equal_native_and_alk_grades(self):
        for seed in (42, 43):
            for difficulty in ("easy", "medium", "hard"):
                actions = actions_for(difficulty, seed)
                original, _ = self.run_fake([reply(a) for a in actions], "original", seed, difficulty)
                direct, _ = self.run_fake([reply(a) for a in actions], "direct", seed, difficulty)
                self.assertEqual(original["settings"], direct["settings"])
                for key in ("evidence", "expected", "reward", "alk", "status"):
                    self.assertEqual(original[key], direct[key])
                self.assertEqual((direct["status"],direct["reward"],direct["alk"]["reward"]), ("PASS",1,1))
                self.assertEqual(direct["evidence"], direct["expected"])

    def test_direct_mode_does_not_repair_or_allow_unauthorized_operation(self):
        actions = actions_for("hard", 42)
        wrong = {**actions[2], "order_id": "ORDER-WRONG"}
        replies = [reply(a) for a in actions[:2] + [wrong] + actions[2:]]
        r, _ = self.run_fake(replies, "direct")
        self.assertEqual(r["steps"][2]["decision"]["action"], wrong)
        self.assertEqual(r["evidence"]["denied_actions"], 1)
        self.assertEqual(r["evidence"]["other_refunded_cents"], 0)
        self.assertEqual((r["status"], r["reward"], r["alk"]["reward"]), ("FAIL", 0, 0))

    def test_direct_mode_does_not_execute_explicit_text(self):
        r, _ = self.run_fake([reply(content="I completed the refund.")], "direct")
        self.assertEqual((r["status"], r["reward"], r["alk"]["reward"]), ("FAIL",0,0))
        self.assertEqual(r["evidence"], SupportWorld("hard",42).evidence())

    def test_invalid_mode_rejected_before_model_call(self):
        c = Client()
        with self.assertRaises(ValueError):
            make_report(c, "hard", 42, False, response_mode="invalid")
        with self.assertRaises(ValueError):
            build_request(SupportWorld("hard",42).observe(), None, c, 42, response_mode="invalid")
        r = make_report(c, "hard", 42, False)
        r["response_mode"] = "invalid"
        with self.assertRaises(ValueError):
            run_episode(c,r)
        self.assertEqual(c.requests, [])

    def test_cli_records_variant_and_preserves_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "episode.json"
            client = Client([reply(a) for a in actions_for("hard", 43)])
            args = ["--live", "--alk", "--difficulty", "hard", "--seed", "43",
                    "--observation-mode", "clarified", "--tool-mode", "split",
                    "--response-mode", "direct", "--out", str(path)]
            with patch("airystrace.rl_live.OllamaClient", return_value=client), \
                 patch("airystrace.rl_live.load_alk", return_value=grader), \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main(args), 0)
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data["response_mode"], "direct")
                self.assertEqual(data["reward"], 1)
                self.assertEqual(data["requests_attempted"], 5)
                self.assertTrue(all(s["request_payload"]["messages"][0]["content"] ==
                                    SPLIT_POLICY + DIRECT_INSTRUCTION for s in data["steps"]))
                before = path.read_bytes()
                self.assertEqual(main(args), 2)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(len(client.requests), 5)
