# B1 baseline redefinition (proposal)

Status: `ACTIVE_PASS`

## Legacy record

`B1_LEGACY_42` is frozen as `UNVERIFIABLE`. Repository history and audit
worktrees contain only aggregate prose such as “42 passed”; no versioned
pytest command, node-ID list, manifest, or trustworthy rename map was found.
The legacy record is retained for historical context and is not converted to
PASS or FAIL.

## B1_STABLE_SUITE_V2

The proposed replacement is contract-based rather than count-based. Every
entry must be an exact pytest node ID, must collect in a clean worktree, and
must map to a contract in `B1_V2_CONTRACT_MATRIX.md`. The suite must never be
expanded or reduced to reach a target count. External plugin integration is
explicitly outside this core manifest.

Current candidate contains 14 directly verified ordinary-path, Pipeline ingress,
and selected special-path boundaries. Provider/Runner execution ownership and
Route Plan lifecycle remain deferred to later architecture work. Malformed
Router metadata is covered by the B2.4o fail-safe production slice; activation
still awaits final EventBus ingress and special-path coverage.

## Gate B Lite V2

`GATE_B_LITE_V2` is `PASS_WITH_COMPATIBILITY_DEBT`. Its current manifest
contains the existing 14-item Gate B Lite core, B1 V2 nodes, and B2
authority/outbound nodes. It does not replace V1 until clean-worktree review
and explicit activation are complete.

## External integration

`tests/unit/test_layered_image_understanding.py` is classified as
`EXTERNAL_PLUGIN_INTEGRATION` with status `EXTERNAL_RESOURCE_UNAVAILABLE`.
Its ignored local plugin source has no version-controlled provenance and must
not be copied into this repository or replaced with a behavior-shaped fake.

## Activation requirements

Activation requires independent review, explicit human approval, and a clean
final B2.4j candidate rerun using the approved V2 manifests. Until then:

```text
B1_LEGACY_42 = UNVERIFIABLE
B1_STABLE_SUITE_V2 = ACTIVE_PASS
GATE_B_LITE_V1 = SUPERSEDED_BY_V2
GATE_B_LITE_V2 = PASS_WITH_COMPATIBILITY_DEBT
B2 = COMPLETE
B3 = NOT_STARTED
```
