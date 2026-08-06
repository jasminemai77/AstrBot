# AstrBot 插件能力记忆

更新时间：2026-07-10

这份文件是给维护者和语义路由器使用的本地能力地图。实际可自动调用的安全能力以同目录的 `plugin_capabilities.json` 为准；新增、停用或改名插件时，先改 JSON，再在本文件和 `CHANGELOG_LOCAL.md` 记录原因与行为变化。

## 运行中的插件与用途

| 插件 | 主要用途 | 典型显式命令或入口 | 自动调用策略 |
|---|---|---|---|
| `antipromptinjector` | 防提示词注入、审计、黑名单和防骚扰 | `/反注入帮助`、`/反注入统计` | 安全状态查询可后续接入；封禁、密码、模式修改只允许显式管理员命令 |
| `astrbot_plugin_angel_heart` | 观察群聊气氛、判断回复时机、协调人格回复 | 事件监听 | 由主回复链负责，不重复调用 |
| `astrbot_plugin_anysearch` | 多来源网络搜索 | 插件自身工具 | 由语义搜索证据链负责，不直接暴露原文 |
| `astrbot_plugin_atrifeed` | 亚托莉养成、投喂、签到、打工、剧情和好感互动 | `/亚托莉签到`、`/商店`、`/开始巡礼` | 养成和交易动作保留显式命令，避免误触 |
| `astrbot_plugin_bilibili` | B站动态订阅、视频/直播信息、番剧推荐 | `/bili_sub`、`/订阅动态` | 订阅、登录和删除保留显式命令 |
| `astrbot_plugin_dailyhub` | 新闻、AI日报、Epic、IT资讯、热搜和金价；远程卡片失败时本地 Pillow 卡片兜底 | `/新闻`、`/金价`、`/it资讯` | 已登记的资讯请求可自然语言调用 |
| `astrbot_plugin_essential` | 一言、吃什么、喜报/悲报、动漫图、搜番和MC查询 | `/一言`、`/今天吃什么`、`/喜报` | 一言和吃什么可自然语言调用；搜番需明确图片或显式命令 |
| `astrbot_plugin_gemini_image` | Gemini 文生图、图生图和预设 | `/生图`、`/预设` | 生图需要确认提示词和额度，暂保留显式/模型工具入口 |
| `astrbot_plugin_image_processor` | 图片理解、信息读取、灰度、反色、模糊、锐化、缩放、压缩、格式转换；视觉模型失败后本地分析兜底 | `/图片理解`、`/图片反色` | 图片理解走视觉证据；失败时读取本地 OCR/二维码/图像属性；无副作用的灰度和反色可自然调用 |
| `astrbot_plugin_iris_memory` | 记忆增强、画像、知识图谱和主动回复 | `/iris`、`/memory` | 由记忆系统和主回复链负责，避免多套记忆串联 |
| `astrbot_plugin_jrysprpr` | 生成今日运势图片 | `/jrys`、`/今日运势` | 运势类自然语言可调用 |
| `astrbot_plugin_livingmemory` | 长期记忆生命周期、图谱、向量检索和WebUI | `/lmem status`、`/lmem search` | 管理、删除、重建索引只允许显式管理员命令 |
| `astrbot_plugin_love_formula` | 今日恋爱成分和历史学习 | `/今日人设`、`/学习` | 关系分析保留显式入口 |
| `astrbot_plugin_mmx_cli_tool` | MiniMax 图片、视频、音乐、语音、搜索、视觉和额度 | `/mmx`、`/vision`、`/search` | 资源消耗型功能需明确调用，暂不自动路由 |
| `astrbot_plugin_music` | 多音源点歌、歌词、卡片、语音、歌单 | 自然语言点歌、`/查歌词` | 点歌沿用音乐插件的自然语言链；歌词已登记 |
| `astrbot_plugin_omnidraw` | 文生图、图生图、自拍、视频、预设和模型切换 | `/画`、`/自拍`、`/视频` | 生图/视频需明确调用，防止误消耗额度 |
| `astrbot_plugin_parser` | A站、B站、抖音、微博、小红书等链接解析 | 自动解析、`/开启解析` | 链接事件由插件监听，不重复转换 |
| `astrbot_plugin_pokepro` | 戳一戳、反戳、语音、图库和禁言动作 | `/戳` | 互动和管理动作保留显式入口 |
| `astrbot_plugin_portrayal` | 群友聊天画像和人格切换 | `/查看画像`、`/切换人格` | 涉及隐私和人格修改，保留显式入口 |
| `astrbot_plugin_private_companion` | 陪伴状态、人格连续性、群聊观察、记忆、主动消息 | `/陪伴`、`/陪伴群`、事件监听 | 作为最终人格与上下文层，不由路由器重复回复 |
| `astrbot_plugin_proactive_chat` | 私聊/群聊主动消息、情绪、免打扰、TTS和WebUI | 事件监听 | 由主动消息调度器负责 |
| `astrbot_plugin_project_assistant` | 项目总结、任务拆分、风险提取、资料问答和记录 | `/项目总结`、`/项目任务`、`/项目问` | 总结、拆任务、风险和问答可自然语言调用 |
| `astrbot_plugin_qq_group_daily_analysis` | 群聊日报、话题、用户画像和群聊圣经 | `/群分析`、`/分析设置` | 分析可耗时且涉及隐私，暂保留显式命令 |
| `astrbot_plugin_qq_tools` | QQ引用、撤回、最近消息、群管理、头像、网页、视频和定时唤醒 | `/qts wk`、管理工具 | 删除、撤回、禁言、踢人、公告只允许显式管理员/工具调用 |
| `astrbot_plugin_qzone_tools` | QQ空间相关工具 | 插件工具 | 需要明确请求，暂不自动路由 |
| `astrbot_plugin_self_evolution` | 人格、自我进化、好感、理智、知识库、贴纸和餐单 | `/se`、`/af`、`/ps`、`/feed` | 状态查询可后续接入；修改、审批、清理保留显式命令 |
| `astrbot_plugin_self_iterative_core` | 自迭代核心和测试 | `/自迭代测试` | 只允许显式测试命令 |
| `astrbot_plugin_self_learning` | 对话采集、群黑话学习、好感和人格学习 | `/learning_status`、`/remember` | 学习开关和写入记忆保留显式命令 |
| `astrbot_plugin_semantic_router` | 统一自然语言路由、群/用户上下文隔离、搜索/图片证据注入 | `/语义路由帮助`、`/语义搜索状态` | 本文件和 JSON 是它的能力来源 |
| `astrbot_plugin_stealer` | 表情包采集、分类、情绪匹配、图库和WebUI | `/偷`、`/meme`、`/status` | 表情选择由主回复或插件工具负责，图库管理保留显式命令 |
| `astrbot_plugin_steam_price_heybox` | Steam现价、史低、促销历史和跨区信息 | `/steamprice` | 明确询价可自然语言调用 |
| `astrbot_plugin_tarot` | 塔罗牌阵、单牌解析和群聊转发 | `/占卜`、`/塔罗牌` | 占卜类自然语言可调用；转发开关保留显式命令 |
| `astrbot_plugin_wifepicker` | 抽老婆、求婚、关系图和排行 | `/今日老婆`、`/求婚` | 涉及关系状态的动作保留显式命令 |
| `favorpro` | 好感、印象、关系管理和排行 | `/查询好感`、`/好感排行` | 修改和重置只允许显式管理员命令 |
| `meme_manager` | 表情库后台、上传、同步、分类和清理 | `/查看图库`、`/表情管理` | 文件和云端修改只允许显式命令 |
| `pic_toolbox` | 图片工具箱扩展 | 以插件实际注册命令为准 | 图片处理命令保留给图片插件，避免重复路由 |
| `spectrecore` | 群聊主动回复概率、历史、静音、模型调用 | `/sc help`、`/sc mute` | 主动回复由 SpectreCore 自己决策，不重复触发 |

## 调用原则

1. 先判断当前消息是否在和亚托莉说话：私聊、@、唤醒词或同一用户的短时续接才允许群聊工具路由。
2. 搜索和看图先形成证据，再交给主模型；用户不直接看到 Tavily、RSS、视觉模型原文。
3. 自然语言调用只覆盖 `plugin_capabilities.json` 中 `safe/low` 的登记项。
4. 同名功能以更具体的触发短语优先；无法区分时不调用，让主模型正常回答。
5. 任何删改、管理、配置、学习开关、写入长期记忆和高额度生成动作都不做隐式转换。

## 修改登记规则

修改插件能力时同步更新：

- `plugin_capabilities.json`：机器读取的插件、方法、触发词、风险等级。
- `PLUGIN_MEMORY.md`：用途、边界和是否自动调用。
- `CHANGELOG_LOCAL.md`：日期、改动文件、行为变化、验证结果。
