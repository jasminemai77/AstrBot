# B1 baseline redefinition (proposal)

Status: `PROPOSED_NOT_ACTIVE`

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

Current proposal contains only directly verified B1 coverage. Missing
contracts remain recorded as `B1_V2_COVERAGE_GAP`; they are not silently
removed and must be covered by a later approved test change.

## Gate B Lite V2

`GATE_B_LITE_V2` is also `PROPOSED_NOT_ACTIVE`. Its current manifest is an
explicit skeleton containing the existing 14-item Gate B Lite core and the
three approved B1 V2 nodes. B2 authority/outbound nodes remain pending the
approved B2.4j candidate and must be added before activation. It does not
replace V1, and no V2 proposal is evidence that B2 is complete.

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
B1_STABLE_SUITE_V2 = PROPOSED_NOT_ACTIVE
GATE_B_LITE_V1 = BLOCKED_BY_LEGACY_PROVENANCE
GATE_B_LITE_V2 = PROPOSED_NOT_ACTIVE
B2 = BLOCKED_PENDING_BASELINE_APPROVAL_AND_B2.4J_COMMIT
B3 = NOT_STARTED
```
