# SUBAGENT_B_CHANGE_INVENTORY

READ_ONLY inventory derived from `git status`, `git diff --stat origin/master...HEAD`, current diff, history, symbol search, and tests.

- `files_changed`: 86 files in `origin/master...HEAD`; current worktree additionally contains many untracked modules/tests and staged temporary database deletions.
- `core_files_changed`: 35 files in the committed comparison; current unstaged diff touches 31 `astrbot/core/*` paths.
- `plugin_files_changed`: 0 under `data/plugins/*` in the committed comparison; plugin behavior is nevertheless coupled through core registries and runtime artifacts.
- `E0_config_only`: provider/canary/runtime configuration and startup scripts (`pyproject.toml`, `start_astrbot.*`, config additions).
- `E1_plugin_extension`: capability index, extension points, presentation adapters, memory/tool registrations, native-search trace, and plugin-facing contracts.
- `E2_core_adapter`: model gateway, modality handling, logging, provider-source adapters, platform adapter guards, and observability.
- `E3_core_control_override`: semantic state/planning, required tool dispatcher, provider lock/fallback policy, runner enforcement, deterministic memory branch, supervisor/watchdog.
- `E4_runtime_authority_replacement`: route execution plan lifecycle, terminal/stream delivery ledgers, claim/completion guards, response bundle concepts, controlled outbound sender, canary runtime path, and event-terminal coordination.

## High-conflict modules

`astrbot/core/agent/route_execution_plan.py`, `required_tool_dispatcher.py`, `terminal_delivery.py`, `stream_delivery.py`, `runners/tool_loop_agent_runner.py`, `astrbot/core/pipeline/respond/stage.py`, `astrbot/core/platform/astr_message_event.py`, `astrbot/core/provider/manager.py`, `func_tool_manager.py`, and `astrbot/core/astr_main_agent.py`.

## Evidence

- The prior overhaul TODO is not complete: G1-08, G1-12, G2-06, G2-07, and all runtime-canary gates remain blocked or unchecked.
- Focused tests and compile/ruff artifacts report passes for isolated contracts, but `artifacts/qq-canary/2bc600bbfc964f22a28348075786c990/result.json` reports `status=REPAIR_REQUIRED`, first failure `NATIVE_SEARCH_NOT_INTERCEPTED`, secondary `UNBOUND_OUTBOUND` and `REPLY_TIMEOUT`.
- Runtime logs show both `route_kind=LEGACY` provider calls and semantic-router interception, plus repeated `DENIED_UNBOUND_USER_VISIBLE_OUTBOUND`, demonstrating active legacy/shadow paths and delivery-boundary disagreement.

## Structured result

`E0_count=1`, `E1_count=8`, `E2_count=10`, `E3_count=12`, `E4_count=10` (counts are module-level, overlapping classification allowed); `high_conflict_modules` as above; `inventory_complete=PASS`; `status=PASS`.
