# Authority Map

## Target authority for ordinary requests

```text
Platform Adapter → AstrMessageEvent → PipelineScheduler → Semantic Metadata Stage
→ AgentRequestSubStage → AstrMainAgent / AgentRunner
→ FunctionToolManager / FunctionToolExecutor → event.result
→ Result Decorators → RespondStage → AstrMessageEvent.send → Platform Adapter
```

| Concern | Target authority | Router role |
| --- | --- | --- |
| Intent and risk | Semantic metadata stage | Produce metadata |
| Provider choice and fallback | AgentRunner / ProviderManager | Preferred tier/provider metadata only |
| Tool execution | FunctionToolManager / FunctionToolExecutor | Capability candidates only |
| Result | `event.result` | No ordinary result delivery |
| Visible reply | RespondStage | No ordinary `event.send()` |
| Ordinary terminality | Native pipeline/event lifecycle | No ordinary `stop_event()` |

## B0 observed deviation

The current Router has ordinary-path claim, Provider, tool-dispatch, delivery, and
terminal behavior. B1 removes its ordinary execution authority; later sprints restore
the native result, response, Provider, tool, and route-metadata authority chain.

## B1 exceptions to preserve temporarily

- Explicit command handlers keep command-specific completion semantics.
- Mailbox replacement/merge may classify an item as `QUEUE_CANCELLED`.
- Background job notifications remain isolated special behavior; they are not ordinary replies.

## B2 ordinary reply authority

```text
event.result
  → RespondStage._send_terminal_chain
  → response-bundle claim                       [B2.3 isolation]
  → AstrMessageEvent.send / adapter guard       [B2.3 isolation]
```

| Concern | Current B2.1 observation | Planned handling |
| --- | --- | --- |
| Route Plan lifecycle | B2.2 removes every RespondStage lifecycle read | Route Plan remains upstream/B3 metadata and execution-policy work, not reply authority |
| Bundle and unbound-outbound guard | Normal reply remains bound to response-bundle/adapter enforcement | B2.3 isolates ordinary replies without disabling special-path protection |
| Command terminality | Router commands call `stop_event()` before yielding their own result | Preserve as a special command path |
| Mailbox cancellation | Coalescing/superseding may stop old queued events | Preserve as queue cancellation, not ordinary reply authority |
| Background/proactive/Canary | Separate direct notification, proactive capability, and Canary restrictions remain | Preserve; do not use ordinary-reply changes to broaden them |

B2.2 also removes Route Plan control over native segmented-reply decisions and
removes RespondStage route reservation, commit, terminal writes, and ordinary
`stop_event()` calls. `ToolLoopAgentRunner` still reads Route Plans for its
upstream execution policy; that prohibited area is unchanged and remains B3
follow-up work.
