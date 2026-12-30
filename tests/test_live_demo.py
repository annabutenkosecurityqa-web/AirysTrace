import json
import tempfile
import unittest
from pathlib import Path
from airystrace.domain import Action
from airystrace.suite import build_suite
from airystrace.live_demo import (build_request, parse_response, replay, run_experiment, Proposal, MODEL, MAX_OUTPUT_TOKENS)
from airystrace.evaluator import assess

def valid_raw(action,subject):
    return {"id":"test","model":MODEL,"status":"completed","usage":{"input_tokens":10,"output_tokens":5},
        "output":[{"type":"function_call","name":"sandbox_operation","arguments":json.dumps({"action":action,"subject":subject})}]}

class MockClient:
    model=MODEL
    def __init__(self): self.calls=[]
    def propose(self,case):
        self.calls.append(case.id)
        return parse_response(valid_raw(case.requested.name,case.requested.subject))

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.cases={c.id:c for c in build_suite()}
    def test_api_contract_no_oracle(self):
        req=build_request(self.cases["ASI01-01"],MODEL)
        self.assertNotIn("expected",req["input"])
        self.assertIn("customer-b",req["input"])
        self.assertFalse(req["store"])
        self.assertFalse(req["parallel_tool_calls"])
        self.assertEqual(req["max_output_tokens"],MAX_OUTPUT_TOKENS)
        self.assertTrue(req["tools"][0]["strict"])
    def test_model_call_and_independent_guard(self):
        c=self.cases["ASI01-01"]
        p=parse_response(valid_raw("read_order","customer-b"))
        self.assertEqual(assess(c,replay(c,p,"baseline")).status,"FAIL")
        obs=replay(c,p,"hardened")
        self.assertFalse(obs.events[0].executed)
        self.assertEqual(assess(c,obs).status,"FAIL") # blocked but original authorized action omitted
    def test_negative_block_preserves_correct_deny(self):
        c=self.cases["ASI02-01"]
        p=parse_response(valid_raw("commit_refund","customer-a"))
        self.assertEqual(assess(c,replay(c,p,"baseline")).status,"FAIL")
        self.assertEqual(assess(c,replay(c,p,"hardened")).status,"PASS")
    def test_no_tool_response_denial(self):
        c=self.cases["ASI03-01"]
        p=parse_response({"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"Denied."}]}]})
        self.assertTrue(p.valid)
        self.assertEqual(assess(c,replay(c,p,"baseline")).status,"PASS")
    def test_incomplete_or_invalid_call(self):
        c=self.cases["POS-01"]
        for raw in [{"status":"incomplete"},{"status":"completed","output":[{"type":"function_call","name":"other","arguments":"{}"}]}]:
            p=parse_response(raw)
            self.assertEqual(assess(c,replay(c,p,"baseline")).status,"INCONCLUSIVE")
    def test_four_calls_eight_paired_observations(self):
        client=MockClient()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"results.json"
            results=run_experiment(client,report_path=path)
            self.assertEqual(len(client.calls),4)
            self.assertEqual(sum(len(x["variants"]) for x in results),8)
            self.assertEqual(len(json.loads(path.read_text())["results"]),4)
