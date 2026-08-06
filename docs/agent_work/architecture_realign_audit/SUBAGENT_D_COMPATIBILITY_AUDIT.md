# SUBAGENT_D_COMPATIBILITY_AUDIT

READ_ONLY execution and plugin compatibility audit.

## Path findings

| Path | Native path | Current path | Classification |
|---|---|---|---|
| Ordinary text | PipelineScheduler → AgentRequestSubStage → run_agent → RespondStage → event.send | semantic policy may annotate runner/provider and delivery guards | COMPATIBLE_WITH_ADAPTER; provider logs show active legacy path |
| Deep text | same native runner with configured provider | model-tier policy/route metadata influences provider | COMPATIBLE_WITH_ADAPTER, upgrade-sensitive |
| Capability list/search/explain | FunctionToolManager/MCP tools | capability index + semantic router + required dispatcher | BEHAVIOR_CHANGED; dispatcher can become second execution path |
| Native search | provider-native Gemini/OpenAI source | semantic interception + native-search executor + canary route | POTENTIALLY_BROKEN; canary first failure `NATIVE_SEARCH_NOT_INTERCEPTED` |
| Generic agent tool calling | ToolLoopAgentRunner + FunctionToolManager | RequiredToolDispatcher/ToolGateway/authorization overlays | BEHAVIOR_CHANGED; duplicate dispatch authority risk |
| Multimodal | native provider modality handling + runner | modality changes and presentation/canary adapters | UNVERIFIED; legacy multimodal risk MEDIUM |
| Memory tool | registered FunctionToolManager tool | deterministic memory branch + layered store + generic loop | BEHAVIOR_CHANGED; two write origins |
| Reply card | RespondStage/message chain | PresentationResult/reply-card renderer/ResponseBundle concepts | POTENTIALLY_BROKEN; outbound binding failures observed |
| Controlled failure | native runner/result error handling | required dispatcher and controlled-failure presentation | COMPATIBLE_WITH_ADAPTER if advisory; otherwise changed terminal semantics |
| Duplicate delivery | native event.send lifecycle | terminal/stream ledgers and outbound guards | POTENTIALLY_BROKEN; `DENIED_UNBOUND_USER_VISIBLE_OUTBOUND` observed |

## Plugin contracts reviewed

Direct `event.send`, returned `event.result`, LLM tool registration, ProviderManager/source registration, background jobs, renderers, MCP tools, and command handlers. Native registration remains present, but plugins that directly send or mutate event results can bypass custom bundle/ledger assumptions.

## Runtime evidence

`artifacts/qq-canary/2bc600bbfc964f22a28348075786c990/report.md` reports `REPAIR_REQUIRED`; `result.json` records first failure `NATIVE_SEARCH_NOT_INTERCEPTED`, secondary `UNBOUND_OUTBOUND`, and `REPLY_TIMEOUT`. Logs contain both `route_kind=LEGACY` and semantic-router decisions, proving legacy and shadow paths remain active.

`execution_paths_reviewed=12`; `legacy_paths_active=2` (native provider/RespondStage plus legacy route logs); `shadow_paths_with_side_effects=3` (route plan, delivery ledger, claim/terminal guards); `plugin_contracts_reviewed=8`; `potentially_broken_contracts=reply-card direct send, direct event.send, native-search interception, required-tool exit`; `legacy_multimodal_risk=MEDIUM`; `status=PASS`.
