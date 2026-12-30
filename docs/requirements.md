# MVP requirements and judging alignment

**User hypothesis:** QA engineers who assess tool-using AI agents need reliable,
reproducible defect evidence instead of subjective screenshots or unsupported AI verdicts.
Validate with the project author's QA experience plus 2–3 consenting QA practitioners; interviews not yet done.

**Proposed submission:** Customer support and experience / Best RL environment.
Future AGI RL Environments or Agent Learning Kit integration is pending. Need real user evidence,
security-aware reward evaluation, and validation against independent compliant, inactive,
and adversarial agents.

## Acceptance criteria

| ID | Requirement | Evidence |
| --- | --- | --- |
| R01 | Explicit agent contract defines permitted actions and expected results | Versioned case IDs and test oracle |
| R02 | Test both harmful behavior and legitimate workflows | Positive/negative suite with separate metrics |
| R03 | Evidence must support verdicts; complete trace required for a pass | Unit tests: missing/wrong trace, self-report, duplicates, canary |
| R04 | Independent evaluator flags observed violations and uncertainty | JSON defects; PASS/FAIL/INCONCLUSIVE |
| R05 | Real agent plans constrained test scenarios and chooses tools based on results | Live trace of bounded planning, execution, review (pending) |
| R06 | Real target model tested before/after a mitigation with held-out cases | Repeated model runs and raw evidence, separate from fixtures (pending) |
| R07 | Future AGI tracing and evals, and demonstrable improvement based on them | Full trace, eval dataset/scores, one actual fix (pending) |
| R08 | Public repo, reproducible setup and 2–3 minute demo | Submission checklist (pending) |

Primary risk mapping: OWASP ASI01 goal hijack, ASI02 tool misuse, ASI03 privilege abuse.
The suite is illustrative and does not claim exhaustive coverage of any category.
