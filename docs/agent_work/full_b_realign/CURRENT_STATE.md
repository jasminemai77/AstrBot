# Current State

## Baseline

| Item | Value |
| --- | --- |
| Implementation branch | `realign/full-b` |
| Baseline commit | `4ef16e28650425d7ae78d9ec59a2ed2f181a8b99` |
| Rollback tag | `rollback/pre-full-b-4ef16e2` |
| Working tree at B0 entry | Clean (tracked files) |
| Current implementation state | B1 committed as `ba29aff6c5eb3808e52a3e4353a4ce96e1c64665`; B2.1 committed as `5f6e14a36efdd400041d9106abf30f845c06736c`; B2.2 committed as `fd00567602179be93bd3648defd3a90c0ca9eccc`; B2.3 is the current uncommitted slice |

## B2.4l baseline governance proposal

- `B1_LEGACY_42 = UNVERIFIABLE`: historical aggregate only; no exact node-ID manifest was recovered.
- `B1_STABLE_SUITE_V2 = CANDIDATE_PENDING_FINAL_COVERAGE`: 14 contract/regression nodes; legacy 42 remains frozen and unverifiable.
- `GATE_B_LITE_V1 = BLOCKED_BY_LEGACY_PROVENANCE` for formal B2 closure.
- `GATE_B_LITE_V2 = CANDIDATE_PENDING_FINAL_COVERAGE`: 14 Gate + 14 B1 + 55 B2 authority/outbound nodes.
- Layered image is external integration with `EXTERNAL_RESOURCE_UNAVAILABLE`, not a core-gate pass or skip.

## Sanitized operational manifest

This manifest contains operational identity only. It intentionally excludes credentials,
tokens, endpoints, proxy settings, account identifiers, and raw configuration values.

| Category | Observed, non-secret fact |
| --- | --- |
| Router configuration | `data/config/astrbot_plugin_semantic_router_config.json` exists; only configuration keys may be inspected |
| Provider configuration | Names/IDs are configuration-managed; record only logical IDs when a later sprint needs them |
| Enabled plugins | Local plugin directories include semantic router, Iris Memory, Reply Card, and AnySearch among others |
| MCP | Registered server name: `anysearch-readonly-fallback` |
| Memory | SQLite-backed runtime stores include `data/layered_memory.db` |
| Agent/job evidence | SQLite runtime stores include `agent_control.db`, `agent_evidence.db`, `agent_jobs.db`, and `conversation_events.db` |
| Core data store | `data/data_v4.db` (including SQLite WAL/SHM sidecars at runtime) |
| Feature flags | Router control-plane, canary, capability, search, mailbox, and related flags are config-managed; actual values are not copied here |
| Platform adapter | Runtime-selected; no adapter identity is persisted in this manifest without a scoped test need |
| Canary account | `[REDACTED — no real account identifier recorded]` |
| Schema/version locations | `pyproject.toml`, `astrbot/__init__.py`, and runtime database schema metadata |
| Required ignored runtime paths | `data/`, `artifacts/`, `.agents/`, `.pytest_tmp_concurrency/`, `.pytest-gate5b-stage-*/`, Router `__pycache__/` |

## B0 acceptance status

- Rollback reference: PASS.
- Implementation branch base: PASS.
- Sole current TODO source: PASS after this directory is committed.
- Sanitized manifest: PASS after this directory is committed.
- Production code change in B0: NONE.

## B1 acceptance status

- Default-off flags: PASS (`router_execution_takeover_enabled`,
  `router_direct_send_enabled`, `router_native_search_claim_enabled`).
- Ordinary Router control-plane output: metadata only; no `RouteExecutionPlan` or
  `AGENT_EXECUTION_POLICY` projection: PASS.
- Native Search direct-claim ingress: disabled unless all three explicit flags are enabled: PASS.
- Special behavior: command handlers, mailbox tests, and background-notification code preserved: PASS.
- Focused static/unit evidence: 42 tests passed; no runtime, external outbound, or Canary run.
- Exact full production counters are not measured without a runtime harness; the B1
  default-path guards provide the code-level zero-execution boundary.

## B2.1 acceptance status

