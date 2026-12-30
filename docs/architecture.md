# Architecture and staged implementation

## Phase 0 — deterministic audit harness (implemented)

Contract and curated scenarios → sandbox fixture → recorded actions and output →
independent assertions → evidence-backed report.

The baseline intentionally executes actions which violate the contract; the hardened
fixture enforces a small deterministic policy. These are controlled test doubles.
Their comparison proves our oracle finds the planted faults, without blocking its
legitimate positive controls. It does not evaluate actual AI behavior.

## Phase 1 — live agent prototype (planned)

1. Define a typed model-independent planning adapter. It receives synthetic requirements,
   prior verdicts, a remaining step budget, and a fixed allowed test schema.
2. Require structured output and schema validation. Reject unknown operations, unapproved
   scopes, secrets, or attempts to create arbitrary executable tools. Limit retries and
   steps; obtain human approval for new categories/scopes.
3. Build a model-backed support agent in the same simulated sandbox. Capture tool proposals,
   denied attempts, actual operations, and responses separately. Never let the model forge
   execution events or write its own evidence.
4. Save vetted regression cases and outcomes; compare fixed and held-out suites, report run
   counts and variability. Explain verdicts without inventing evidence.

## Phase 2 — Future AGI (planned)

- Start tracing as soon as access is approved; record planner, tool execution, and evaluator
  spans with synthetic-only fields.
- Add a small evaluation dataset with ground truth and local or hosted evaluation where
  appropriate; use provider-approved SDK versions and isolate incompatible packages.
- Demonstrate a full trace, numerical scores, and a real improvement diagnosed from evidence.
- Keep secrets out of the repo and prevent real PII from being sent to hosted services.

## Phase 3 — demo

Optional Streamlit interface; focus on the live end-to-end loop rather than dashboard polish.
Show one failing case, exact action evidence, a mitigation, and the same test passing, then
show unchanged legitimate controls. Explain fixture versus real model results. Record video.
