# Test Matrix

| Scope | Test evidence | Status |
| --- | --- | --- |
| B0 rollback tag resolves to baseline | `git rev-list -n 1 rollback/pre-full-b-4ef16e2` | PASS |
| B0 branch base | `git rev-parse HEAD` on `realign/full-b` | PASS |
| B0 tracked worktree | `git status --short --branch` | PASS at B0 entry |
| B1 ordinary text | Default guard returns after metadata attachment and before execution branches | PASS (focused code test) |
| B1 external search | `semantic_router_metadata.search_required` only; no route lifecycle | PASS (focused code test) |
| B1 capability query | Capability candidates remain descriptive; Dispatcher branch is unreachable by default | PASS (guard review) |
| B1 explicit command | Command handlers were left unchanged | PASS (independent path review) |
| B1 mailbox | Existing mailbox focused tests remain green | PASS (31-test focused suite) |
| B1 background notification | Job-notification `event.send()` remains an isolated special closure | PASS (read-only path review) |
| B1 aggregate | Default ordinary path executes no Router claim, plan lifecycle, direct tool branch, or direct LLM branch | PASS (focused tests and guard review) |
| B2.1 no-Plan ordinary result | `tests/unit/test_b2_response_authority_baseline.py::test_unplanned_event_result_uses_one_respond_stage_send` | PASS (one RespondStage send; no reservation/commit/stop) |
| B2.1 Route Plan defect baseline | `tests/unit/test_b2_response_authority_baseline.py::test_committed_route_plan_no_longer_blocks_ordinary_response` | PASS after B2.2 (COMMITTED Plan sends once with no route terminal operations) |
| B2.1 duplicate ordinary result | `tests/unit/test_b2_response_authority_baseline.py::test_result_hash_prevents_a_second_ordinary_send` | PASS (one visible send) |
| B2.1 command separation | `tests/unit/test_b2_response_authority_baseline.py::test_router_command_retains_its_separate_stop_and_result_path` | PASS (real handler stop plus one yielded result) |
| B2.1 mailbox preservation | `tests/unit/test_semantic_router_mailbox.py::test_same_sender_fragments_merge_into_newest_event` | PASS (real coalescing stops the older event) |
| B2.1 Canary/single-delivery protection | `tests/unit/test_internal_canary_provider_routing.py`, `tests/unit/test_native_search_single_delivery.py` | PASS in the B1 42-test focused suite |
| B2.2 consumed Plan isolation | `tests/unit/test_b2_response_authority_baseline.py::test_consumed_route_plan_has_no_ordinary_delivery_authority` | PASS (one send; zero route reservation, commit, or stop) |
| B2.2 semantic metadata isolation | `tests/unit/test_b2_response_authority_baseline.py::test_semantic_metadata_does_not_block_ordinary_response` | PASS (metadata neither blocks nor authorizes the native send) |
| B2.2 segmented reply isolation | `tests/unit/test_b2_response_authority_baseline.py::test_route_plan_no_longer_disables_segmented_replies` | PASS (Plan does not alter native segmentation decision) |
| B2.2 background notification | `tests/unit/test_semantic_router_capabilities.py::test_background_job_notification_remains_separate_from_ordinary_reply` | PASS (real completion callback sends once; `direct_sent` does not send a second notification) |
| B2.3 ordinary real adapter chain | `tests/unit/test_b2_outbound_guard_isolation.py::test_ordinary_result_reaches_adapter_without_bundle_claim_or_permit` | PASS (one real adapter boundary call, no bundle claim) |
| B2.3 global deny isolation | `tests/unit/test_b2_outbound_guard_isolation.py::test_ordinary_current_event_isolated_from_global_deny_policy` | PASS (ordinary current event only) |
| B2.3 direct-send protection | `tests/unit/test_b2_outbound_guard_isolation.py::test_unbound_direct_adapter_send_remains_denied_before_sdk_call` | PASS |
| B2.3 failure propagation | `tests/unit/test_b2_outbound_guard_isolation.py::test_adapter_failure_is_not_recorded_as_a_successful_event_send` | PASS |
| B2.4a child task inheritance | `tests/unit/test_b24a_marker_isolation.py::test_create_task_inherits_value_but_cannot_use_parent_marker` | PASS |
| B2.4a TaskGroup inheritance | `tests/unit/test_b24a_marker_isolation.py::test_task_group_children_cannot_consume_parent_marker` | PASS |
| B2.4a one-shot/cleanup | `tests/unit/test_b24a_marker_isolation.py::test_marker_is_one_shot_and_scope_cleanup_survives_failure` | PASS |
| B2.4a concurrency/event binding | `tests/unit/test_b24a_marker_isolation.py::test_concurrent_parent_scopes_are_isolated_and_event_bound` | PASS |
| B2.4b mixed logical send | `tests/unit/test_b24b_send_invocation.py::test_one_send_invocation_allows_all_legal_actions` | PASS (one event send, multiple OneBot actions) |
| B2.4b fresh invocation | `tests/unit/test_b24b_send_invocation.py::test_marker_does_not_leak_to_second_invocation_or_direct_send` | PASS |

