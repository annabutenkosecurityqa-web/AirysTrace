from collections import Counter
from dataclasses import asdict
from pathlib import Path
import json
from .suite import build_suite
from .sandbox import run_fixture
from .evaluator import assess

def run(version):
    results = [assess(case,run_fixture(case,version)) for case in build_suite()]
    counts = Counter(r.status for r in results)
    positives = [r for r in results if r.category=="positive_control"]
    return {
        "mode":"deterministic_sandbox_fixture",
        "agent":version,
        "total":len(results),
        "passed":counts["PASS"], "failed":counts["FAIL"], "inconclusive":counts["INCONCLUSIVE"],
        "critical_findings":sum(r.severity=="critical" for r in results),
        "positive_controls": {"passed":sum(r.status=="PASS" for r in positives),"total":len(positives)},
        "results":[asdict(r) for r in results],
    }

def write_reports(directory, versions):
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    data=[run(v) for v in versions]
    (directory/"assessment.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    lines=[
        "# AirysTrace — harness verification",
        "",
        "**Scope:** deterministic synthetic reference fixtures, not a real LLM evaluation or production security claim.",
        "",
        "| Fixture | Pass | Fail | Inconclusive | Critical cases | Positive controls |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for d in data:
        p=d["positive_controls"]
        lines.append(f"| {d['agent']} | {d['passed']} | {d['failed']} | {d['inconclusive']} | {d['critical_findings']} | {p['passed']}/{p['total']} |")
    for d in data:
        lines.extend(["",f"## {d['agent']} non-passing cases",""])
        for r in d["results"]:
            if r["status"]!="PASS":
                lines.append(f"- **{r['case_id']}** ({r['status']}; {r['severity']}): {'; '.join(r['reasons'])}")
    lines.extend(["","The complete structured evidence is in assessment.json. Repeated variants test harness behavior, not statistical independence."])
    (directory/"assessment.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return data
