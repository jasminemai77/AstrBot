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
- [x] Commit B1 separately (`e5316d40e`).

## Next sprint: B2 — native response and event authority

- [ ] Restore the ordinary `event.result → RespondStage → event.send` path without Router lifecycle dependencies.

## Explicitly out of scope for this round

- RespondStage, AstrMessageEvent, AgentRunner, ProviderManager, and FunctionToolManager changes.
- Runtime launch, external outbound, Canary, gray release, remote push, and runtime-data cleanup.
