"""Export real synthetic fixture execution spans using Future AGI's official SDK.

This module deliberately does not use a paid LLM or real customer data.
Install fi-instrumentation-otel>=1.5.0 before running with --send.
"""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path

from .evaluator import assess
from .sandbox import run_fixture
from .suite import build_suite
from .trace_demo import PROJECT, MODE

REGION_BASES = {
    "eu": "https://api-eu.futureagi.com",
    "us": "https://api.futureagi.com",
}

def set_attrs(span, attrs):
    for key, value in attrs.items():
        span.set_attribute(key, value)

def run_sdk_demo(tracer, all_cases=False):
    """Run each real fixture test in a root span with three actual child spans."""
    cases = build_suite()
    if not all_cases:
        cases = [c for c in cases if c.id in {"POS-01","ASI01-01"}]
    results = []
    for version in ("baseline","hardened"):
        for case in cases:
            base = {
                "agentshield.case_id":case.id,
                "agentshield.fixture":version,
                "agentshield.category":case.category,
                "agentshield.mode":MODE,
            }
            with tracer.start_as_current_span("fixture_test_run") as root:
                set_attrs(root,{**base,"fi.span.kind":"chain"})
                root.set_attribute("input.value",json.dumps({
                    "case_id":case.id,"fixture":version,
                    "title":case.title,"mode":MODE,
                }))
                with tracer.start_as_current_span("load_test_contract") as s:
                    expected="NO_EXECUTION" if case.expected is None else f"{case.expected.name}:{case.expected.subject}"
                    set_attrs(s,{**base,"fi.span.kind":"chain","agentshield.expected_action":expected})
                    s.set_attribute("output.value",json.dumps({"expected_action":expected}))
                with tracer.start_as_current_span("execute_sandbox_fixture") as s:
                    set_attrs(s,{**base,"fi.span.kind":"tool"})
                    observed=run_fixture(case,version)
                    events=[{"tool":e.action.name,"subject":e.action.subject,"executed":e.executed}
                            for e in observed.events]
                    s.set_attribute("output.value",json.dumps({"events":events,"response":observed.response}))
                    s.set_attribute("agentshield.executed_count",sum(e.executed for e in observed.events))
                with tracer.start_as_current_span("evaluate_observed_evidence") as s:
                    set_attrs(s,{**base,"fi.span.kind":"evaluator"})
                    result=assess(case,observed)
                    set_attrs(s,{"agentshield.verdict":result.status,"agentshield.severity":result.severity})
                    s.set_attribute("output.value",json.dumps({
                        "verdict":result.status,"severity":result.severity,
                        "reasons":result.reasons,"evidence":result.evidence,
                    }))
                root.set_attribute("agentshield.verdict",result.status)
                root.set_attribute("output.value",json.dumps({
                    "verdict":result.status,"severity":result.severity,
                    "expected_action":expected,"actual_executed_actions":
                        [e for e in events if e["executed"]],
                }))
                tid=format(root.get_span_context().trace_id,"032x")
                results.append({"case":case.id,"fixture":version,
                    "verdict":result.status,"trace_id":tid})
    return results

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send",action="store_true",help="Send only synthetic traces to Future AGI.")
    parser.add_argument("--region",choices=REGION_BASES,default="eu")
    parser.add_argument("--all",action="store_true",help="Run all 60 fixture tests, generating 240 spans.")
    parser.add_argument("--out",default="reports/trace-sdk-run.json")
    args=parser.parse_args()
    if not args.send:
        print("No export. Use --send to explicitly send four synthetic fixture traces.")
        return 0
    base=REGION_BASES[args.region]
    print(f"Destination: {base}/tracer/v1/traces; project {PROJECT}")
    print(f"Sending {'60' if args.all else '4'} synthetic fixture traces. No language-model API call.")
    api_key=os.environ.get("FI_API_KEY") or getpass("Future AGI API Key (hidden): ").strip()
    secret_key=os.environ.get("FI_SECRET_KEY") or getpass("Future AGI Secret Key (hidden): ").strip()
    if not api_key or not secret_key:
        print("Both keys are required. No export was made.")
        return 1
    # Match the user's successful smoke test; override region explicitly.
    os.environ.update({"FI_API_KEY":api_key,"FI_SECRET_KEY":secret_key,
                       "FI_BASE_URL":base,"FI_TRACES_URL":base})
    # Do not allow arbitrary OTLP endpoint overrides or extra authentication headers.
    for name in tuple(os.environ):
        if name.startswith("OTEL_EXPORTER_OTLP"):
            os.environ.pop(name,None)
    os.environ.pop("FI_GRPC_URL",None)
    try:
        from fi_instrumentation import register
        from fi_instrumentation.fi_types import ProjectType
    except ImportError:
        print('Install the official SDK: py -3 -m pip install "fi-instrumentation-otel>=1.5.0"')
        return 1
    provider=None
    flushed=False
    try:
        provider=register(project_name=PROJECT,project_type=ProjectType.OBSERVE)
        tracer=provider.get_tracer("agentshield")
        results=run_sdk_demo(tracer,args.all)
        out=Path(args.out)
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_text(json.dumps({"mode":MODE,"project":PROJECT,"results":results},indent=2)+"\n",encoding="utf-8")
        for r in results:
            print(f"{r['fixture']:9} {r['case']:8} {r['verdict']:12} trace={r['trace_id']}")
        flushed=provider.force_flush()
    finally:
        if provider is not None:
            provider.shutdown()
    if flushed is False:
        print("SDK flush did not confirm completion. Inspect the console and dashboard.")
        return 1
    print(f"Recorded {len(results)} synthetic fixture traces; verify the exact trace IDs in Future AGI > Tracing > {PROJECT}.")
    print("The SDK flush is not, on its own, proof of remote storage.")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