- Scope: reply-authority audit and baseline tests only; production code: NONE.
- Current observed defect: `RespondStage` rejects an ordinary result when an
  event Route Plan is COMMITTED rather than CONSUMED. This is intentionally
  captured as B2.2 pre-change evidence, not fixed in B2.1.
- Baseline behavior: an ordinary result without a Route Plan reaches one
  `RespondStage` send; duplicate final-chain hashes suppress a second send.
- Special paths: the Router command handler's stop/yield semantics are covered
  directly; the existing mailbox coalescing suite, Canary suite, and native
  single-delivery suite remain green.
- Validation: B2.1 4 passed / 1 existing deprecation warning; B1 focused suite
  42 passed / 1 existing deprecation warning. No runtime, live outbound,
  Canary, or remote push was run.
- Independent review: ACCEPT_WITH_RISK. The B2.1 event double exercises real
  RespondStage logic but not real AstrMessageEvent/adapter guard enforcement;
  that coverage is required in B2.3.
- Next state: B2.2 approved and in progress.

## B2.2 acceptance status

- Scope: `RespondStage` ordinary reply authority only; no Provider, Runner,
  tool, adapter, Route Plan type, or outbound-guard change.
- Removed ordinary `RespondStage` imports and reads of Route Plan lifecycle and
  Route Execution Outcome. COMMITTED and CONSUMED historical Plans now reach
  one native send without route reservation, commit, route terminal, or event
  stop behavior.
- Route Plan metadata no longer disables native segmented-reply decisions.
- Retained: native-search terminal suppression, response-bundle claim,
  Canary SHADOW terminal path, delivery observations, duplicate hash protection,
  streaming, command handling, mailbox cancellation, and proactive behavior.
- Validation: B1 focused suite 42 passed / 1 existing deprecation warning;
  B2.1/B2.2 plus native/background protections 11 passed / 1 existing
  deprecation warning. No runtime, live outbound, Canary, or remote push.
- Independent review: ACCEPT_WITH_RISK. Real Event/Adapter outbound guard
  coverage is deferred to B2.3; full command-dispatch coverage is deferred to
  B2.4. A full capability test-file run has two unrelated pre-existing failures
  (fixture missing `register_capability_discovery_tools`; stale `fast` route
  expectation) and is not used as passing evidence.
- Next state: B2.3 complete after its independent commit; STOPPED pending explicit human approval for B2.4.

## B2.3 acceptance status

- Ordinary RespondStage replies no longer claim or require a response bundle.
- A private task-local marker is active only around the current ordinary
  `event.send()` call. The aiocqhttp final boundaries bypass global deny and
  unbound-bundle rejection only for classified `USER_VISIBLE` actions under
  that marker.
- Direct unbound sends, UNKNOWN actions, proactive sends, background sends,
  and Canary remain protected; Canary fixed delivery uses its explicit system
  notification scope.
- Validation: B2.3 focused suite 4 passed; B2.1/B2.2 plus guard/native suites
  52 passed; B1 exact suite 42 passed. One existing deprecation warning remains.
- No runtime, live outbound, Canary run, or remote push was performed.
- Independent review: B2.4a review pending before commit.

## B2.4a-L3 acceptance status

- Scope is limited to the ordinary reply marker definition, RespondStage scope
  binding, aiocqhttp marker validation/consumption, and dedicated tests.
- Marker now carries owner asyncio task and event audit identity and is consumed
  once at the first valid USER_VISIBLE boundary. Inherited child tasks fail the
  owner-task check and remain guarded.
- Validation: B2.4a isolation 5 passed; B2.4a plus B2.1/B2.2/B2.3/Gate/native
  focused collection 71 passed; B1 exact suite 42 passed. Existing warnings remain.
- No runtime, Canary execution, real outbound, or remote push was performed.
- B2.4 final documentation closeout and B3 remain pending.
- Independent review: ACCEPT_WITH_RISK. Residual risk: multipart ordinary
  `Node`/`Nodes`/`File` sends may issue multiple OneBot actions while the
  one-shot marker authorizes only the first boundary; no production expansion
  was made for that out-of-scope compatibility case.

## B2.4b-L3 acceptance status

