# AstrBot Semantic Router

语义路由插件：把普通自然语言识别成“需要调用某个插件功能”的意图，并统一交给 AstrBot Tool Manager、权限执行器和审计链。

当前支持音乐和一组登记过的安全插件能力：

- “小铃放一首晴天”
- “想听稻香”
- “帮我播放夜曲”
- “来一首周杰伦 七里香”

自然语言调用不会再绕过 Tool Manager 直接调用插件 Python 方法；命令仍由 AstrBot 原生命令系统处理。

其他自然语言示例：

- “给我看看今天新闻” -> `astrbot_plugin_dailyhub` 的 `/新闻`
- “帮我算一下今天运势” -> `astrbot_plugin_jrysprpr` 的 `/今日运势`
- “帮我拆分这个上线任务” -> 项目助手的 `/项目任务`
- “帮我找歌词 晴天” -> 音乐插件的 `/查歌词`
- “把图片变黑白” -> 图片处理插件的 `/图片灰度`

插件能力登记在 `plugin_capabilities.json`。运行后会复制到 AstrBot 数据目录
`data/plugin_data/astrbot_plugin_semantic_router/plugin_capabilities.json`，后续新增触发词、插件方法或风险等级优先修改这份运行时 JSON，并同步更新 `PLUGIN_MEMORY.md` 与 `CHANGELOG_LOCAL.md`。

## 命令

- `/语义路由帮助`
- `/语义路由测试 <句子>`：只测试识别结果，不真正调用音乐插件。
- `/语义插件状态`：查看能力登记和当前已加载数量。
- `/agent 审批`：查看当前身份可见的待审批操作。
- `/批准 <审批ID>` / `/拒绝 <审批ID>`：处理一次性精确参数审批（R3/R4 只有所有者可批准）。

## WebUI 审批

插件页面 `Agent 审批` 提供待审批列表、脱敏参数摘要和批准/拒绝按钮。页面只接受已通过 AstrBot Dashboard 身份认证的所有者；接口路径为
`/api/plugins/extensions/astrbot_plugin_semantic_router/approvals`，审批 ID 过期、重放或参数哈希变化都会被执行器拒绝。

群内称呼可由自然语言设置，例如“以后叫我萝卜子”；写入受 R2 请求者确认和群范围校验保护，称呼只在当前平台和群内生效。

## 默认行为

- 私聊：可以不唤醒直接触发。
- 群聊：默认需要 @ 或唤醒后才触发，避免群里随口说“想听歌”就误播。
- 显式 `/点歌` 等命令不会被拦截。
- 统一 Tool Manager 完成后会 `stop_event()`，避免插件发完后普通聊天插件再补一句。
- 只自动调用 `safe` / `low` 能力；管理、删除、配置、学习开关和高消耗生成能力仍要求显式命令。

## 模糊判断

默认只用本地规则，不消耗 token。需要更强语义理解时，可在配置里开启：

```json
"enable_llm_fallback": true,
"llm_provider_id": "deepseek/deepseek-v4-flash"
```

LLM fallback 只做 JSON 分类，不负责播放；真正执行仍由目标插件完成。
