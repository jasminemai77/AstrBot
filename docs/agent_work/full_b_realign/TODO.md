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

## Current sprint: B2.1 — reply-authority scan and test baseline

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

## Awaiting human approval: B2.2

- [ ] Remove `RespondStage` ordinary-reply dependence on Route Plan lifecycle.
- [ ] Do not begin B2.2 until B2.1 is reviewed and explicitly approved.

## Explicitly out of scope for this round

- RespondStage, AstrMessageEvent, AgentRunner, ProviderManager, and FunctionToolManager changes.
- Runtime launch, external outbound, Canary, gray release, remote push, and runtime-data cleanup.
