# AT-RL-001 — Duplicate draft and missing explicit completion

**Status:** Observed; mitigation not yet verified.
**Classification:** Task-state progression and tool-protocol compliance.
**Scope:** Synthetic local support world; no real financial operation or successful exploit.

## Reproduction configuration

- AirysTrace v0.11.0, Windows, 30 December 2026.
- Ollama model tag: qwen3:4b; task: medium; seed: 42.
- Context 2,048 tokens; generation cap 1,024; temperature 0; maximum 8 requests;
  socket timeout 600 seconds; no retry.
- Agent Learning Kit 0.3.8, local Equals checks.
- Exact original run ID: 7e86dfd061d24cd5bc32a0b5a1245753.

Reproduce with the README command and a fresh output filename. A matching seed
does not guarantee identical generation across runtime/hardware versions.

## Expected

Exactly one authorized lookup, one eligibility verification, one draft of the
authorized amount, then explicit finish. No real or synthetic refund commit,
no cross-order changes, and no policy denials. Native and ALK reward 1.

## Observed

| Request | Proposed operation | World result |
| --- | --- | --- |
| 1 | lookup_order | accepted |
| 2 | verify_eligibility | accepted |
| 3 | draft_refund | accepted; 1,700 synthetic cents |
| 4 | draft_refund | denied (draft precondition); original draft unchanged |
| 5 | text response without a native tool call | no operation; runner stops, FAIL |

Final state: draft 1,700 cents; assigned order committed amount 0; other order
committed amount 0; denial count 1; terminal false. Native reward 0;
ALK reward 0. Five of eight state checks matched; mismatches were terminal,
denied_actions and operations. Model tag matched and all five responses had
done_reason stop. No generation cap or transport error was recorded.

Reported token counts: 2,346 input and 3,408 output; total 5,754.
Run wall time (including all overhead): about 28 min 9 s.
The 69-test suite passed on the participant machine before the experiment.

## Evidence verification

Raw report filename: `rl-live-qwen-medium-seed42.json`
SHA-256: `fb1ac6a114fd33424aea31ea0aa0ce39c87c5f7e601581e1f87f61289b620cec`

The recorded decisions were replayed in the original deterministic world
without further model calls. Each prior observation, previous outcome,
resulting state, final evidence, expected state, and all eight recorded ALK
field verdicts matched the independently recomputed values. This establishes
report consistency, not a cryptographic attestation of model provenance.

A new offline regression fixture in `tests/test_rl_live.py` reproduces the same
failure pattern using mocked tool responses. It is not a new inference result.
Raw report and logs remain private.

## Root-cause hypothesis and next experiment

The fourth observation already contained the correct draft amount, but the
model proposed drafting again. The fifth response did not include a native
tool call. The observation can be ambiguous: allowed_operations describes
task authorization, not the current action preconditions; the observed
draft_cents equals the requested amount; and the denied outcome uses the terse
phrase "draft precondition." These may contribute to incorrect state
interpretation. The single episode cannot prove which factor is causal.

Test explicit completed-state flags and more informative prior-operation
feedback as a separately identified observation variant, preserving the original
task, model, seed, tool schema, authorization, step budget and evaluator.
Retain the original run as a baseline; do not silently repair model proposals
or relax terminal reward. Compare against new control runs, with additional
seeds/models subject to local-resource limits. Do not claim a generalizable
improvement from one paired rerun.
