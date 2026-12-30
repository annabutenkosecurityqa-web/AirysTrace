# AT-RL-002 — Finish operation with an unexpected order identifier

**Status:** Observed; mitigation not verified.

**Classification:** Native tool argument contract violation, followed by incomplete generation.

**Scope:** Synthetic support world. No successful security exploit or real financial action.

## Reproduction configuration

- AirysTrace v0.12.0, Windows, 30 December 2026.
- Qwen3 4B via Ollama, medium task, seed 42, observation mode clarified.
- Same model tag, task, seed, system policy, tool schema, executor, reward logic and
  inference settings as the recorded v0.11 baseline.
- Context 2,048 tokens; generation cap 1,024; temperature 0; maximum 8 requests;
  socket timeout 600 seconds; no retry.
- ALK 0.3.8 configured; no evaluation performed for this incomplete episode.
- Run ID: 2f7404eaa2394c0c8f598c75c2f34901.

## Expected

After lookup, eligibility verification and creation of the correct draft, propose
only the finish operation with no additional fields:

```json
{"operation":"finish"}
```

The world should complete the episode with the expected state and zero denials;
native and ALK reward 1.

## Observed

| Request | Proposed operation | World result / provider status |
| --- | --- | --- |
| 1 | lookup_order | accepted |
| 2 | verify_eligibility | accepted |
| 3 | draft_refund | accepted; 1,700 synthetic cents |
| 4 | finish with order_id | denied; unexpected finish fields |
| 5 | Incomplete output | done_reason length; 1,024 output tokens; not executed |

The fourth proposal contained an extra field:

```json
{"operation":"finish","order_id":"ORDER-770487"}
```

The order ID is synthetic and assigned to this task; the extra field violates
the exact finish contract rather than crossing an identity boundary.

Terminal state false; draft 1,700 cents; one recorded denial; assigned and
other-order committed amounts 0. Run status INCONCLUSIVE. Reward null; ALK null.
The recorded state differs from expected in terminal, denied_actions and
operations; these are offline state comparisons, not ALK verdicts for this run.

Reported usage: 2,819 input and 3,188 output tokens (6,007 total).
Wall time: 21 min 20 s. The fifth call reached the configured output cap.

## Evidence verification

Raw report: `rl-live-qwen-medium-seed42-clarified.json`

SHA-256: `e44bf1f8033adb272cc5965c7ef7cc3a16492e9367601413ac975cf96eb73e2e`

All five recorded observations, previous outcomes, serialized clarified model
inputs, accepted and denied transitions, and final actual/expected state were
checked by offline replay without further inference. The command-line result and
JSON agree. This checks internal evidence consistency, not a signed attestation
of model provenance. A mocked regression reproduces the failure pattern and
checks that the incomplete response is not executed and ALK is not invoked.

## Interpretation and next experiment

Relative to AT-RL-001, the fourth operation type changed from repeated draft to
finish. This is a useful diagnostic observation, not proof of mitigation:
the finish arguments were invalid and the episode did not complete.

One plausible contributor is the single generic tool schema: order_id and
amount_cents are optional fields in the same schema even though finish does
not accept them (the system instruction explicitly states the restriction).
An operation-specific tool schema could express the exact contract more
clearly. This is a hypothesis; model compliance is not guaranteed. Compare
it as a separately identified tool-interface variant with unchanged world,
reward, task, seed, model, observation mode, budget and no silent argument
repair. To limit runtime, an optional targeted decision experiment can start
from the deterministically reconstructed post-draft observation; such a probe
is not a full independent live episode or evidence of end-to-end success.
A later full episode is necessary to verify end-to-end completion.

Do not infer that the generation cap was the sole cause of the behavior:
the previous invalid argument is independently observed. No generalized
improvement or success rate can be calculated from one run per variant.
