# Full-B Realignment TODO

This is the sole current execution-state source for the Full-B realignment.
Historical TODOs under `unified_semantic_routing_overhaul/` and
`architecture_realign_audit/` are evidence only.

## Current sprint: B0 — baseline, rollback, and state source

- [x] Verify baseline branch and clean tracked worktree.
- [x] Verify `rollback/pre-full-b-4ef16e2` resolves to
  `4ef16e28650425d7ae78d9ec59a2ed2f181a8b99`.
- [x] Verify `realign/full-b` starts at the approved baseline.
- [x] Establish this state directory and sanitized runtime manifest.
- [ ] Commit the B0 documentation-only baseline.

## Next sprint: B1 — Router ordinary-path authority removal

- [ ] Define default-off takeover, direct-send, and native-search-claim flags.
- [ ] Make ordinary Router handling metadata-only.
- [ ] Preserve explicit commands, mailbox queue cancellation, and isolated job notifications.
- [ ] Add and run focused Router tests proving zero ordinary send, terminal, and Provider calls.
- [ ] Perform an independent ordinary/special-path classification review.
- [ ] Update this state source and commit B1 separately.

## Explicitly out of scope for this round

- RespondStage, AstrMessageEvent, AgentRunner, ProviderManager, and FunctionToolManager changes.
- Runtime launch, external outbound, Canary, gray release, remote push, and runtime-data cleanup.

