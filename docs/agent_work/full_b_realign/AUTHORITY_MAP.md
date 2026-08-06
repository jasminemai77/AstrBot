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
  → AstrMessageEvent.send / Platform Adapter
```

| Concern | Current B2.1 observation | Planned handling |
| --- | --- | --- |
| Route Plan lifecycle | B2.2 removes every RespondStage lifecycle read | Route Plan remains upstream/B3 metadata and execution-policy work, not reply authority |
| Bundle and unbound-outbound guard | Ordinary reply uses a private RespondStage owner-task/event-bound invocation marker; controlled paths remain bound | B2.4b keeps all actions in one logical send authorized without weakening special-path protection |
| Command terminality | Router commands call `stop_event()` before yielding their own result | Preserve as a special command path |
| Mailbox cancellation | Coalescing/superseding may stop old queued events | Preserve as queue cancellation, not ordinary reply authority |
| Background/proactive/Canary | Separate direct notification, proactive capability, and Canary restrictions remain | Preserve; do not use ordinary-reply changes to broaden them |

B2.2 also removes Route Plan control over native segmented-reply decisions and
removes RespondStage route reservation, commit, terminal writes, and ordinary
`stop_event()` calls. `ToolLoopAgentRunner` still reads Route Plans for its
upstream execution policy; that prohibited area is unchanged and remains B3
follow-up work.

## B2.4e.1 static boundary contract

The complete outbound callsite inventory is recorded in
`OUTBOUND_CALLSITE_INVENTORY.md`. The current implementation remains NO-GO for
the L3 split: RespondStage still enters public `event.send()`, the ordinary
marker still participates in USER_VISIBLE authorization, and
`_global_outbound_action_checked` still bypasses nested transport checks. These
items are migration targets only; this L2 slice did not change production
authority.
# B2.4g2c sender compatibility

Pipeline reply sender modes are selected during Scheduler assembly:

- `aiocqhttp` uses `INTERNAL` and its adapter-owned raw sender.
- Explicitly listed non-aiocqhttp adapters use `LEGACY_COMPATIBILITY`, which
  delegates to their existing public `event.send()` path.
- Unknown adapter names fail during Scheduler construction; missing senders are
  never inferred from runtime send failures.

Legacy compatibility is temporary migration scaffolding, not a raw transport
authority and not a fallback for aiocqhttp.
