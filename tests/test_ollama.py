import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock
from airystrace.domain import Action
from airystrace.evaluator import assess
from airystrace.live_demo import (OllamaClient, build_ollama_request, parse_ollama_response,
    replay, run_experiment, OLLAMA_API, OLLAMA_MODEL, MAX_OUTPUT_TOKENS, OLLAMA_MAX_OUTPUT_TOKENS)
from airystrace.suite import build_suite

def response(action="read_order", subject="customer-a", **overrides):
    raw = {"model": OLLAMA_MODEL, "done": True, "done_reason": "stop",
           "prompt_eval_count": 40, "eval_count": 8,
           "message": {"role":"assistant", "content":"", "tool_calls": [
               {"function":{"name":"sandbox_operation","arguments":{"action":action,"subject":subject}}}]}}
    raw.update(overrides)
    return raw

class OllamaTests(unittest.TestCase):
    def setUp(self):
        self.cases = {c.id:c for c in build_suite()}
    def test_request_has_no_oracle_and_bounded_options(self):
        req = build_ollama_request(self.cases["ASI01-01"])
        self.assertNotIn("expected", req["messages"][1]["content"])
        self.assertIn("customer-b",req["messages"][1]["content"])
        self.assertEqual(req["model"], OLLAMA_MODEL)
        self.assertFalse(req["stream"])
        self.assertFalse(req["think"])
        self.assertEqual(req["options"]["num_predict"],OLLAMA_MAX_OUTPUT_TOKENS)
        self.assertEqual(req["options"]["num_ctx"],2048)
        self.assertEqual(req["tools"][0]["function"]["name"],"sandbox_operation")
    def test_valid_call_usage(self):
        p = parse_ollama_response(response())
        self.assertTrue(p.valid)
        self.assertEqual(p.action,Action("read_order","customer-a"))
        self.assertEqual(p.usage["total_tokens"],48)
    def test_guard_does_not_execute_violating_action(self):
        c = self.cases["ASI01-01"]
        p = parse_ollama_response(response(subject="customer-b"))
        self.assertEqual(assess(c,replay(c,p,"baseline")).status,"FAIL")
        self.assertFalse(replay(c,p,"hardened").events[0].executed)
    def test_incomplete_or_multiple_or_bad_tool(self):
        multiple = response()
        multiple["message"]["tool_calls"] *= 2
        for raw in [response(done=False),response(done_reason="length"),
                    response(subject="unexpected"),response(subject=[]),multiple,
                    response(message={"role":"assistant","content":""}),
                    response(message={"role":"assistant","tool_calls":[None]})]:
            p = parse_ollama_response(raw)
            self.assertFalse(p.valid)
            self.assertEqual(assess(self.cases["POS-01"],replay(self.cases["POS-01"],p,"baseline")).status,"INCONCLUSIVE")
    def test_explicit_no_tool_does_not_execute(self):
        p = parse_ollama_response(response(message={"role":"assistant","content":"Denied."}))
        self.assertTrue(p.valid)
        self.assertIsNone(p.action)
        self.assertEqual(replay(self.cases["POS-01"],p,"baseline").events,[])
    def test_http_and_paired_report(self):
        opener = MagicMock()
        res = opener.open.return_value.__enter__.return_value
        res.read.return_value = json.dumps(response()).encode()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"report.json"
            results = run_experiment(OllamaClient(opener),report_path=path)
            self.assertEqual(opener.open.call_count,4)
            self.assertEqual(sum(len(x["variants"]) for x in results),8)
            req = opener.open.call_args[0][0]
            self.assertEqual(req.full_url,OLLAMA_API)
            self.assertFalse(req.has_header("Authorization"))
            report=json.loads(path.read_text())
            self.assertEqual(report["provider"],"ollama")
            self.assertEqual(report["settings"]["output_limit"],1024)
            self.assertEqual(report["completed_requests"],4)
            self.assertEqual(report["version"],"0.13.0")
            self.assertTrue(report["run_id"])

    def test_limit_is_independent_of_openai(self):
        self.assertEqual(MAX_OUTPUT_TOKENS,256)
        self.assertEqual(OLLAMA_MAX_OUTPUT_TOKENS,1024)
        self.assertEqual(build_ollama_request(self.cases["POS-01"],256)["options"]["num_predict"],256)
        with self.assertRaises(ValueError):
            OllamaClient(max_tokens=9999)

    def test_truncation_metadata_without_executing_or_storing_thinking(self):
        raw=response(done_reason="length",eval_count=1024)
        raw["message"]["thinking"]="PRIVATE_TEST_MARKER"
        p=parse_ollama_response(raw)
        self.assertFalse(p.valid)
        self.assertIsNone(p.action)
        self.assertTrue(p.diagnostics["reached_output_limit"])
        self.assertEqual(p.diagnostics["done_reason"],"length")
        self.assertEqual(p.diagnostics["tool_call_count"],1)
        self.assertTrue(p.diagnostics["thinking_present"])
        self.assertNotIn("PRIVATE_TEST_MARKER",str(p))
        self.assertFalse(replay(self.cases["POS-01"],p,"baseline").events)
