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

No runtime launch, live outbound, or Canary is permitted for B0/B1 validation.
