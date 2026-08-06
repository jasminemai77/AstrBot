# Current State

## Baseline

| Item | Value |
| --- | --- |
| Implementation branch | `realign/full-b` |
| Baseline commit | `4ef16e28650425d7ae78d9ec59a2ed2f181a8b99` |
| Rollback tag | `rollback/pre-full-b-4ef16e2` |
| Working tree at B0 entry | Clean (tracked files) |
| Current implementation state | B1 committed independently as `e5316d40e` |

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
