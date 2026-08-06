# Test Matrix

| Scope | Test evidence | Status |
| --- | --- | --- |
| B0 rollback tag resolves to baseline | `git rev-list -n 1 rollback/pre-full-b-4ef16e2` | PASS |
| B0 branch base | `git rev-parse HEAD` on `realign/full-b` | PASS |
| B0 tracked worktree | `git status --short --branch` | PASS at B0 entry |
| B1 ordinary text | Router does not send or terminate | PENDING |
| B1 external search | Writes search metadata only | PENDING |
| B1 capability query | Writes capability intent only | PENDING |
| B1 explicit command | Keeps command stop semantics | PENDING |
| B1 mailbox | Cancellation remains `QUEUE_CANCELLED` semantics | PENDING |
| B1 background notification | Special path remains present | PENDING |
| B1 aggregate | ordinary Router sends, terminals, and Provider calls are zero | PENDING |

No runtime launch, live outbound, or Canary is permitted for B0/B1 validation.

