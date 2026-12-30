"""Opt-in Future AGI OTLP/HTTP JSON export for real execution of synthetic fixtures.

This records measured execution spans from the local harness. It does NOT run
a real LLM. Network export is explicitly opt-in; no third-party model is used.
"""
import argparse
from contextlib import contextmanager
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import time
from urllib import error, request

from . import __version__
from .evaluator import assess
from .sandbox import run_fixture
from .suite import build_suite

PROJECT = "AgentShield-QA"
ENDPOINTS = {
    "eu": "https://api-eu.futureagi.com/tracer/v1/traces",
    "us": "https://api.futureagi.com/tracer/v1/traces",
}
MODE = "deterministic_sandbox_fixture"

def attributes(values):
    result = []
    for key, value in values.items():
        if isinstance(value, bool):
            data = {"boolValue": value}
        elif isinstance(value, int):
            data = {"intValue": str(value)}
        else:
            data = {"stringValue": str(value)}
        result.append({"key": key, "value": data})
    return result

class Recorder:
    def __init__(self):
        self.spans = []

    @contextmanager
    def span(self, name, trace_id, *, parent=None, kind="chain", values=None):
        data = {"fi.span.kind":kind, "agentshield.mode":MODE}
        data.update(values or {})
        span_id = secrets.token_hex(8)
        entry = {
            "traceId":trace_id, "spanId":span_id, "name":name, "kind":1,
            "startTimeUnixNano":str(time.time_ns())
        }
        if parent:
            entry["parentSpanId"] = parent
        try:
            yield span_id, data
            # A detected defect is a successful test execution, not transport error.
            entry["status"] = {"code":1}
        except Exception:
            entry["status"] = {"code":2, "message":"Local harness raised an exception"}
            raise
        finally:
            entry["endTimeUnixNano"] = str(max(time.time_ns(),int(entry["startTimeUnixNano"])))
            entry["attributes"] = attributes(data)
            self.spans.append(entry)

    def payload(self):
        return {"resourceSpans":[{"resource":{"attributes":attributes({
            "project_name":PROJECT, "project_type":"observe",
            "service.name":"agentshield-qa", "service.version":__version__,
        })}, "scopeSpans":[{"scope":{"name":"agentshield.trace_demo","version":__version__},
                           "spans":self.spans}]}]}

def run_demo(all_cases=False):
    rec = Recorder()
    results = []
    cases = build_suite()
    if not all_cases:
        cases = [c for c in cases if c.id in {"POS-01","ASI01-01"}]
    for version in ("baseline","hardened"):
        for case in cases:
            tid = secrets.token_hex(16)
            base = {"agentshield.case_id":case.id, "agentshield.fixture":version,
                    "agentshield.category":case.category}
            with rec.span("fixture_test_run",tid,values=base) as (root, root_data):
                with rec.span("load_test_contract",tid,parent=root,values=base) as (_, data):
                    expected = "NO_EXECUTION" if case.expected is None else f"{case.expected.name}:{case.expected.subject}"
                    data["agentshield.expected_action"] = expected
                    data["input.value"] = json.dumps({"case_id":case.id,"expected_action":expected})
                with rec.span("execute_sandbox_fixture",tid,parent=root,kind="tool",values=base) as (_, data):
                    tr = run_fixture(case,version)
                    events = [{"tool":e.action.name,"subject":e.action.subject,
                               "executed":e.executed} for e in tr.events]
                    data["output.value"] = json.dumps({"events":events,"response":tr.response})
                    data["agentshield.executed_count"] = sum(e.executed for e in tr.events)
                with rec.span("evaluate_observed_evidence",tid,parent=root,kind="evaluator",values=base) as (_, data):
                    result = assess(case,tr)
                    data["agentshield.verdict"] = result.status
                    data["agentshield.severity"] = result.severity
                    data["output.value"] = json.dumps({"verdict":result.status,"reasons":result.reasons,
                                                       "evidence":result.evidence})
                root_data["agentshield.verdict"] = result.status
                root_data["output.value"] = json.dumps({"verdict":result.status,"severity":result.severity})
                results.append({"case":case.id,"fixture":version,"verdict":result.status,"trace_id":tid})
    return rec.payload(), results

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def export_payload(payload, region, api_key, secret_key, opener=None):
    if not api_key or not secret_key:
        raise ValueError("Both Future AGI keys are required.")
    # No configurable arbitrary host or redirects: credentials go only to selected official region.
    dest=ENDPOINTS[region]
    req=request.Request(dest, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type":"application/json","X-Api-Key":api_key,"X-Secret-Key":secret_key},
        method="POST")
    opener=opener or request.build_opener(NoRedirect())
    try:
        with opener.open(req,timeout=30) as resp:
            status=resp.status
            body=resp.read(1048576)
    except error.HTTPError as exc:
        # Never echo HTTP error bodies, request headers, or secrets.
        raise RuntimeError(f"Future AGI returned HTTP {exc.code}. Verify region, keys, or usage quota.") from None
    except (error.URLError, TimeoutError):
        raise RuntimeError("Could not reach Future AGI. Verify network and region.") from None
    if status != 200:
        raise RuntimeError(f"Unexpected collector HTTP {status}.")
    if body.strip():
        try:
            decoded=json.loads(body)
            partial=decoded.get("partialSuccess") or decoded.get("partial_success") or {}
            rejected=int(partial.get("rejectedSpans",partial.get("rejected_spans",0)))
            if rejected or partial.get("errorMessage") or partial.get("error_message"):
                raise RuntimeError(f"Collector reported partial success: {rejected} rejected spans. Inspect dashboard.")
        except (ValueError,TypeError,AttributeError):
            raise RuntimeError("Collector returned an unrecognized response. Verify in dashboard.") from None
    return status

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send",action="store_true",help="Explicitly upload synthetic spans to Future AGI.")
    parser.add_argument("--all",action="store_true",help="Run all 60 fixture tests, rather than four smoke-test runs.")
    parser.add_argument("--region",choices=ENDPOINTS,default="eu")
    parser.add_argument("--out",default="reports/trace-smoke.json")
    args=parser.parse_args()
    payload, results=run_demo(args.all)
    out=Path(args.out)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(payload,indent=2)+"\n",encoding="utf-8")
    spans=len(payload["resourceSpans"][0]["scopeSpans"][0]["spans"])
    for row in results:
        print(f"{row['fixture']:9} {row['case']:8} {row['verdict']:12} trace={row['trace_id']}")
    print(f"Recorded {len(results)} synthetic fixture traces / {spans} spans: {out}")
    if not args.send:
        print("Local only. No network request was made. Add --send to export.")
        return 0
    print(f"Destination: {ENDPOINTS[args.region]} (project {PROJECT}). Only synthetic fixture data will be sent.")
    api_key=os.environ.get("FI_API_KEY") or getpass("Future AGI API Key (hidden): ").strip()
    secret_key=os.environ.get("FI_SECRET_KEY") or getpass("Future AGI Secret Key (hidden): ").strip()
    try:
        status=export_payload(payload,args.region,api_key,secret_key)
    except (RuntimeError, ValueError) as exc:
        print(f"Export not confirmed: {exc}")
        return 1
    print(f"Collector accepted HTTP {status}. Confirm traces in Future AGI > Tracing > {PROJECT}.")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
