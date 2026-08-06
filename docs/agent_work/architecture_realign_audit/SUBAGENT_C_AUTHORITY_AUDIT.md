# SUBAGENT_C_AUTHORITY_AUDIT

READ_ONLY audit; no production code, tests, configuration, or runtime state changed.

## Evidence

- `astrbot/core/star/star_manager.py:177` — `PluginManager` owns plugin discovery/reload.
- `astrbot/core/provider/func_tool_manager.py:411` — `FunctionToolManager` owns tool registry; line 394 keeps legacy `run` compatibility.
- `astrbot/core/provider/manager.py:31` — `ProviderManager` owns provider instances/configuration/hooks.
- `astrbot/core/pipeline/scheduler.py:17` — ordered pipeline and native event stop checks.
- `astrbot/core/agent/runners/tool_loop_agent_runner.py:171` — model/tool loop and provider fallback.
- `astrbot/core/agent/route_execution_plan.py:49,191,225,272` — immutable route plan, commit/consume lifecycle, `CanonicalIntentFrame`.
- `astrbot/core/agent/required_tool_dispatcher.py:66,149` — mandatory capability dispatch, terminal failure/no fallback.
- `astrbot/core/platform/astr_message_event.py:962,1126` — native result mutation and platform `send`.
- `astrbot/core/pipeline/respond/stage.py:38` — result-to-message response stage.
- `astrbot/core/star/presentation.py:41,96` — `PresentationResult` and legacy adapter.
- `astrbot/core/agent/terminal_delivery.py:235,258` — SHADOW in-memory delivery ledger; no real outbound I/O.
- `astrbot/core/agent/layered_memory.py:58` and runner `:288` — custom memory store plus deterministic memory executor.

## Authority map

| Boundary | native_owner | current_owner | secondary_owner | overlap | runtime winner | evidence / risk |
|---|---|---|---|---|---|---|
| plugin_lifecycle | PluginManager/star registry | PluginManager + reload watcher | plugin hooks | LOW | PluginManager | Native lifecycle remains authoritative; reload can re-enter registration. |
| tool_registration | FunctionToolManager | FunctionToolManager + MCP/plugin/memory reconciliation | decorators/MCP runtime | MEDIUM | FunctionToolManager registry | Generations and memory-collision reconciliation; duplicate/shadow tools possible. |
| tool_execution | native function executor/ToolGateway | ToolLoopAgentRunner + RequiredToolDispatcher + ToolGateway | direct event.send notifications | HIGH | Runner for model tools; dispatcher for committed capability routes | Two dispatch paths; required dispatcher fail-closed while generic loop still handles tools. |
| provider_registration | ProviderManager | ProviderManager + source registry/hooks | plugin provider classes | MEDIUM | ProviderManager.inst_map | Hooks/rebuild generations add coupling but do not replace owner. |
| provider_selection | native session/current provider | astr_main_agent policy + runner fallback list | `_iter_llm_responses_with_fallback` | HIGH | Policy-selected provider, then runner fallback unless locked | Two decision points; lock validation only covers committed plans. |
| semantic_intent | native request parsing | CanonicalIntentFrame/route-plan producer | prompt interpretation/memory classifier | MEDIUM-HIGH | Route-plan producer when extras exist; otherwise native path | `CanonicalIntentFrame` exists but no standalone SemanticRouter class found; optional/shadow semantics. |
| agent_execution | ToolLoopAgentRunner | same runner + route validation + deterministic memory | third-party agent sub-stages | HIGH | ToolLoopAgentRunner | Deterministic memory and generic loop coexist; sub-stages can also set result. |
| reply_result | AstrMessageEvent.set_result/MessageEventResult | agent utilities + pipeline stages | plugins/third-party stages | HIGH | Last writer before RespondStage | Multiple result writers, no immutable single-writer guard. |
| presentation | RespondStage/message chain | PresentationResult/LegacyResultAdapter | legacy event mutation | MEDIUM | RespondStage | Adapter detects return-vs-mutation conflicts, but legacy mutation remains active. |
| bundle_creation | MessageEventResult/MessageChain | no runtime ResponseBundle owner found | controlled-failure/presentation adapters | MEDIUM | MessageEventResult chain assembly | `ResponseBundle` symbol absent; conceptual rather than single authority. |
| delivery_commit | native platform event.send | SHADOW TerminalDeliveryLedger/claim guard | stream ledger/platform adapters | HIGH | Native AstrMessageEvent.send | SHADOW ledger does not send; UNKNOWN without adapter cannot commit delivery. |
| event_terminal | AstrMessageEvent.stop_event + PipelineScheduler | route-plan CONSUMED/terminate + claim statuses | RespondStage completion | CRITICAL | Native event stop semantics | Event, route, and delivery completion are separate state machines. |
| fallback | native configured provider fallback | route fallback policy + required-tool fail-closed + native-search callback | tool compatibility fallbacks | CRITICAL | Runner/provider fallback for LLM; dispatcher fail-closed for capability | Multiple fallback authorities with incompatible terminal rules. |
| memory_write | registered memory tools via FunctionToolManager/ToolGateway | deterministic memory branch + LayeredMemoryStore | generic model loop/workflow coordinator | HIGH | Deterministic branch when event extras require it; otherwise ToolGateway | Two side-effecting write origins and collision handling. |

## State-machine overlap

Five state machines are active: (1) native event/pipeline stop, (2) route plan CREATED→COMMITTED→CONSUMED, (3) agent runner retries/fallback/tool turns, (4) SHADOW terminal/stream delivery receipts, and (5) claim guard allow/fallback/deny. The most dangerous overlap is event-terminal versus delivery-terminal: SHADOW `execute_terminal_delivery` can return `UNKNOWN` and never performs adapter I/O, while native `event.send` remains the actual send path. Route `CONSUMED` only admits a planned call; it does not mean delivery completed.

## Risk scoring

Approximate requested 1..5 dimensions (authority overlap + state coupling + upstream churn + runtime blast radius + test deficit):

- `event_terminal`: 5+5+4+5+4 = **23/25 CRITICAL**.
- `fallback`: 5+5+4+5+4 = **23/25 CRITICAL**.
- `delivery_commit`: 4+5+4+5+4 = **22/25 CRITICAL**.
- `tool_execution` / `provider_selection`: ~19–20/25 HIGH→CRITICAL.
- `memory_write`: ~18/25 HIGH.

## Structured result

single_authority_contracts=5
overlapping_authorities=11
critical_overlaps=event_terminal,fallback,delivery_commit,tool_execution,provider_selection
state_machines=5
state_machine_overlaps=event_vs_route_terminal,route_vs_delivery_completion,runner_vs_required_tool_dispatch,provider_fallback_vs_route_lock,deterministic_memory_vs_generic_tool_loop
highest_risk_boundary=event_terminal
status=PASS
