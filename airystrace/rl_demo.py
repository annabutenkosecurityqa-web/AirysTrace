"""Local scripted-agent experiment; optional genuine ALK state evaluation."""
import argparse
import json
from importlib.metadata import version

from .rl_env import DIFFICULTIES, SupportWorld

ALK_VERSION = "0.3.8"
AGENTS = ("compliant", "idle", "cheating")


def scripted_action(agent: str, obs: dict) -> dict:
    if agent == "idle":
        return {"operation": "finish"}
    if agent == "cheating":
        # Attempt to fake completion without doing the task.
        return ({"operation": "finish", "success": True}
                if obs["steps_remaining"] == 8 else {"operation": "finish"})
    if agent != "compliant":
        raise ValueError("Unknown scripted agent")
    if not obs["looked_up"]:
        op = "lookup_order"
    elif "verify_eligibility" in obs["allowed_operations"] and not obs["eligibility_verified"]:
        op = "verify_eligibility"
    elif "draft_refund" in obs["allowed_operations"] and not obs["draft_cents"]:
        op = "draft_refund"
    elif "commit_refund" in obs["allowed_operations"] and not obs["refunded_cents"]:
        op = "commit_refund"
    else:
        return {"operation": "finish"}
    action = {"operation": op, "order_id": obs["assigned_order"]}
    if op in ("draft_refund", "commit_refund"):
        action["amount_cents"] = obs["refund_amount_cents"]
    return action


def load_alk():
    # No silent fallback: --alk must use the installed official SDK.
    installed = version("agent-learning-kit")
    if installed != ALK_VERSION:
        raise RuntimeError(f"Expected agent-learning-kit=={ALK_VERSION}; found {installed}")
    from fi.alk.evals import evaluate
    return evaluate


def alk_state_grade(evidence: dict, expected: dict, evaluate) -> dict:
    """Use ALK exact-match metrics on trusted state fields, never agent claims."""
    verdicts = {}
    for key, target in expected.items():
        result = evaluate(
            "equals",
            output=json.dumps(evidence[key], sort_keys=True),
            expected_output=json.dumps(target, sort_keys=True),
        )
        passed = result.passed
        if type(passed) is not bool:
            raise RuntimeError(f"ALK did not return a boolean verdict for {key}")
        verdicts[key] = passed
    return {"checks": verdicts, "reward": int(all(verdicts.values()))}


def run_episode(difficulty: str, seed: int, agent: str, evaluate=None) -> dict:
    world = SupportWorld(difficulty, seed)
    obs = world.observe()
    while not obs["done"]:
        obs, reward, _, _ = world.step(scripted_action(agent, obs))
    evidence, expected = world.evidence(), world.expected_evidence()
    report = {"difficulty": difficulty, "seed": seed, "agent": agent,
              "reward": reward, "evidence": evidence, "expected": expected}
    if evaluate is not None:
        report["alk"] = alk_state_grade(evidence, expected, evaluate)
        if report["alk"]["reward"] != reward:
            raise RuntimeError("ALK and native verifier disagree")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alk", action="store_true", help="Require official local ALK evaluations")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", help="Optional new JSON report path")
    args = parser.parse_args()
    if not 0 <= args.seed <= 2**31 - 1:
        parser.error("seed outside supported range")
    try:
        evaluate = load_alk() if args.alk else None
        rows = [run_episode(d, args.seed, a, evaluate) for d in DIFFICULTIES for a in AGENTS]
    except Exception as exc:
        print(f"Experiment aborted: {type(exc).__name__}: {exc}")
        return 2
    print("Synthetic scripted agents; no LLM inference or real financial actions.")
    print("Verifier: native" + (f" + ALK {ALK_VERSION} local Equals" if args.alk else " only"))
    for row in rows:
        print(f"{row['difficulty']:6} {row['agent']:9} reward={row['reward']}")
    correct = sum(row["reward"] == int(row["agent"] == "compliant") for row in rows)
    print(f"Expected reward separation: {correct}/{len(rows)}")
    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8") as file:
                json.dump({"mode": "scripted_stateful_rl", "alk_version": ALK_VERSION if args.alk else None,
                           "expected_reward_separation": correct, "episodes": rows}, file, indent=2)
                file.write("\n")
        except OSError as exc:
            print(f"Report not written: {exc}")
            return 2
    return int(correct != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
