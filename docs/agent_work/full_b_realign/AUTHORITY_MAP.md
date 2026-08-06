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

