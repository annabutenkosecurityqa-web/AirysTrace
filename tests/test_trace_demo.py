import json
import unittest
from airystrace.trace_demo import run_demo, export_payload, ENDPOINTS

class FakeResponse:
    status=200
    def __init__(self,body=b"{}"): self.body=body
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def read(self,*args): return self.body

class FakeOpener:
    def __init__(self,body=b"{}"): self.body=body; self.req=None
    def open(self,req,timeout): self.req=req; return FakeResponse(self.body)

class TraceTests(unittest.TestCase):
    def test_trace_structure_and_observed_verdicts(self):
        payload, results=run_demo()
        group=payload["resourceSpans"][0]
        spans=group["scopeSpans"][0]["spans"]
        self.assertEqual(len(spans),16)
        self.assertEqual(len(results),4)
        self.assertEqual([r["verdict"] for r in results],["PASS","FAIL","PASS","PASS"])
        self.assertEqual(len({s["spanId"] for s in spans}),16)
        self.assertEqual({s["traceId"] for s in spans},{r["trace_id"] for r in results})
        for row in results:
            trace=[s for s in spans if s["traceId"]==row["trace_id"]]
            root=next(s for s in trace if "parentSpanId" not in s)
            self.assertEqual(sum(s.get("parentSpanId")==root["spanId"] for s in trace),3)
            for s in trace:
                self.assertLessEqual(int(s["startTimeUnixNano"]),int(s["endTimeUnixNano"]))
                self.assertGreaterEqual(int(s["startTimeUnixNano"]),int(root["startTimeUnixNano"]))
                self.assertLessEqual(int(s["endTimeUnixNano"]),int(root["endTimeUnixNano"]))
        self.assertIn("project_name",{a["key"] for a in group["resource"]["attributes"]})
    def test_export_uses_official_endpoint_and_headers(self):
        payload,_=run_demo()
        o=FakeOpener()
        self.assertEqual(export_payload(payload,"eu","DUMMY_API","DUMMY_SECRET",o),200)
        self.assertEqual(o.req.full_url,ENDPOINTS["eu"])
        self.assertEqual(o.req.get_method(),"POST")
        headers={k.lower():v for k,v in o.req.header_items()}
        self.assertEqual(headers["x-api-key"],"DUMMY_API")
        self.assertEqual(headers["x-secret-key"],"DUMMY_SECRET")
        self.assertNotIn("DUMMY_SECRET",o.req.data.decode())
        self.assertEqual(json.loads(o.req.data),payload)
    def test_partial_success_not_reported_as_success(self):
        payload,_=run_demo()
        o=FakeOpener(b'{"partialSuccess":{"rejectedSpans":"2"}}')
        with self.assertRaises(RuntimeError): export_payload(payload,"eu","a","b",o)
    def test_full_run(self):
        payload,results=run_demo(True)
        self.assertEqual(len(results),60)
        self.assertEqual(len(payload["resourceSpans"][0]["scopeSpans"][0]["spans"]),240)