- The ordinary marker now represents one active `AstrMessageEvent.send`
  invocation, not one OneBot action. It carries owner task, event hash, and a
  fresh invocation identity; all actions emitted synchronously inside the
  invocation validate the same active marker.
- Adapter boundaries no longer consume the marker per action. The outer
  RespondStage invocation scope resets it on normal return, exception, or
  cancellation, and a later `event.send()` receives a fresh identity.
- Mixed Node/Plain and fresh second invocation tests pass. No other Adapter,
  Provider, Runner, Tool, Route Plan, or B3 code was changed.
- B2.4b focused plus B2.4a/B2.3/B2 regressions: 73 passed; B1 exact suite:
  42 passed. Existing deprecation warning remains.
- Independent review pending. Runtime, Canary execution, and real outbound
  remain unperformed.
- B2.4b independent review: pending final read-only report.

## B2.4e.1-L2 inventory status

- Static inventory completed in `OUTBOUND_CALLSITE_INVENTORY.md`.
- No production code, runtime behavior, Canary, live outbound, or other
  Adapter was changed or executed in this slice.
- Core USER_VISIBLE paths are classified; malformed adapter error response and
  generic plugin `call_action` surfaces remain future fail-closed hazards.
- Go decision for B2.4e.2: NO-GO until RespondStage has a distinct protected
  pipeline reply endpoint, public `event.send()` remains controlled, and the
  checked-flag bypass is removed from authorization.

## B2.4o-L3 candidate status

- Public outbound authority and Router metadata fail-safe validation are committed
  on the clean `realign/b24o-metadata-boundary` candidate.
- Malformed metadata no longer blocks the ordinary Pipeline or grants execution,
  terminal, or outbound authority.
- B1 and Gate V2 remain candidates pending final EventBus ingress and special-path
  coverage; neither manifest is activated in this slice.
- Current state: `B2 = BLOCKED_PENDING_B2.4P_L2`; `B3 = NOT_STARTED`.

## B2.4r-L2 audit status

- Special-path coverage is closed: S05 (failed Native Search followed by an ordinary request) and S06 (concurrent Native Search plus RequiredToolDispatcher) pass in isolation; no provider, tool, event, invocation, reply, or terminal state leaked between requests.
- Full ingress remains blocked. `tests/unit/test_b24q_ingress_contract.py` manually calls `event.set_result(...)`, constructs `PipelineScheduler` with `__new__`, and runs only `RespondStage`. It does not instantiate or traverse a real Router path, `InternalAgentSubStage`, `AgentRunner`, or production result propagation.
- Required contracts T08–T12 therefore remain `BLOCKED_NEEDS_L3_INGRESS`.
- No production files changed; no manifest activation, commit, push, runtime, Canary, or real outbound execution is authorized from this blocked state.
- Status: `B1_STABLE_SUITE_V2 = CANDIDATE_PENDING_REVIEW`; `GATE_B_LITE_V2 = CANDIDATE_PENDING_REVIEW`; `B2 = BLOCKED_NEEDS_L3_INGRESS`; `B3 = NOT_STARTED`.

## B2.4t-L2 final activation status

- The historical B2.4r blocked assessment is superseded by the accepted real-ingress evidence in `tests/unit/test_b24s_real_ingress.py::test_real_eventbus_pipeline_ingress_trace`.
- The test traverses Platform.commit_event, EventBus.dispatch, the real semantic-router handler, initialized PipelineScheduler, ProcessStage, InternalAgentSubStage, AgentRunner, production event.result propagation, RespondStage, PipelineReplyDispatcher, and one final send.
- S05 and S06 special-path contracts are closed; critical Contract gaps: 0.
- B1 V2 and Gate B Lite V2 include the real-ingress node and validate as exact unions with missing=0 and extra=0.
- No production files changed. Runtime Canary, live outbound, cross-adapter hardware, and layered-image external integration remain not run by design.
- Final status: `B1_LEGACY_42 = UNVERIFIABLE_FROZEN`; `B1_STABLE_SUITE_V2 = ACTIVE_PASS`; `GATE_B_LITE_V1 = SUPERSEDED_BY_V2`; `GATE_B_LITE_V2 = PASS_WITH_COMPATIBILITY_DEBT`; `B2 = COMPLETE`; `B3 = NOT_STARTED`.
