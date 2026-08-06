# B2.4g2b Outbound Callsite Inventory

Current g2b status: explicit ActionClass classification is implemented at the
global OneBot boundary. Production UNKNOWN actions fail closed even when the
global deny switch is disabled. Public Event/API and callback paths remain
controlled; Pipeline replies use the adapter-private raw sender. OneBot
responses are validated for a consistent `status`/`retcode` envelope before
success accounting. The historical callsite entries below are retained as
lineage evidence; P-01/P-02 are now implemented through ReplyDispatcher.

Status: static inventory only. No production behavior was changed in B2.4e.1.

Baseline: `realign/full-b` at `7b9d757720ecac90f92da030bd9a3a812ee5466a`.

## Authority classes

| Class | Meaning | Future entry point |
|---|---|---|
| `ORDINARY_PIPELINE_RESULT` | Current inbound event result emitted by RespondStage | Protected `_send_pipeline_response()` |
| `CONTROLLED_DIRECT_OUTBOUND` | Plugin, callback, proactive, cross-user, tool, or direct send | Public `event.send()` / controlled sender + global guard |
| `SYSTEM_NOTIFICATION` | Canary, background completion, explicit system notice | Explicit system scope + controlled guard |
| `TRANSPORT_INTERNAL` | Adapter conversion and SDK dispatch implementation | Adapter-private transport only |
| `NON_USER_VISIBLE` | Query/status/action without user-visible delivery | Guarded query path |
| `UNKNOWN` | Cannot prove target, caller, or safe semantic | Must fail closed; inventory is incomplete if any remain |

## Core pipeline and aiocqhttp callsites

| ID | Location | Call | Current class | Current risk | B2.4e.2 migration |
|---|---|---|---|---|---|
| P-01 | `astrbot/core/pipeline/respond/stage.py:193-194` | `event.send(chain)` inside `ordinary_native_reply_outbound_scope` | `ORDINARY_PIPELINE_RESULT` | Public API and marker-based authority are shared with callbacks | Call `_send_pipeline_response(chain)` |
| P-02 | `astrbot/core/pipeline/respond/stage.py:408` | `event.send_streaming(...)` | `ORDINARY_PIPELINE_RESULT` | Streaming/fallback re-enters public `send()` | Add internal streaming pipeline endpoint |
| P-03 | `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_message_event.py:93-127` | `_dispatch_send` → `bot.send_group_msg/private_msg/send` | `TRANSPORT_INTERNAL` | Shared by ordinary and public paths | Accept only an internal caller or controlled wrapper |
| P-04 | `.../aiocqhttp_message_event.py:129-183` | `send_message`; Plain/Image/Record/Video/File branches | `TRANSPORT_INTERNAL` | Shared conversion/authority boundary | Reuse conversion, split authority before dispatch |
| P-05 | `.../aiocqhttp_message_event.py:170-177` | `bot.call_action(send_group_forward_msg/send_private_forward_msg)` | `TRANSPORT_INTERNAL` | Node/Nodes bypass has no static ordinary/public split | Route through internal pipeline dispatcher only for P-01/P-02 |
| P-06 | `.../aiocqhttp_message_event.py:186-215` | public `AiocqhttpMessageEvent.send` | `CONTROLLED_DIRECT_OUTBOUND` | Currently reaches P-04 and can inherit marker/audit context | Keep public and guarded; never call internal endpoint |
| P-07 | `.../aiocqhttp_message_event.py:219-253` | `send_streaming`, `process_buffer`, `self.send` | `CONTROLLED_DIRECT_OUTBOUND` | Public streaming shares ordinary transport | Keep public controlled streaming; add separate pipeline streaming path |
| P-08 | `.../aiocqhttp_platform_adapter.py:543-550` | `send_by_session` → `send_message(event=None)` | `CONTROLLED_DIRECT_OUTBOUND` | Proactive/cross-user shares P-04 | Remain public controlled |
| P-09 | `.../aiocqhttp_platform_adapter.py:514-521` | Gate B fixed `send_group_msg/private_msg` | `SYSTEM_NOTIFICATION` | Must not become ordinary | Preserve explicit system scope |
| P-10 | `.../aiocqhttp_platform_adapter.py:660` | `self._bot.send(event, err)` | `CONTROLLED_DIRECT_OUTBOUND` | User-visible error reply remains on public guarded bot API | Keep controlled; never route through Pipeline raw sender |
| P-11 | `.../aiocqhttp_platform_adapter.py:696-704,734-735,779-790` | `bot.call_action(get_*/member/info)` | `NON_USER_VISIBLE` | Generic API surface can accept arbitrary action names | Query-only classification; deny visible sends |
| P-12 | `.../aiocqhttp_message_event.py:267-273` | `get_group_info/get_group_member_list` | `NON_USER_VISIBLE` | Adapter query | Remain internal query path |
| P-13 | `.../aiocqhttp_platform_adapter.py:261-277` | WSR/HTTP `call_action` wrappers | `TRANSPORT_INTERNAL` | `_global_outbound_action_checked` can bypass nested checks | Remove authority from checked flag |
| P-14 | `.../aiocqhttp_platform_adapter.py:94-131` | Reverse websocket `guarded_send` | `TRANSPORT_INTERNAL` | Same checked-flag bypass | Keep final transport only; no business authority |

