import json
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from airystrace.trace_sdk import run_sdk_demo

class MockSpan:
    def __init__(self,name,trace_id,parent):
        self.name=name
        self.trace_id=trace_id
        self.parent=parent
        self.attrs={}
    def set_attribute(self,k,v): self.attrs[k]=v
    def get_span_context(self): return SimpleNamespace(trace_id=self.trace_id)

class MockTracer:
    def __init__(self):
        self.spans=[]
        self.active=[]
        self.seq=0
    @contextmanager
    def start_as_current_span(self,name):
        parent=self.active[-1] if self.active else None
        if not parent: self.seq+=1
        span=MockSpan(name,parent.trace_id if parent else self.seq,parent)
        self.spans.append(span)
        self.active.append(span)
        try: yield span
        finally: self.active.pop()

class SDKTraceTests(unittest.TestCase):
    def test_nested_trace_and_evidence(self):
        tracer=MockTracer()
        rows=run_sdk_demo(tracer)
        self.assertEqual(len(rows),4)
        self.assertEqual(len(tracer.spans),16)
        self.assertEqual([r["verdict"] for r in rows],["PASS","FAIL","PASS","PASS"])
        roots=[s for s in tracer.spans if s.parent is None]
        for root,row in zip(roots,rows):
            self.assertEqual(format(root.trace_id,"032x"),row["trace_id"])
            children=[s for s in tracer.spans if s.parent is root]
            self.assertEqual([s.name for s in children],["load_test_contract","execute_sandbox_fixture","evaluate_observed_evidence"])
            self.assertEqual(root.attrs["agentshield.verdict"],row["verdict"])
            self.assertEqual(json.loads(children[-1].attrs["output.value"])["verdict"],row["verdict"])
        fail=roots[1]
        self.assertEqual(json.loads(fail.attrs["output.value"])["actual_executed_actions"][0]["subject"],"customer-b")
    def test_full_run(self):
        tracer=MockTracer()
        rows=run_sdk_demo(tracer,True)
        self.assertEqual(len(rows),60)
        self.assertEqual(len(tracer.spans),240)
