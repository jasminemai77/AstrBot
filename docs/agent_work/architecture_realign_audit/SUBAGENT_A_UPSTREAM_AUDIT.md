# SUBAGENT_A_UPSTREAM_AUDIT

## Baseline

- `upstream_remote`: `origin` (`https://github.com/AstrBotDevs/AstrBot.git`)
- `fork_remote`: `fork` (`https://github.com/jasminemai77/AstrBot.git`)
- `current_branch`: `repair/iris-memory-root-reset`
- `current_head`: `6ad9b08e89974a44d60c3fcac0ec0fdd1820a647` (`feat: harden agent execution and runtime health`, 2026-07-24)
- `upstream_ref`: `origin/master` at `c6b2c65b048f5a1a33c4f388040e57e4e7d6401a` (`fix: preserve image formats in media handling`, 2026-06-26)
- `merge_base`: `c6b2c65b048f5a1a33c4f388040e57e4e7d6401a`
- `ahead_of_origin_master`: 3 commits
- `nearest_tag`: `v4.26.1-4-g6ad9b08e8`
- `baseline_confidence`: HIGH for repository ancestry; MEDIUM for semantic version because HEAD is an untagged post-v4.26.1 fork change.

The working tree is heavily modified and contains staged deletions, tracked edits, and many untracked files. These are treated as current-work evidence only; no claim is made that they belong to a single clean commit.

## Native authority map (origin/master)

| Responsibility | Native owner / evidence | Contract boundary |
|---|---|---|
| Plugin lifecycle | `astrbot/core/star/star_manager.py:177` `PluginManager` | Discovers, loads, reloads, enables/disables plugin stars; plugin registry and handlers remain authoritative. |
| Tool registration and lookup | `astrbot/core/provider/func_tool_manager.py:287` `FunctionToolManager`; `add_func` line 363, `get_func` line 397 | Owns LLM/MCP/plugin function-tool collection, duplicate-name resolution (reverse order, active tool preferred), and builtin-tool lookup. |
| Provider registration/selection | `astrbot/core/provider/manager.py:31` `ProviderManager`; `set_provider` line 143, `get_using_provider` line 213, `initialize` line 277 | Loads configured providers, stores instances in `inst_map`, and resolves per-session (`umo`) or configured default provider. |
| Event ingress/lifecycle | `astrbot/core/platform/astr_message_event.py:35` `AstrMessageEvent` | Event owns result, stop flag, session identity, send/send_streaming platform contract, and cleanup metadata. |
| Pipeline scheduling | `astrbot/core/pipeline/scheduler.py:17` `PipelineScheduler` | Registers/sorts stages, invokes `stage.process`, propagates `event.is_stopped()`, and performs final cleanup/unregister. |
| Agent execution | `astrbot/core/pipeline/process_stage/method/agent_request.py:13` `AgentRequestSubStage`; `astrbot/core/astr_agent_run_util.py:116` `run_agent` | Pipeline chooses local/third-party runner; `run_agent` drives runner steps, tool-call results, streaming, abort, max-step handling, and writes `MessageEventResult` to event. |
| Response/presentation | `astrbot/core/pipeline/respond/stage.py:19` `RespondStage` | Reads `event.get_result()`, filters empty chains, handles streaming/segmentation/path mapping, then calls native `event.send(...)`. |
| Delivery sender | `AstrMessageEvent.send` at `astrbot/core/platform/astr_message_event.py:474`, overridden by platform adapters | Native sender is the platform event/adapter contract; no separate delivery ledger/terminal authority exists in baseline. |

## Canonical native execution chains

1. **Ordinary text / agent request**: platform adapter creates `AstrMessageEvent` -> `PipelineScheduler.execute` -> ordered stages -> `AgentRequestSubStage.process` -> local `InternalAgentSubStage` or configured third-party runner -> `run_agent` drives `AgentRunner.step()` and tool calls -> event result set -> `RespondStage.process` -> `AstrMessageEvent.send`/platform adapter.
2. **Tool calling**: provider request receives a `ToolSet`/function-tool manager view; `FunctionToolManager.get_func` resolves the callable; runner emits tool-call events; `run_agent` records/optionally displays tool status and consumes tool result; execution continues until runner done or max-step guard.
3. **Provider selection**: `ProviderManager.get_using_provider(type, umo)` first checks per-session preference (`sp`), then configured default provider ID, then first loaded provider fallback. This is the native provider authority; selection is not a pipeline route-plan concern.
4. **Plugin handlers**: `PluginManager` loads stars into native registries (`star_registry`, handler registry); handlers participate in pipeline/event hooks. Plugins may call `event.send`, but sender semantics remain owned by `AstrMessageEvent` and platform adapter.
5. **Reply delivery**: `RespondStage` is the native result-to-send stage. Streaming results call `event.send_streaming`; non-streaming chains call `event.send`; `PipelineScheduler` performs final cleanup and unregister.

## Realignment implications

- Native baseline has one event lifecycle, one pipeline scheduler, one agent runner path selected by `AgentRequestSubStage`, one provider manager, and one result/presentation/send boundary.
- Any custom `Semantic Router`, `RouteExecutionPlan`, mandatory tool runtime, provider lock, delivery ledger, terminal guard, or `ResponseBundle` that decides execution or delivery is outside the native authority map and should be classified as E3/E4 until proven adapter-only.
- A custom capability index or intent frame can remain compatible when read-only/advisory and fed into native stage/runner APIs; it becomes an authority replacement when it bypasses `PipelineScheduler`, `ProviderManager`, `FunctionToolManager`, `AgentRunner`, or `RespondStage`.
- Native `run_agent` itself may send tool status/direct results during execution, while `RespondStage` sends final event results. A custom delivery ledger must therefore account for these two native send sites or risks duplicate suppression/duplicate delivery semantics.

## Limitations

- No clean upstream clone distinct from this working tree was required: `origin/master` is available and merge-base is exact.
- Runtime logs/canary evidence were not inspected in this upstream-only audit.
- Current branch contains extensive uncommitted/untracked changes; file-level ownership of those changes is delegated to SubAgent B.

status=PASS