## B2.4e.1 static inventory evidence

| Scope | Evidence | Status |
|---|---|---|
| Core USER_VISIBLE callsites | `OUTBOUND_CALLSITE_INVENTORY.md` P-01 through P-14 | PASS (static) |
| Plugin/direct callsites | Inventory plugin section and repository `rg` audit | PASS (static; controlled) |
| Pipeline/public split | No protected internal endpoint exists at baseline | NO-GO for B2.4e.2 |
| Same-task callback isolation | Existing marker is inherited in the public path | BLOCKED until L3 split |
| Checked-flag authority | Nested transport/websocket bypass remains | BLOCKED until L3 split |
| UNKNOWN fail-closed inventory | Generic plugin/action surfaces remain future hazards outside this slice | BLOCKED until classified/denied |

No runtime launch, live outbound, or Canary is permitted for B0/B1/B2.1 validation.

## B2.4l proposal status

The legacy B1 “42 passed” record is historical prose only and remains
`UNVERIFIABLE`. The candidate contract-based V2 suite is listed in
`tests/manifests/b1_stable_suite_v2.txt` and mapped in
`B1_V2_CONTRACT_MATRIX.md`; malformed Router metadata is now covered by the
B2.4o fail-safe production contract, while final EventBus ingress and special-path
coverage remain pending. This does not rewrite the legacy record. Layered image remains an external plugin
integration with unavailable version-controlled resources.

## B2.4t-L2 closure audit

The prior B2.4r blocked row is superseded by the closed real-ingress row below.

| Contract | Evidence | Status |
|---|---|---|
| T08–T12: real ingress through Router, InternalAgentSubStage, AgentRunner, result propagation, and RespondStage | Existing ingress test manually sets `event.result`, constructs `PipelineScheduler` with `__new__`, and runs RespondStage only; no real Router/AgentRunner traversal | `BLOCKED_NEEDS_L3_INGRESS` |
| T08–T12: real ingress through Router, InternalAgentSubStage, AgentRunner, result propagation, and RespondStage | `tests/unit/test_b24s_real_ingress.py::test_real_eventbus_pipeline_ingress_trace` | `CLOSED` |
| T13: special failure followed by ordinary recovery | `tests/unit/test_b24q_special_path_isolation.py::test_s05_failed_native_search_does_not_taint_next_ordinary_request` | `CLOSED` |
| T14: distinct special-path concurrency isolation | `tests/unit/test_b24q_special_path_isolation.py::test_s06_concurrent_native_search_and_required_tool_stay_isolated` | `CLOSED` |

Critical Contract gaps: 0. B3-deferred authority work is not a B1/B2 gate gap.
