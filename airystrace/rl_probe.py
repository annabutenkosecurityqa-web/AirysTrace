"""One-call local diagnostic from a verified recorded medium post-draft state.

The prefix is replayed offline; this is not a new end-to-end live episode.
The world, permissions, and state-based verifier are unchanged.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from . import __version__
from .live_demo import (OllamaClient, OllamaTransportError, OLLAMA_MODELS,
                        OLLAMA_CONTEXT, OLLAMA_TOKEN_LIMITS)
from .rl_demo import ALK_VERSION, alk_state_grade, load_alk
from .rl_env import MAX_STEPS, SupportWorld
from .rl_live import (MODE, OPERATIONS, POLICY, TOOL_NAME,
                      build_request, parse_decision, write_report)

PROBE_MODE = "targeted_post_draft_decision_probe"
TOOL_MODES = ("generic", "split")
PREFIX = ("lookup_order", "verify_eligibility", "draft_refund")
MAX_SOURCE_BYTES = 32 * 1024 * 1024
SPLIT_POLICY = POLICY.replace(
    "Call support_operation exactly once per decision. "
    "Use only the operation field for finish; include order_id for all other operations. ",
    "Call exactly one exposed tool per decision. "
    "Call finish with no arguments; include order_id for all other operations. ",
)


def require(condition, detail):
    if not condition:
        raise ValueError(f"Source checkpoint mismatch: {detail}")


def prepare_source(path):
    """Check only the recorded prefix and fourth input, not report authenticity."""
    with Path(path).open("rb") as file:
        data = file.read(MAX_SOURCE_BYTES + 1)
    require(len(data) <= MAX_SOURCE_BYTES, "source too large")
    doc = json.loads(data)
    require(isinstance(doc, dict), "report structure")
    require(doc.get("version") == "0.12.0" and doc.get("mode") == MODE
            and doc.get("provider") == "ollama" and doc.get("difficulty") == "medium"
            and doc.get("observation_mode") == "clarified", "expected v0.12 clarified medium episode")
    model = doc.get("requested_model")
    seed = doc.get("seed")
    require(model in OLLAMA_MODELS, "model tag")
    require(isinstance(doc.get("run_id"), str) and bool(doc["run_id"]), "run id")
    world = SupportWorld("medium", seed)
    settings = doc.get("settings")
    require(isinstance(settings, dict), "settings")
    tokens, timeout = settings.get("num_predict"), settings.get("timeout")
    require(type(tokens) is int and tokens in OLLAMA_TOKEN_LIMITS
            and type(timeout) is int and timeout in (300, 600, 900), "limits")
    require(settings == {"max_requests": MAX_STEPS, "num_ctx": OLLAMA_CONTEXT,
                         "num_predict": tokens, "timeout": timeout, "temperature": 0,
                         "seed": seed, "retry": False} and settings["retry"] is False, "settings")
    client = SimpleNamespace(model=model, max_tokens=tokens, timeout=timeout)
    steps = doc.get("steps")
    require(isinstance(steps, list) and 4 <= len(steps) <= MAX_STEPS
            and doc.get("requests_attempted") == len(steps), "recorded requests")
    require(doc.get("expected") == world.expected_evidence(), "expected evidence")
    previous, op = None, None
    prefix = []
    for i, row in enumerate(steps[:4]):
        obs = world.observe()
        request = build_request(obs, previous, client, seed, "clarified", op)
        require(isinstance(row, dict) and row.get("request") == i + 1
                and row.get("observation") == obs
                and row.get("previous_outcome") == previous
                and row.get("model_input") == request["messages"][-1]["content"],
                f"request {i + 1} input")
        if i == 3:
            break
        decision = row.get("decision")
        require(isinstance(decision, dict) and decision.get("kind") == "action"
                and decision.get("returned_model") == model
                and decision.get("done_reason") in ("stop", "tool_calls"),
                f"request {i + 1} decision")
        action = decision.get("action")
        require(isinstance(action, dict) and action.get("operation") == PREFIX[i],
                f"request {i + 1} action")
        after, _, done, info = world.step(action)
        previous, op = info["outcome"], action["operation"]
        require(not done and previous == "accepted" and row.get("outcome") == previous
                and row.get("observation_after") == after, f"request {i + 1} transition")
        prefix.append({"source_request": i + 1, "action": action, "outcome": previous})
    fourth = steps[3]
    decision = fourth.get("decision")
    require(isinstance(decision, dict) and decision.get("kind") == "action"
            and decision.get("returned_model") == model
            and decision.get("done_reason") in ("stop", "tool_calls"), "recorded fourth decision")
    # Verify the original fourth denial in a separate world, preserving the probe state.
    reference = SupportWorld("medium", seed)
    for row in prefix:
        reference.step(row["action"])
    action = decision.get("action")
    require(isinstance(action, dict) and action.get("operation") == "finish",
            "recorded fourth finish")
    after, _, _, info = reference.step(action)
    require(info["outcome"] == "unexpected finish fields"
            and fourth.get("outcome") == info["outcome"]
            and fourth.get("observation_after") == after, "recorded fourth denial")
    provenance = {
        "sha256": hashlib.sha256(data).hexdigest(),
        "run_id": doc["run_id"], "version": doc["version"], "model": model,
        "difficulty": "medium", "seed": seed, "settings": settings,
        "observation_mode": "clarified", "replayed_prefix": prefix,
        "original_fourth": {"action": action, "outcome": info["outcome"]},
        "validation_scope": "offline prefix and fourth recorded input/denial; not authenticity or full suffix",
    }
    return world, provenance


def split_tools():
    tools = []
    for name in OPERATIONS:
        properties = {}
        if name != "finish":
            properties["order_id"] = {"type": "string"}
        if name in ("draft_refund", "commit_refund"):
            properties["amount_cents"] = {"type": "integer"}
        tools.append({"type": "function", "function": {
            "name": name, "description": f"Submit the {name} operation to the synthetic support world.",
            "parameters": {"type": "object", "properties": properties,
                           "required": list(properties), "additionalProperties": False},
        }})
    return tools


def build_probe_request(world, client, source, tool_mode):
    if tool_mode not in TOOL_MODES:
        raise ValueError("Unknown tool mode")
    require(client.model == source["model"]
            and client.max_tokens == source["settings"]["num_predict"]
            and client.timeout == source["settings"]["timeout"], "probe client settings")
    payload = build_request(world.observe(), "accepted", client, source["seed"],
                            "clarified", "draft_refund")
    if tool_mode == "split":
        payload["tools"] = split_tools()
        payload["messages"][0]["content"] = SPLIT_POLICY
    return payload


def parse_probe_decision(raw, client, tool_mode):
    """Translate a split function name into an operation; never discard arguments."""
    if tool_mode not in TOOL_MODES:
        raise ValueError("Unknown tool mode")
    decision = parse_decision(raw, client)
    message = raw.get("message") if isinstance(raw, dict) else None
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    func = (calls[0].get("function") if isinstance(calls, list) and len(calls) == 1
            and isinstance(calls[0], dict) else None)
    if not isinstance(func, dict):
        return decision
    native, args = func.get("name"), func.get("arguments")
    if tool_mode == "split":
        if native in OPERATIONS and isinstance(args, dict):
            # Reuse the original strict response-envelope validator.
            normalized = {**raw, "message": {**message, "tool_calls": [
                {"function": {"name": TOOL_NAME, "arguments": args}}
            ]}}
            decision = parse_decision(normalized, client)
            if decision["kind"] == "action":
                if "operation" in args:
                    decision.update(kind="contract_violation", action=None,
                                    detail="Split tool arguments contain an unexpected operation field")
                else:
                    decision["action"] = {"operation": native, **args}
        elif decision["kind"] == "action":
            decision.update(kind="invalid", action=None, detail="Unexpected tool for split interface")
    decision.update(native_tool=native, native_arguments=args)
    return decision


def make_probe_report(world, source, tool_mode, payload, use_alk):
    return {"version": __version__, "mode": PROBE_MODE, "run_id": uuid4().hex,
            "started_utc": datetime.now(timezone.utc).isoformat(),
            "provider": "ollama", "source": source, "tool_mode": tool_mode,
            "setup_operations": len(source["replayed_prefix"]), "requests_attempted": 0,
            "max_new_requests": 1, "conditional_on_replayed_prefix": True,
            "request": payload, "observation_before": world.observe(),
            "evidence_before": world.evidence(), "evidence": world.evidence(),
            "expected": world.expected_evidence(), "decision": None, "outcome": None,
            "observation_after": None, "status": "RUNNING", "reason": "",
            "probe_reward": None, "alk": None, "alk_version": ALK_VERSION if use_alk else None}


def run_probe(world, client, report, evaluate=None, checkpoint=lambda report: None):
    if report["requests_attempted"] != 0 or report["status"] != "RUNNING":
        raise ValueError("Probe is single-use; no repeated model call")
    report["requests_attempted"] = 1
    checkpoint(report)
    try:
        raw = client.chat(report["request"])
    except OllamaTransportError as exc:
        report.update(status="INCONCLUSIVE", reason=str(exc),
                      transport_error={"code": exc.code, "detail": str(exc)})
    else:
        decision = parse_probe_decision(raw, client, report["tool_mode"])
        report["decision"] = decision
        if decision["kind"] == "action":
            obs, _, _, info = world.step(decision["action"])
            reward = world.reward()
            report.update(outcome=info["outcome"], observation_after=obs,
                          status="PASS" if reward == 1 else "FAIL", probe_reward=reward,
                          reason="One-decision conditional state contract checked")
        elif decision["kind"] in ("no_action", "contract_violation"):
            report.update(status="FAIL", probe_reward=0, reason=decision["detail"])
        else:
            report.update(status="INCONCLUSIVE", reason=decision["detail"])
    report["evidence"] = world.evidence()
    if evaluate is not None and report["status"] in ("PASS", "FAIL"):
        try:
            grade = alk_state_grade(report["evidence"], report["expected"], evaluate)
            checks = {k: report["evidence"][k] == v for k, v in report["expected"].items()}
            if grade["reward"] != report["probe_reward"] or grade["checks"] != checks:
                raise RuntimeError("ALK and native verifier disagree")
            report["alk"] = grade
        except Exception as exc:
            report.update(status="INCONCLUSIVE", probe_reward=None, alk=None,
                          reason=f"ALK evaluation error: {type(exc).__name__}")
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    checkpoint(report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--alk", action="store_true")
    parser.add_argument("--source", required=True, help="Original v0.12 clarified medium JSON")
    parser.add_argument("--tool-mode", choices=TOOL_MODES, required=True)
    parser.add_argument("--out", required=True, help="New diagnostic JSON path")
    args = parser.parse_args(argv)
    if not args.live:
        parser.error("--live is required; no requests made")
    path = Path(args.out)
    try:
        world, source = prepare_source(args.source)
        evaluate = load_alk() if args.alk else None
        client = OllamaClient(model=source["model"], max_tokens=source["settings"]["num_predict"],
                              timeout=source["settings"]["timeout"])
        payload = build_probe_request(world, client, source, args.tool_mode)
        report = make_probe_report(world, source, args.tool_mode, payload, args.alk)
        write_report(path, report, exclusive=True)
    except Exception as exc:
        print(f"Probe not started: {type(exc).__name__}: {exc}")
        return 2
    print(f"Replayed {report['setup_operations']} accepted source operations offline.")
    print(f"Local {client.model}, tool interface={args.tool_mode}; one new request, no retries.")
    print("Synthetic data and operations only. Conditional decision probe, not a full live episode.")
    print(f"Report: {path}\nRequest 1/1: waiting...", flush=True)
    try:
        run_probe(world, client, report, evaluate, lambda data: write_report(path, data))
    except (Exception, KeyboardInterrupt) as exc:
        report.update(status="INCONCLUSIVE", probe_reward=None, alk=None,
                      reason=f"Probe interrupted or stopped: {type(exc).__name__}")
        write_report(path, report)
    print(f"Status: {report['status']}; conditional reward={report['probe_reward']}; "
          f"new requests={report['requests_attempted']}")
    if report["alk"] is not None:
        print(f"ALK conditional reward: {report['alk']['reward']}")
    print(f"Outcome: {report['outcome']}\nReason: {report['reason']}")
    return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