## Other core public send callsites

| Location family | Classification | Migration contract |
|---|---|---|
| `astrbot/core/astr_agent_run_util.py:225,232,244,269,281,339,567` | `CONTROLLED_DIRECT_OUTBOUND` | Remain public/controlled; never internal pipeline |
| `astrbot/core/astr_agent_tool_exec.py:261` | `CONTROLLED_DIRECT_OUTBOUND` | Remain controlled tool notification |
| `astrbot/core/pipeline/process_stage/method/agent_sub_stages/internal.py:160,431` | `CONTROLLED_DIRECT_OUTBOUND` | Keep public guarded error/fallback semantics |
| `astrbot/core/pipeline/waking_check/stage.py:188,202` | `CONTROLLED_DIRECT_OUTBOUND` | Keep command/control reply and stop semantics |
| `astrbot/core/cron/events.py:59-64` | `SYSTEM_NOTIFICATION` / controlled proactive | Use explicit notification or controlled sender |
| `astrbot/core/star/register/star_handler.py:413` | `CONTROLLED_DIRECT_OUTBOUND` | Keep public controlled status notification |
| `astrbot/core/tools/message_tools.py:320` | `CONTROLLED_DIRECT_OUTBOUND` | `SendMessageToUserTool` must not enter pipeline endpoint |
| `astrbot/core/star/context.py:517-546` | `CONTROLLED_DIRECT_OUTBOUND` | Keep `send_by_session` controlled |
| `astrbot/core/platform/controlled_outbound_sender.py:360` | `CONTROLLED_DIRECT_OUTBOUND` | Canonical controlled sender |
| `astrbot/core/platform/frozen_canary_sender.py` | `SYSTEM_NOTIFICATION` | Preserve Canary scope and restrictions |
| `astrbot/core/utils/quoted_message/onebot_client.py:19-61` | `NON_USER_VISIBLE` query only | Reject `send_*`/visible actions; generic action remains an inventory hazard |

## Plugins and scripts

`data/plugins/**` contains many public `event.send()` calls and dynamic
`client.call_action(...)` calls. They are plugin-controlled and therefore
`CONTROLLED_DIRECT_OUTBOUND` unless they are provably query-only. Notable
USER_VISIBLE dynamic actions include `send_group_msg`, `send_private_msg`,
`send_group_forward_msg`, `send_private_forward_msg`, `send_flash_msg`,
`send_online_file`, and `send_online_folder` in
`data/plugins/astrbot_plugin_qzone_tools/main.py`.

No plugin callsite may be migrated to the pipeline endpoint. The public guard
must remain the only authority for these calls. Generic `call_action(action, ...)`
with an unknown action is an `UNKNOWN` hazard and must be fail-closed in the
future guard implementation.

## Authority and marker audit

- `ordinary_native_reply_outbound_scope` is defined in
  `astrbot/core/platform/astr_message_event.py:86-195`; it sets/resets a
  task-local marker and validates owner Task/event hash at adapter boundaries.
- The marker currently participates in USER_VISIBLE allow decisions; this is
  scheduled for removal from final authorization after the internal endpoint
  exists. It may remain temporarily for trace/diagnostics only.
- `_global_outbound_action_checked` is defined and read in
  `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py:50,
  94, 347, 401, 424`; it currently short-circuits nested transport/websocket
  enforcement and therefore has authority. B2.4e.2 must remove that authority.
- No capability registry, permit state machine, Route Plan, response bundle,
  or other global authority is proposed by this inventory.

## Future static split

```text
RespondStage
  -> event._send_pipeline_response(chain)
  -> adapter internal pipeline reply implementation
  -> shared conversion (Plain/File/Node/Nodes/mixed)
  -> adapter transport

Plugin/callback/direct/proactive/background/Canary
  -> event.send(...) or controlled sender
  -> global outbound guard
  -> adapter transport
```

The shared conversion code may be reused; authority entry points may not be
shared. Production UNKNOWN is zero for the audited aiocqhttp public Action boundary; future unlisted dynamic Actions remain fail-closed.

## B2.4e.2 test contract

The next slice must prove: ordinary Plain and all mixed-chain variants use the
internal endpoint; public `event.send()` remains guarded; same-task callback,
child Task, TaskGroup, stale marker, and checked-flag cases cannot enter the
internal endpoint; proactive/background/Canary remain controlled; denied sends
do not reach raw transport; failures are propagated; and no private internal
state reaches OneBot payloads.
