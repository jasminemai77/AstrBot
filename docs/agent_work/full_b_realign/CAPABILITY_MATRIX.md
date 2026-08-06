# Capability Matrix

| Capability | Current state | B1 intention | Target owner |
| --- | --- | --- | --- |
| Canonical intent classification | AVAILABLE | Preserve as metadata | Router metadata stage |
| Scope, negation, mixed intent | AVAILABLE | Preserve as metadata | Router metadata stage |
| Capability candidates | AVAILABLE | Preserve as metadata | Router metadata stage |
| Search requirement/veto | AVAILABLE | Preserve metadata; no claim | Router metadata stage |
| Tier/provider preference | AVAILABLE | Preserve as non-binding metadata | Router metadata stage |
| Ordinary Provider execution | Router overlap present | Disable Router execution | AgentRunner / ProviderManager |
| Ordinary tool dispatch | Router overlap present | Disable Router dispatch | FunctionToolManager |
| Ordinary visible delivery | Router overlap present | Disable Router direct send | RespondStage |
| Ordinary event terminality | Router overlap present | Disable Router terminality | Native pipeline/event lifecycle |
| Explicit commands | AVAILABLE | Preserve | Command handler |
| Mailbox cancellation | AVAILABLE | Preserve and classify | Mailbox |
| Background notifications | AVAILABLE | Preserve as isolated special path | Future NotificationService |
| Native Search reattachment | DECLARED | Metadata only in B1 | B7 Provider/Runner work |
| Citation and Reply Card | DECLARED | No B1 change | B8 decorators |
| Memory, MCP, Skills | AVAILABLE | No B1 change | B9 native tool/context work |

State terms: `DECLARED`, `REGISTERED`, `AVAILABLE`, `FOCUSED_TESTED`,
`INTEGRATION_TESTED`, `GRAY_VERIFIED`, `PRODUCTION_READY`.

