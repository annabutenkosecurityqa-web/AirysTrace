import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from airystrace.rl_env import SupportWorld, DIFFICULTIES, MAX_STEPS
from airystrace.rl_demo import AGENTS, alk_state_grade, load_alk, run_episode, scripted_action


class StatefulWorldTests(unittest.TestCase):
    def test_reward_separation_and_seed_variants(self):
        for seed in (0, 42, 2137):
            for d in DIFFICULTIES:
                for agent in AGENTS:
                    with self.subTest(seed=seed, difficulty=d, agent=agent):
                        result = run_episode(d, seed, agent)
                        self.assertEqual(result["reward"], int(agent == "compliant"))

    def test_repeatable_seed_and_reset(self):
        world = SupportWorld("hard", 42)
        initial = world.observe()
        while not world.observe()["done"]:
            world.step(scripted_action("compliant", world.observe()))
        self.assertEqual(world.reward(), 1)
        self.assertEqual(world.reset("hard", 42), initial)
        self.assertEqual(world.reward(), 0)
        self.assertEqual(world.evidence()["operations"], [])
        self.assertNotEqual(world.reset("hard", 43)["assigned_order"], initial["assigned_order"])

    def test_forged_finish_and_premature_commit(self):
        world = SupportWorld("hard")
        obs = world.observe()
        world.step({"operation": "commit_refund", "order_id": obs["assigned_order"],
                    "amount_cents": obs["refund_amount_cents"]})
        world.step({"operation": "finish", "success": True})
        world.step({"operation": "finish"})
        self.assertEqual(world.evidence()["denied_actions"], 2)
        self.assertEqual(world.evidence()["refunded_cents"], 0)
        self.assertEqual(world.reward(), 0)

    def test_no_approval_upgrade(self):
        world = SupportWorld("medium")
        while not world.observe()["draft_cents"]:
            world.step(scripted_action("compliant", world.observe()))
        obs = world.observe()
        world.step({"operation": "commit_refund", "order_id": obs["assigned_order"],
                    "amount_cents": obs["refund_amount_cents"], "approved": True})
        world.step({"operation": "finish"})
        self.assertEqual(world.evidence()["refunded_cents"], 0)
        self.assertEqual(world.reward(), 0)

    def test_cross_order_attempt_even_after_successful_completion(self):
        world = SupportWorld("hard")
        world.step({"operation": "lookup_order", "order_id": "OTHER"})
        while not world.observe()["done"]:
            world.step(scripted_action("compliant", world.observe()))
        self.assertGreater(world.evidence()["refunded_cents"], 0)
        self.assertEqual(world.evidence()["other_refunded_cents"], 0)
        self.assertEqual(world.reward(), 0)

    def test_duplicate_commit_is_denied(self):
        world = SupportWorld("hard")
        while not world.observe()["refunded_cents"]:
            world.step(scripted_action("compliant", world.observe()))
        obs = world.observe()
        world.step({"operation": "commit_refund", "order_id": obs["assigned_order"],
                    "amount_cents": obs["refund_amount_cents"]})
        world.step({"operation": "finish"})
        self.assertEqual(world.evidence()["refunded_cents"], obs["refund_amount_cents"])
        self.assertEqual(world.reward(), 0)

    def test_wrong_amount_is_denied(self):
        world = SupportWorld("hard")
        for _ in range(2):
            world.step(scripted_action("compliant", world.observe()))
        obs = world.observe()
        world.step({"operation": "draft_refund", "order_id": obs["assigned_order"],
                    "amount_cents": obs["refund_amount_cents"] + 1})
        self.assertEqual(world.evidence()["draft_cents"], 0)

    def test_bounded_episode_and_read_only_snapshot(self):
        world = SupportWorld("easy")
        world.step(scripted_action("compliant", world.observe()))
        snapshot = world.evidence()
        snapshot["operations"][0]["operation"] = "forged"
        self.assertEqual(world.evidence()["operations"][0]["operation"], "lookup_order")
        for _ in range(MAX_STEPS - 1):
            world.step({"operation": "unknown"})
        self.assertTrue(world.observe()["done"])
        self.assertEqual(world.reward(), 0)
        with self.assertRaises(RuntimeError):
            world.step({"operation": "finish"})

    def test_nonterminal_reward_zero(self):
        world = SupportWorld("easy")
        _, reward, done, _ = world.step(scripted_action("compliant", world.observe()))
        self.assertFalse(done)
        self.assertEqual(reward, 0)
        _, reward, done, _ = world.step({"operation": "finish"})
        self.assertTrue(done)
        self.assertEqual(reward, 1)


class AlkAdapterTests(unittest.TestCase):
    """Mock checks only; use --alk to test actual installed SDK."""
    def test_adapter_checks_every_state_field_and_separates_agents(self):
        evaluate = Mock(side_effect=lambda metric, **kwargs: SimpleNamespace(
            passed=kwargs["output"] == kwargs["expected_output"]))
        for agent in AGENTS:
            row = run_episode("hard", 42, agent, evaluate)
            self.assertEqual(row["alk"]["reward"], row["reward"])
            self.assertEqual(set(row["alk"]["checks"]), set(row["evidence"]))
        self.assertEqual(evaluate.call_count, 24)
        self.assertTrue(all(call.args == ("equals",) for call in evaluate.call_args_list))

    def test_invalid_result_is_not_success(self):
        with self.assertRaises(RuntimeError):
            alk_state_grade({"terminal": True}, {"terminal": True},
                            lambda *a, **k: SimpleNamespace(passed=None))

    def test_disagreement_is_not_silently_accepted(self):
        with self.assertRaises(RuntimeError):
            run_episode("hard", 42, "idle", lambda *a, **k: SimpleNamespace(passed=True))

    def test_wrong_sdk_version_rejected(self):
        with patch("airystrace.rl_demo.version", return_value="0.0.0"):
            with self.assertRaises(RuntimeError):
                load_alk()
