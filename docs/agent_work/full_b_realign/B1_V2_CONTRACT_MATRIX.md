# B1 V2 contract matrix (proposal)

Status: `CANDIDATE_PENDING_REVIEW`

| Contract ID | Contract | Production boundary | Current test node | Coverage | Status |
| --- | --- | --- | --- | --- | --- |
| B1-C01 | Ordinary Router ingress is metadata-only when takeover flags are off | `AgentControlPlane.apply_route` | `tests/unit/test_full_b_router_authority.py::test_metadata_route_has_no_execution_lifecycle` | direct | PASS |
| B1-C02 | Native Search claim is disabled unless all takeover flags are enabled | `SemanticRouterPlugin.claim_internal_native_search_before_plugins` | `tests/unit/test_full_b_router_authority.py::test_native_search_claim_is_disabled_without_all_b1_flags` | negative | PASS |
| B1-C03 | Router schema keeps takeover/direct-send/native-search controls disabled by default | semantic-router config schema | `tests/unit/test_semantic_router_schema.py::test_semantic_router_schema_builds_default_config` | regression | PASS |
| B1-C04 | Metadata-only routing does not create provider/tool execution state | `AgentControlPlane.apply_route` | `tests/unit/test_full_b_router_authority.py::test_metadata_only_route_does_not_create_provider_execution_state` | direct | PASS |
| B1-C05 | A missing Router classification leaves an ordinary event unclaimed | `AgentControlPlane.apply_route` | `tests/unit/test_full_b_router_authority.py::test_disabled_router_with_no_route_keeps_event_unclaimed` | negative | PASS |
| B1-C06 | Explicit command terminal path remains separate from ordinary Router metadata | command result boundary | `tests/unit/test_b2_response_authority_baseline.py::test_router_command_retains_its_separate_stop_and_result_path` | regression | PASS |
| B1-C07 | Background job notification remains isolated from ordinary reply | notification callback | `tests/unit/test_semantic_router_capabilities.py::test_background_job_notification_remains_separate_from_ordinary_reply` | regression | PASS |
| B1-C08 | Mailbox coalescing preserves a single newest event | mailbox coalescer | `tests/unit/test_semantic_router_mailbox.py::test_same_sender_fragments_merge_into_newest_event` | regression | PASS |
| B1-C09 | PipelineScheduler executes ordered stages and honors stop propagation | `PipelineScheduler.execute` | `tests/unit/test_pipeline_scheduler.py::test_execute_runs_stages_in_order_and_stops_after_event_stop` | integration | PASS |
| B1-C10 | Ordinary active events reach each scheduled stage | `PipelineScheduler.execute` | `tests/unit/test_pipeline_scheduler.py::test_execute_reaches_all_stages_when_event_remains_active` | integration | PASS |
| B1-C11 | Required tool mismatch is rejected without dispatch | `RequiredToolDispatcher.dispatch` | `tests/unit/test_required_tool_dispatcher.py::test_rejects_tool_that_does_not_match_committed_plan` | negative | PASS |
| B1-C12 | Required tool failure remains controlled without fallback | `RequiredToolDispatcher.dispatch` | `tests/unit/test_required_tool_dispatcher.py::test_failure_is_controlled_without_any_fallback` | negative | PASS |
| B1-C13 | Native Search terminal result is not re-consumed | Native Search terminal boundary | `tests/unit/test_native_search_single_delivery.py::test_terminal_native_result_is_not_consumed_by_decorate_or_respond` | regression | PASS |
| B1-C14 | Canary claim precedes legacy plugin dispatch | Canary claim hook | `tests/unit/test_internal_canary_provider_routing.py::test_native_search_claim_precedes_legacy_plugin_dispatch` | integration | PASS |

The eight nodes above are the complete candidate proposal. No fixed count is
claimed. Provider/Runner execution ownership and Route Plan lifecycle remain
deferred to later architecture work. Malformed Router metadata remains an
open production contract: current parsing can raise on invalid confidence and
has no approved L2-only behavior. This candidate cannot activate while that
gap remains open.
