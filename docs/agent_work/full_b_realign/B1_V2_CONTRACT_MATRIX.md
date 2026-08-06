# B1 V2 contract matrix (proposal)

Status: `PROPOSED_NOT_ACTIVE`

| Contract ID | Contract | Production boundary | Current test node | Coverage | Status |
| --- | --- | --- | --- | --- | --- |
| B1-C01 | Ordinary Router ingress is metadata-only when takeover flags are off | `AgentControlPlane.apply_route` | `tests/unit/test_full_b_router_authority.py::test_metadata_route_has_no_execution_lifecycle` | direct | PASS |
| B1-C02 | Native Search claim is disabled unless all takeover flags are enabled | `SemanticRouterPlugin.claim_internal_native_search_before_plugins` | `tests/unit/test_full_b_router_authority.py::test_native_search_claim_is_disabled_without_all_b1_flags` | negative | PASS |
| B1-C03 | Router schema keeps takeover/direct-send/native-search controls disabled by default | semantic-router config schema | `tests/unit/test_semantic_router_schema.py::test_semantic_router_schema_builds_default_config` | regression | PASS |

The three nodes above are the complete initial proposal. No fixed count is
claimed. The following historical categories remain explicit gaps until a
direct, clean-worktree test is identified or added under separate approval:
ordinary pipeline ingress, command stop semantics, mailbox cancellation,
background notification isolation, malformed metadata behavior, and
special-path boundaries.
