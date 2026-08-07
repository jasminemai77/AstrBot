# Full-B Realignment TODO

This is the sole current execution-state source for the Full-B realignment.
Historical TODOs under `unified_semantic_routing_overhaul/` and
`architecture_realign_audit/` are evidence only.

## Current sprint: B1 — Router ordinary-path authority removal

- [x] Verify baseline branch and clean tracked worktree.
- [x] Verify `rollback/pre-full-b-4ef16e2` resolves to
  `4ef16e28650425d7ae78d9ec59a2ed2f181a8b99`.
- [x] Verify `realign/full-b` starts at the approved baseline.
- [x] Establish this state directory and sanitized runtime manifest.
- [x] Commit the B0 documentation-only baseline (`89b0dea2d`).

- [x] Define default-off takeover, direct-send, and native-search-claim flags.
- [x] Make ordinary Router handling metadata-only.
- [x] Preserve explicit commands, mailbox queue cancellation, and isolated job notifications.
- [x] Add and run focused Router tests proving the default ordinary path has no Router claim, lifecycle plan, or execution policy.
- [x] Perform an independent ordinary/special-path classification review.
- [x] Commit B1 separately (`ba29aff6c5eb3808e52a3e4353a4ce96e1c64665`).

## Completed sprint: B2.1 — reply-authority scan and test baseline

- [x] Audit ordinary reply authority and classify Router, mailbox, notification,
  proactive, and Canary paths without modifying production logic.
- [x] Add B2.1 baseline tests for the real RespondStage path: unplanned result
  sends once, a COMMITTED Route Plan currently blocks delivery, duplicate result
  hashes are suppressed, and the Router command path remains separately terminal.
- [x] Run the B1 focused suite (42 passed) and B2.1 suite (4 passed); no runtime,
  Canary, live outbound, or remote push was used.
- [x] Complete independent pre-commit review (`ACCEPT_WITH_RISK`): B2.1 event
  double is a RespondStage baseline only, so B2.3 must use real Event/Adapter
  enforcement coverage.
- [x] Commit B2.1 separately; the exact SHA is reported with this verified slice.

## Current sprint: B2.2 — remove route lifecycle from ordinary respond path

- [x] Remove `RespondStage` ordinary-reply reads of Route Plan lifecycle and
  Route Execution Outcome.
- [x] Remove ordinary-path route delivery reservation, commit, route terminal,
  and `stop_event()` behavior.
- [x] Remove Route Plan influence on native segmentation decisions.
- [x] Verify COMMITTED and CONSUMED historical Plans both use one native send,
  with zero route reservation, commit, terminal, or stop operations.
- [x] Verify semantic metadata, duplicate-result protection, commands, mailbox,
  background notification, Canary, and native single-delivery protections.
- [x] Complete independent pre-commit review (`ACCEPT_WITH_RISK`).
- [x] Commit B2.2 separately; the exact SHA is reported with this verified slice.

## Current sprint: B2.4b-L3

- [x] Isolate ordinary RespondStage replies from response-bundle and outbound
  guard prerequisites without weakening special-path protections.
- [x] Verify real Event/Adapter boundary, direct-send denial, global-deny
  isolation, and SDK failure propagation.
- [x] Complete independent pre-commit review and commit this slice separately.
- [ ] B2.4 remains pending explicit approval; do not begin it automatically.

## B2.4b-L3 invocation-scoped marker repair

- [x] Confirm B2.4a mixed-action blocker and L3 authorization.
- [x] Change Adapter validation from action-level consume to active
  send-invocation validation.
- [x] Verify mixed Node/Plain and fresh independent invocation behavior.
- [x] Run B2.4a/B2.3/B2 regressions and B1 exact suite.
- [x] Complete mixed-chain, fresh-invocation, B2.4a, B2.3, B2, and B1 tests.
- [ ] Complete independent review and commit; stop after commit.

## B2.4a-L3 marker isolation repair

- [x] Confirm L3 authorization and clean B2.3 baseline.
- [x] Replace bool-only marker with owner-task/event-bound one-shot marker.
- [x] Add child-task, TaskGroup, concurrent, event-binding, and cleanup tests.
- [x] Run B2.4a, B2.1-B2.3, Gate B Lite, and B1 regressions.
- [ ] Complete independent review and commit; stop after commit.

## Explicitly out of scope for this round

- RespondStage, AstrMessageEvent, AgentRunner, ProviderManager, and FunctionToolManager changes.
- Runtime launch, external outbound, Canary, gray release, remote push, and runtime-data cleanup.

## B2.4l-L2 baseline governance proposal

- [x] Freeze `B1_LEGACY_42` as `UNVERIFIABLE` with provenance evidence.
- [x] Define contract-based `B1_STABLE_SUITE_V2` as `CANDIDATE_PENDING_REVIEW`.
- [x] Classify layered image as external integration with unavailable resource.
- [x] Define `GATE_B_LITE_V2` as `CANDIDATE_PENDING_REVIEW`.
- [x] Add exact-node manifest validation and execution helpers.
- [ ] Obtain independent review and human approval; do not activate V2 or enter B2.4k-B.

## B2.4e.1-L2 static inventory

- [x] Verify `realign/full-b` baseline and clean worktree.
- [x] Inventory core and plugin USER_VISIBLE outbound callsites.
- [x] Classify callsites and document ordinary/public call graphs.
- [x] Audit marker and checked-flag authority.
- [x] Define the B2.4e.2 protected endpoint and migration contract.
- [x] Define the B2.4e.2 acceptance test matrix.
- [x] Complete independent read-only review: NO-GO for production changes.
- [x] Commit the documentation-only inventory; stop and await B2.4e.2 approval.
