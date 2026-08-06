# Rollback

## Reference

- Tag: `rollback/pre-full-b-4ef16e2`
- Resolves to: `4ef16e28650425d7ae78d9ec59a2ed2f181a8b99`
- Implementation branch: `realign/full-b`

## Sprint rollback procedure

1. Disable the current sprint's explicit feature flag.
2. Stop any authorized rollout expansion and retain necessary non-secret trace evidence.
3. Revert the independent short commit for the active sprint.
4. Return to the last verified point; if necessary, use the rollback tag.
5. Do not restore a legacy Router state-machine bridge as a workaround.

## Automatic stop conditions

- More than one visible send or more than one event terminal for an ordinary request.
- Ordinary Router `event.send()`, `stop_event()`, direct Provider call, or tool bypass.
- Normal reply outbound denial, unavailable native response delivery, or loss of a fallback result.

No rollback action may delete runtime evidence or clean ignored runtime data.

