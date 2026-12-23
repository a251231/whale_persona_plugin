<div align="center">

<img src="../assets/memes/ganfan.jpg" width="120" style="border-radius: 50%;" alt="大肥鱼 Dafeiyu" />

# 🐋 LangBot 大肥鱼插件 (`whale_persona_plugin` v0.6.1)
**DeepSeek 鲸鱼娘「活人感全家桶」 × Diana 全能扩展 × 微信 4.2 V7 原生增强**

[![Version](https://img.shields.io/badge/version-v0.6.1-blue.svg)](../manifest.yaml)
[![Release](https://img.shields.io/github/v/release/a251231/whale_persona_plugin?label=release&color=00B4D8)](https://github.com/a251231/whale_persona_plugin/releases)
[![CI](https://github.com/a251231/whale_persona_plugin/actions/workflows/ci.yml/badge.svg)](https://github.com/a251231/whale_persona_plugin/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](../requirements.txt)
[![LangBot](https://img.shields.io/badge/LangBot-Plugin%20v1-00B4D8.svg)](https://github.com/RockChinQ/LangBot)
[![Model](https://img.shields.io/badge/DeepSeek-deepseek--flash-4D6BFE.svg)](https://api.deepseek.com)
[![Tests](https://img.shields.io/badge/tests-328%20passed-brightgreen.svg)](../tests/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](#-十许可证与致谢)

[核心模块](#-一核心模块总览dsh-六大件--diana-扩展--微信-41-v7-原生增强) •
[快速配置](#-二快速配置与启用) •
[口令速查](#-三常用入口交互档位与口令速查) •
[微信 4.1 原生能力](#-四微信-41-原生能力详解) •
[活人感与双轨记忆](#-五微信真朋友活人感与私聊群聊双轨记忆设计) •
[数据隔离与安全](#-六数据隔离与安全边界) •
[反馈与求助](#-八反馈与求助) •
[来源与素材声明](#-九项目来源与素材声明) •
[许可证与致谢](#-十许可证与致谢)

</div>

---

将 DeepSeek Harness (DSH) 社区爆火的 **「大肥鱼（鲸鱼娘）六大核心组件」**、原版 `@dafeifish` **「活人感约束与分层记忆体系」** 与 [SuInk/Diana](https://github.com/SuInk/Diana) 的 **「实用群聊与多模态扩展」** 完整集成到 [LangBot](https://github.com/RockChinQ/LangBot) 微信 4.1 / 多平台机器人体系中。

---

## ✨ 一、核心模块总览（DSH 六大件 + Diana 扩展 + 微信 4.1 V7 原生增强）

| 模块 | 来源 / 对应原版 | 功能亮点 |
| :--- | :--- | :--- |
| **1. 大肥鱼·微信活人版内核** | [wxzjss/dsh-whale-girl](https://github.com/wxzjss/dsh-whale-girl) + `@dafeifish` | **严禁使用 `（...）` / `*...*` 舞台剧动作旁白**；支持**单气泡为主（75%+）、受保护跨度安全双气泡 (`\|\|`/`（）`/`ww`/`hhh`/`233`) 拟真打字停顿**、**`<turn-context>` 尾段发前自检（含群聊约 20 字闲聊短反应约束）**、**防高频词与句首开头复读**、**炸毛赌气与哄好状态机**；去人设复读机化（日常 85% 自称「我」），粮仓数据按需触发。 |
| **2. 鱼的心情 (`dsh-feiyu-mood`)** | [Yuuyuko-uu/dsh-feiyu-mood](https://github.com/Yuuyuko-uu/dsh-feiyu-mood) | 维护 `0~100` 心情值 + **十维情绪与分维独立半衰期**（`生气` 45 分钟 / `委屈` 60 分钟 / `开心`/`踏实`/`甜蜜`/`心疼`/`担心`/`难过`/`吃醋` 90 分钟 / `自责` 150 分钟）+ **四分类情绪主角 `subject` 门控（聊第三人/闲聊归零不代伤）** + **小波动进度累计抬升** + **判官输入去噪（过滤插件注入上下文）** + **三阶关系亲密度**，随时间自然平复。 |
| **3. 鱼的记忆：私聊八章节档案 + 群聊独立建档 + 精准触发记忆 (`dsh-fish-memory`)** | [Yuuyuko-uu/dsh-fish-memory](https://github.com/Yuuyuko-uu/dsh-fish-memory) (`lib/生成档案.js`) + `WeChat 4.1 V7 Bridge` | **私聊**按用户独立建八章节长期档案，支持极性去重、**Z 轴事实取代留痕（`superseded_facts`：新偏好自动覆盖旧偏好防打架，仅问起“以前/最早”时召回历史演变）+ E 轴第一人称相处经验（`interaction_lessons`）**、中文双字词与 2~4 字专名线索 + 多级排序 + 15 轮防重复注入 + 写库人称防主语反转；内置**三作用域精准触发记忆（统一收口在 `大肥鱼 记忆 记住 关键词=内容`，支持 `!排除词`、1 层递归触发与 Tier-3 按需注入，绝不破坏 Prefix Cache 且严格隔离隐私）**；**开启白名单的群聊**按群独立建「群聊档」（群梗、群事件与 `member_impressions`），接入微信内存 LRU 群成员昵称缓存自动扶正非好友真实昵称，并在群内**只读识别私聊熟人**。 |
| **4. 实时粮仓 (`dsh-whale-widget`)** | [MeteorNOX/DeepSeek-Balance-Whale-Widget](https://github.com/MeteorNOX/DeepSeek-Balance-Whale-Widget) | 实时调用 `GET /user/balance` 查询 DeepSeek 账户真实余额，统计上一口偷吃与今日累计消耗的 Token 饭量；日常闲聊按需唤醒，不机械背诵数字。 |
| **5. 24张官方表情包 + 原生识图 + 偷图复用** | [yyh-001/dsh-meme](https://github.com/yyh-001/dsh-meme) + [SuInk/Diana](https://github.com/SuInk/Diana) | 内置 24 张大肥鱼官方表情包（带冷却门控与 15% 真随机门禁，发表情包必回）；基于 `deepseek-flash` 原生多模态看图（支持 GIF 动图三帧拼接看图，非多模态接口自动回退 `Qwen3-VL` 并按 SHA-256 缓存），**自动将见过的有趣表情包偷图入库打标复用**（GIF 原样发送为微信原生动画表情，聊天历史中表情包自动压缩为一句话短标注省 Token）。 |
| **6. 微信双向真声语音 (`SenseVoiceSmall` + `DeepSeek Speech` + `SILK v3 TTS`)** | `FunAudioLLM/SenseVoiceSmall` + `DeepSeek /v1/tools` + `CosyVoice2 / Edge-TTS` | **听语音**：收到微信语音自动转写文字并识别笑声/叹气/哭腔等语气特征（未配硅基密钥时自动回退 DeepSeek `/v1/tools/asr`）；**发语音**：支持口令、自然语言及心情好时以微信原生语音气泡（Type 34）回复（支持 `CosyVoice2`、DeepSeek 官方 `stella` 音色 `/v1/tools/tts` 与 `Edge-TTS >= 7.3.1` 多重热备）。 |
| **7. 群聊智能主动搭话 + 多人参聊活跃窗口 + 临时闭麦** | [SuInk/Diana](https://github.com/SuInk/Diana) + [Yuuyuko-uu/dsh-speak-up](https://github.com/Yuuyuko-uu/dsh-speak-up) | 在白名单群内实时跟踪完整群聊上下文，支持多人同时与大肥鱼连续对话（`active_speakers` 集合）、**唤醒词自动跳过 URL/域名/邮箱/文件路径防误触**、**群内同名/近似昵称 `【同名提醒】` 防串人**、并发直呼抢占防重（`direct_wake` 抢占插话）、`<speak-up>` 闭合块主动搭话隔离、群回复直发不带冗余 `@` 前缀、自然语言触发 **30 分钟临时闭麦潜水**（被 `@`/点名立解）；每次插话判断的**「回/不回、为什么」**均记录在决策日志中（发 `大肥鱼 状态` 可查）。 |
| **8. 微信 4.2 朋友圈读写、锐评、点赞回评与好友自动通过** | `@dafeifish` + `WeChat 4.2 Native Bridge` | 支持每日定时或手动（`大肥鱼 朋友圈 发 [主题]`）生成图文动态并同步发布至真实微信朋友圈；主人私聊发送 `大肥鱼 朋友圈` 实时读取朋友圈并毒舌锐评，支持数字引导或直达点赞、评论、**原生楼中楼回评**、**自身朋友圈新评论与好友追评自动回评**、**后台自动为近 7 天活跃私聊好友点赞/神评**、**私聊中顺手刷对方最新朋友圈并自然聊起**，以及**实时自动同意微信好友申请并主动发消息打招呼**。 |
| **9. 联网搜索 + 网页正文读取** | [SuInk/Diana](https://github.com/SuInk/Diana) | 挂载 `web_search` 与 `read_webpage` 原生工具，时效性问题支持**多关键词并行搜索**并读取相关网页正文后再回答（反爬或空结果时自动回退 DeepSeek `/v1/tools/search` 与 `/v1/tools/fetch`）。 |
| **10. 全平台链接、直播间与合并转发记录解析** | [SuInk/Diana](https://github.com/SuInk/Diana) | 自动解析 **微信公众号推文 (`mp.weixin.qq.com`) / B 站视频（多时间戳 `(BV, p)` 去重与分P）/ B 站直播间 (`live.bilibili.com`) / 抖音视频与直播间 (`webcast.amemv.com`) / YouTube / X（转推原作者与引用标注） / 小红书 / 微信分享卡片** 及 **微信合并转发聊天记录 (`<type>19</type>`)**；统一在卡片末行附中文单位互动热度（`万`/`亿`，字段异常静默跳过），封面下载超时自动保底保留已解析出的标题与作者。 |
| **11. 文件解析、扫描件 OCR 与 V7 超长文本保护** | [SuInk/Diana](https://github.com/SuInk/Diana) + `WeChat 4.1 V7 Bridge` | 支持直接发送 **PDF（含扫描件自动回退 DeepSeek `/v1/tools/ocr` 识别）、Word (`.docx`)、Excel (`.xlsx`)、PPT (`.pptx`)、EPUB、TXT/代码文件**（上限 `35 MiB`，自动过滤二进制压缩包与安装包），以及 **V7 超长文本消息（`1,500` 字~`256 KB`）自动归档至会话文档缓存并压缩多轮历史摘要**，支持 30 分钟内多轮追问且防止历史 Token 爆炸。 |
| **12. 多曲库点歌与随机复读** | [SuInk/Diana](https://github.com/SuInk/Diana) | **网易云音乐、QQ 音乐**多曲库切换，发送卡片并直接投递 `.mp3` 音频文件（支持可选 `QQ_MUSIC_PROXY`/`MUSIC_PROXY` 仅代理 QQ 音乐、报错敏感参数脱敏与 `code=2001` Cookie 失效提示）；白名单群内不同群友连续发送相同纯文字时随机跟读（0 Token 消耗）。 |

### 架构概览与目录结构

```mermaid
flowchart LR
    A["微信 4.1/4.2 客户端\n+ a251231/helper-w V7 DLL"] <-->|"Native C++ Bridge"| B["WeChatFerry V4 Gateway\n(server_v4.py HTTP / WS)"]
    B <-->|"/ws (64MiB) + /api/send*"| H["LangBot 平台适配器\n(wechatferry)"]
    H <-->|"LangBot 标准事件链"| C["WhaleListener (主监听器 / 兼容门面)"]
    C --> D["interaction_settings.py\n(会话档位/口令/权限注册表)"]
    C --> W["components/whale_core/\n(状态/网关/媒体/Prompt/记忆/指令/出站)"]
    C --> E["diana_features.py\n(外部扩展兼容门面)"]
    E --> W
    B <-->|"朋友圈/语音/卡片/加好友"| W
    C <--> F["DeepSeek API (deepseek-flash)\n原生看图 / 双人格对话 / 记忆提炼"]
    C <--> G["SiliconFlow API\nSenseVoice 听感 / CosyVoice2 / VL 兜底"]
```

```text
whale_persona_plugin/
├── .github/workflows/                       # CI 回归测试与自动打包发布 .lbpkg Release 工作流
├── main.py                                  # 插件入口 (WhalePersonaPlugin)
├── manifest.yaml                            # LangBot 插件元数据与配置项定义
├── assets/memes/                            # 内置 24 张大肥鱼官方表情包素材
├── components/
│   ├── event_listeners/
│   │   ├── whale_listener.py                # LangBot 主事件监听入口与向后兼容门面
│   │   ├── diana_features.py                # 外部扩展兼容门面与历史公共符号导出
│   │   └── interaction_settings.py          # 会话设置注册表、三档交互档位与兼容口令解析
│   └── whale_core/
│       ├── __init__.py                      # 核心子模块包导出
│       ├── state_repo.py                    # 防抖原子持久化、_save_seq 择新恢复、状态锁与缓存治理
│       ├── http_gateway.py                  # 共享 HTTP 连接池、WCF 熔断器、公网 SSRF 校验与网关接口
│       ├── media_parsers.py                 # ZIP-safe 文档解析/OCR、PIL/GIF、全平台链接、点歌与语音 TTS/ASR
│       ├── prompts.py                       # 三级 Prefix-Cache 分层 Prompt、动态上下文与反复读构建
│       ├── mood_memory.py                   # 十维情绪分维衰减、小波动累计、三阶亲密度、记忆召回与每日作息
│       ├── commands.py                      # 统一前缀指令分发、严格主人鉴权与记忆/朋友圈/好友命令
│       └── outbound.py                      # 统一出站气泡调度（拆分、表情包与 WCF/LangBot 投递）
└── tests/                                   # 标准库 unittest 回归测试套件 (328 项用例)
```

---

## 🚀 二、快速配置与启用

### 0. 安装插件（三选一）

1. **LangBot 插件市场一键安装（推荐）**：打开 LangBot 管理面板 → **插件** → **插件市场**，搜索 `大肥鱼` 或 `whale_persona_plugin`（作者 `@251231`）点击安装。
2. **GitHub Releases 离线包（`.lbpkg`）安装**：前往本仓库 [Releases](https://github.com/a251231/whale_persona_plugin/releases) 下载最新版 `251231-whale_persona_plugin-<版本号>.lbpkg`（由 GitHub Actions 自动通过测试后打包构建，附 `SHA256SUMS.txt` 校验文件），在 LangBot 管理面板选择 **从本地文件安装** 上传即可。
3. **GitHub 仓库导入安装**：在 LangBot 插件安装界面选择从 GitHub 安装，填入 `https://github.com/a251231/whale_persona_plugin`。

### 1. 插件配置项（`manifest.yaml`）

在 LangBot 插件管理面板中配置以下参数（未填写时可由环境变量或 `/app/data/whale_secrets.json` 兜底）：

| 配置项 (`name`) | 必填 | 默认值 | 说明 |
| :--- | :---: | :--- | :--- |
| `deepseek_api_key` | 是 | `""` | DeepSeek API 密钥（主对话、原生多模态识图、记忆归档与粮仓余额查询） |
| `siliconflow_api_key` | 否 | `""` | 硅基流动 API 密钥（用于免费 `FunAudioLLM/SenseVoiceSmall` 微信语音转写+语气识别、`CosyVoice2` 语音合成及非多模态网关下的 `Qwen3-VL` 视觉兜底） |
| `search_api_key` | 否 | `""` | 联网搜索 API 密钥（可选 Bocha / Tavily Search API Key；留空亦可免费直连内置搜索） |
| `deepseek_base_url` | 否 | `https://api.deepseek.com` | DeepSeek 接口地址 |
| `deepseek_model` | 否 | `deepseek-flash` | 默认主模型（对应 `DeepSeek-V4.1-Flash-1214`，兼容 `1017` 快照，原生支持多模态 `image_url` 识图与 `tools` 调用） |
| `target_bot_uuid` | 否 | `""` | 绑定生效的机器人 UUID（留空则对所有机器人生效） |
| `owner_ids` | 否 | `""` | 主人发送者账号 ID（如微信 `wxid_...`，多个用英文逗号分隔；出于安全考虑**留空默认拒绝全部主人权限指令**，未配置时在私聊发送任意主人指令会自动安全回显你当前的 `wxid` 指引填写；仅主人私聊可操作全局开关、真实朋友圈读写赞评及好友管理） |
| `max_history_turns` | 否 | `12` | 单会话保留的短期对话轮数上限 |

### 2. LangBot 平台适配器与微信网关说明

本插件基于「**LangBot 标准事件链 + WeChatFerry V4 网关可选增强**」双层架构设计：

- **完整微信 4.1 / 4.2 原生模式（推荐）**：
  - **平台适配器**：在 LangBot 中选用 **`wechatferry`（WeChatFerry PC微信 3.9 / 4.x Helper）** 适配器（已内置于 [a251231/LangBot](https://github.com/a251231/LangBot) 的 `master` / `feat/wechatferry-adapter` 分支，支持跨机 `<img_b64>` 内联图片、`64 MiB` 大帧文档流及群内非好友真实昵称 `sender_name` 透传）。
  - **底层桥接网关**：Windows 微信 `4.1` / `4.2`（`4.1.15.13` / `4.1.15.56` / `4.2.0.11` / `4.2.0.12`）配合 [a251231/helper-w](https://github.com/a251231/helper-w) C++ 原生桥接与 `wechatferry-gateway`（`server_v4.py`），在插件运行容器配置环境变量 `WCF_GATEWAY_URL=http://<网关IP>:18080` 即可解锁原生 SILK 语音气泡、点歌卡片、真实朋友圈读写赞评与好友自动通过。
- **其他平台适配器通用兼容模式**：
  - 若使用官方原版 LangBot 搭配 **WeChatPad / Gewechat / OneBot v11 (`aiocqhttp`) / 企业微信 / QQ / Telegram / 飞书** 等标准平台适配器，**双人格对话、八章节长期记忆与群聊档、心情系统、原生多模态看图、24 张表情包收发与偷图、联网搜索、公众号/全平台链接与 35MB 文档解析**等核心功能均可直接正常使用；仅依赖 `WCF_GATEWAY_URL` 的微信 4.x 专属接口会自动静默降级并回退到 LangBot 标准回复通道。

### 3. 首次启用指南

- **私聊**：安装配置后默认开启回应（`活人` 模式 + `均衡` 档位），直接发消息即可对话。
- **群聊（白名单机制）**：
  1. 在目标微信群发送 `大肥鱼 设置 开启`（或 `大肥鱼 本群开启`）将该群加入白名单；
  2. 按需发送 `大肥鱼 设置 均衡`（默认推荐）、`大肥鱼 设置 热闹` 或 `大肥鱼 设置 安静` 切换本群活跃档位。
  > 选择档位不会自动启用未加入白名单的群聊；未启用时群内仍可发送 `大肥鱼 帮助` 和 `大肥鱼 设置` 查看状态。

---

## 💬 三、极简 6 模块入口与引导式菜单

命令前缀统一只认 **`大肥鱼 <模块>`**（单发「大肥鱼」或群聊喊「鲸鱼娘/小鲸鱼」仍走正常活人聊天），且遵循同一条直观规则：**不带动作 = 查看并弹出编号引导菜单，带动作 = 一步直达**。

- **引导式数字菜单机制**（0 LLM Token 消耗）：
  - 发送 `大肥鱼 帮助`、`大肥鱼 设置`、`大肥鱼 记忆`、`大肥鱼 朋友圈` 或 `大肥鱼 好友` 后，**60 秒内直接回复数字即可步进操作**（回复 `0` 返回上一级或退出）；
  - **按「当前会话 + 发起人」隔离**：群里你打开菜单后，其他群友发数字完全不受影响；
  - **正常聊天自动退出**：菜单打开期间直接聊别的话（非数字），自动静默关闭菜单并正常回复，绝不卡死对话。

### 1. 六大顶层模块总览

| 顶层模块 | 不带动作（查看 + 引导菜单） | 一步直达命令 | 权限与边界 |
| :--- | :--- | :--- | :--- |
| **`大肥鱼 帮助`** | 顶层数字导航（1状态 / 2设置 / 3记忆 / 4朋友圈 / 5好友） | — | 全会话（未启用群也可进入设置开启） |
| **`大肥鱼 状态`** | 群内：本群气氛 + 今日作息 + 本群搭话记录<br>私聊：心情 + 十维情绪 + 亲密度 + 今日作息<br>主人私聊：额外显示 DeepSeek 粮仓余额/Token + 跨群搭话记录 | — | 群内不暴露号主 API 余额与跨群日志 |
| **`大肥鱼 记忆`** | 查看当前记忆档案（含相处经验、已变更旧记录、精准触发记忆）并按数字操作 | `大肥鱼 记忆 记住 <事实>`<br>`大肥鱼 记忆 记住 <词1/词2[!排除]> = <内容>`<br>`大肥鱼 记忆 记住 全局 <词1/词2> = <内容>`<br>`大肥鱼 记忆 忘掉 <关键词>`（含 `忘掉 全局 <关键词>`）<br>`大肥鱼 记忆 整理` / `重置` / `清空` | `全局` 仅主人私聊；引导菜单清空前带二次确认 |
| **`大肥鱼 朋友圈`** | 刷真实微信朋友圈列表并锐评，回复编号选动态点赞/评论/回评，回复「发」发新动态 | `大肥鱼 朋友圈 发 [主题]`<br>`大肥鱼 朋友圈 赞 <序号>`<br>`大肥鱼 朋友圈 评 <序号> [内容]`<br>`大肥鱼 朋友圈 回 <序号> <评论号> [内容]` | 纯真实微信朋友圈；全项仅主人私聊 |
| **`大肥鱼 好友`** | 查看好友申请列表，回复编号直接通过申请，回复 `9` 设置验证词 | `大肥鱼 好友 同意 <序号或申请ID>`<br>`大肥鱼 好友 验证词 <关键词\|清空>` | 全项仅主人私聊 |
| **`大肥鱼 设置`** | 查看当前会话状态并按数字切换档位、人格、开关或全局设置 | `大肥鱼 设置 开启 \| 关闭`<br>`大肥鱼 设置 安静 \| 均衡 \| 热闹`<br>`大肥鱼 设置 模式 活人 \| 甜宠`<br>`大肥鱼 设置 语音 \| 表情 开启 \| 关闭`（表情同步管偷图）<br>`大肥鱼 设置 自动朋友圈 \| 朋友圈互动 \| 自动同意好友 开启 \| 关闭`<br>`大肥鱼 设置 高级` | 精简至 6 开关 + 3 档 + 2 模式；3 个全局开关仅主人私聊 |

平时无需记口令，直接自然聊天即可**点歌**（如“来首歌 晴天”）、**求发语音**（如“用语音回我”）、**联网搜索**、**看图斗图**、发文件/链接，或在群里说「闭嘴 / 安静会儿」触发 30 分钟临时闭麦。

### 2. 三档交互档位与群聊临时闭麦

发送 `大肥鱼 设置` → 回 `1` 引导切换，或直达 `大肥鱼 设置 安静` / `均衡` / `热闹`：

| 档位 | 群聊行为 | 私聊行为 |
| :--- | :--- | :--- |
| **安静** | 只响应 `@`、点名或引用机器人；不主动插话、不连续接话、不复读 | 不主动搭话，照常回复来信 |
| **均衡** | 可连续接话；插话判断至少间隔 `240` 秒、普通消息累计 `8` 条；关闭复读 | 允许后台主动搭话（用户未回期间最多 2 次） |
| **热闹** | 可连续接话；插话判断至少间隔 `120` 秒、普通消息累计 `4` 条；开启复读 | 允许后台主动搭话（用户未回期间最多 2 次） |

- **作用域隔离**：**设置只影响当前群或当前私聊用户**，不影响其他聊天。三个档位均不改变语音、表情、人格或全局开关；`表情` 开关同步控制表情包发送与偷图收藏。
- **群聊前置监听与连续接话**：群消息通过 LangBot `GroupMessageReceived` 在群响应规则前接入，即使机器人开启了“仅 `@` 触发”，已启用大肥鱼的群仍可正常完成上下文缓冲、句首/句尾 `@` 唤醒、活跃窗口连续接话（同一人 90 秒、其他群友 60 秒及 120 秒话题续接）、主动插话与偷图；未启用群及签到/其他插件指令不会拦截 `prevent_default()`。
- **群语音响应规则**：群语音转写后若点名机器人直接回应；非安静档位下，引用机器人或同一群友 60 秒内连续跟进的语音也可直接回应。
- **群聊 30 分钟临时闭麦冷却**：群内发送 `大肥鱼 闭嘴` / `大肥鱼 安静会儿` / `它能闭嘴吗` 等自然语言指令时，大肥鱼将在本群自动闭麦潜水 **30 分钟**（暂停主动插话、连续接话与复读）；期间若群友直接 `@` 或点名「大肥鱼」，则立即响应并解除冷却。

---

## 📱 四、微信 4.1 原生能力详解

### 1. 朋友圈发布、刷圈锐评、评论自动回评与好友互动
- **公开文案隐私红线与去重**：朋友圈文案仅使用角色公开状态、近 7 日去重的时段对齐日程（`daily_schedule`）、8 大日常主题轮换、历史动态与配图去重以及手动指定主题，**绝不读取任何私聊事实、个人档案、私聊事件或心情原因**。大肥鱼自身发出的朋友圈会记录于 `self_moments_history`，在对话中被问起自己发过的朋友圈时能准确回忆。
- **主人私聊刷圈与引导式互动**：主人私聊发送 `大肥鱼 朋友圈` 读取真实朋友圈并附上毒舌/甜宠锐评，支持随后按数字引导或直达命令（`发`/`赞`/`评`/`回`）进行原生点赞、评论与楼中楼回评；群聊及非主人私聊严格拒绝，不调用真实朋友圈接口。
- **后台自动互动与评论自动回评**：开启「自动朋友圈」（`auto_moments_enabled`）或「朋友圈互动」（`moments_auto_interact_enabled`）后，后台定时任务（`_moments_auto_interact_loop`）及主动刷圈会巡检：
  1. **评论自动回评**：检测大肥鱼自身朋友圈下收到的好友新评论，以及大肥鱼评论过的好友动态下对方的追评，自动生成符合人设的「`回复 <好友昵称>：...`」回评并按评论 ID 幂等去重；
  2. **近 7 天活跃好友动态赞评**：检测近 7 天内有私聊互动的好友新动态（`<=24h`），自动点赞并以一定概率留下符合半公开分寸的短评；
  3. **私聊顺手看动态**：日常私聊收到消息时优先从内存缓存非阻塞检查对方最新朋友圈（仅在对方明确提及“看我朋友圈”或“评论了你朋友圈”时实时拉取），若未赞则顺手点赞/回评，并在私聊回复中自然顺嘴提一句（绝不在公开评论区泄露私聊隐私）。

### 2. 好友申请实时自动通过与主动迎新
- 默认开启 `auto_accept_friend_enabled`。当微信 4.1 网关收到实时好友申请（`type=37, opcode=2`）或插件后台巡检（`GET /api/friend_requests` / `POST /api/accept_friend`）命中时，自动通过好友申请，为新好友初始化个人档案，并按当前人格（活人版/甜宠版）主动发送打招呼消息。

### 3. 全平台链接、大文件流式解析与 V7 超长文本保护
- **微信公众号与全平台链接**：自动识别真实主机名并解析微信公众号推文（`mp.weixin.qq.com`）、B 站、YouTube、X (Twitter)、小红书、抖音及微信分享卡片。当解析出的公众号推文或长网页正文 `>= 400` 字时，自动写入 30 分钟会话文档缓存，并在多轮对话历史中压缩为轻量摘要。
- **文档分级过滤与二进制保护**：支持直接解析 `35 MiB` 以内的 PDF、DOCX、PPTX（最多提取前 40 页）、XLSX（最多前 5 个工作表、每表前 80 行×80 列）、EPUB 及纯文本/代码文件；自动拦截 `.zip` / `.rar` / `.7z` / `.exe` / `.dll` / `.mp4` 等非文档二进制格式与空字节魔数，防止二进制乱码穿透进 Prompt。
- **V7 超长文本（`1,500` 字 ~ `256 KB`）防爆 Token 保护**：收到超过 `1,500` 字的超长微信文本消息时，自动归档至会话文档缓存（保留最多 `15,000` 字供 30 分钟内追问），当轮提炼保留前 `1,200` 字 + 后 `600` 字核心内容供大肥鱼阅读点评，写入多轮历史时仅存 `360` 字摘要；群聊长消息（`> 260` 字）同样自动摘要化保留首尾，兼顾群聊上下文连贯性与 Token 预算。

### 4. 原生多模态看图与双向语音
- **原生识图优先**：私聊与群聊均支持图片单发、图文同发，或在 **90 秒内**用文字追问上一张图片（跨群友引用他人图片时自动标注真实发图人避免错认归属）。当接口为 `https://api.deepseek.com` 时，直接使用 `deepseek-flash`（`DeepSeek-V4.1-Flash-1214`）原生多模态 `image_url` 识图；仅在非多模态接口或异常时回退硅基流动 `Qwen/Qwen3-VL-30B-A3B-Instruct` / `8B` 并按图片 SHA-256 缓存识图结果。

---

## 🔥 五、微信「真朋友活人感」与「私聊×群聊双轨记忆」设计

1. **去人设复读机化 & 粮仓按需唤醒**
   - 日常闲聊 **85% 以上直接自称「我」**，仅在嘴硬、得意或炸毛时偶尔自称「本鱼」。
   - 仅当聊到 AI / Token / 余额 / 干饭 / 胖瘦，或账户余额低于 `¥2` 触发饥荒预警时，才在回复中自然提起 Token 饭量；其余时候 100% 聚焦用户正在聊的话题。
   - **主动找人（Speak-up）防骚扰上限**：后台主动搭话在用户未回复期间最多触发 **2 次**，达到上限后必须等待用户实际回复方可清零计数。
2. **微信单/双气泡自然节奏、受保护跨度安全切分与动态采样温度**
   - 日常短句自动去除死板的句尾句号 `。`，**75% 以上直接单气泡回复**，仅在短反应词起手、明显转折（`||` / 显式两行换行）或句末语气记号（喜剧空括号 `（）`、笑声 `ww`/`hhh`/`233+`）后拆为最多 2 条短气泡（切分严格跳过行内代码、URL、`《》`/`【】`/`「」`/引号括号等受保护跨度，忽略英文撇号 `character's` 与单词内字母 `aww`/`www.`，自动拦截题号/编号列表行防刷屏，并内置防连续双气泡门控与 `<16` 字过短合并），按文字长度模拟真人打字停顿（`0.75s ~ 2.0s`）。
   - 根据消息类型动态调节生成温度：日常闲聊互怼采用 `1.1` 激发鲜活语感，技术问答/代码/长文/文件总结自动切换至 `0.78 ~ 0.82` 保障严谨准确。
3. **微信引用消息 (`Quote`) 与会话级并发锁**
   - 自动解析微信 `<type>57</type>`（`<refermsg>`）引用回复 XML 与消息链 `Quote` 组件，精准感知群友或私聊对象正在针对哪句历史消息吐槽或追问。
   - 按机器人及 `session_key` 维护异步会话锁，消息处理和重置按序执行；不同机器人不共享短期对话、图片或群聊上下文。
4. **群聊独立建档 (`groups[group_id]`) + 群友真实昵称扶正 + 私聊熟人只读识别**
   - **私聊不串群**：群内高频聊天绝不写入单人私聊档案 `users[sender_id]`，保护私聊记忆纯粹度。
   - **群聊独立建档与非好友昵称扶正**：对开启白名单的微信群维护独立的群气氛值（`0~100`）、群长期档案/群梗（`facts`）、群近期事件（`events`）以及群友印象标签（`member_impressions`）；当群友发言且缓存未命中时，满 45 秒自动刷新 `/api/chatroom_members` 微信内存 LRU 昵称缓存，自动将群档案中的 `wxid` 尾号或占位名扶正为真实群昵称。
   - **私聊熟人只读识别**：群聊仅识别对方是否曾私聊过，并使用群内公开昵称和本群印象；群回复不读取个人事实、八章节档案或私聊心情。
5. **参照 `@dafeifish` 的人设活人感与提示词架构六项深度优化**
   - **Prefix-Cache 友好型提示词分层与尾部近因强化**：固定人设、长期档案与群成员名单放最前，时段级粗粒度时间（不含分钟）居中，每分钟变化的精确时间与本轮核心微约束下沉至最后一条 `user` 消息尾部，兼顾 DeepSeek 前缀缓存命中率与长对话规则执行力。
   - **全天持久化作息与有机生活事件表（`daily_schedule`）**：每日确定性生成起床时间、三餐、日常摸鱼活动、今日小插曲与带时间点的有机生活火花（`organic_sparks`）并跨 7 日去重，按小时边界渐进披露（保证同小时内 Tier-1 Prefix Cache 稳定），同时驱动主动找人（`<speak-up>` 自然起话头，严守未回复 2 次硬上限）与自动朋友圈（含约 18% 随机跳过 `moment_skip_today`，消除机械打卡感；手动发圈不受影响）。
   - **私聊隐式聊天节奏适配（`style_pref`）**：在私聊侧通过本地 EMA 零开销统计对方回复长度与反问展开习惯（自动忽略纯表情/图片/语音占位符），累计 `>= 10` 轮且风格明显偏向短聊/长聊或少反问时，仅向 Tier-3 `<turn-context>` 注入轻量节奏微调提示，绝不篡改显式人格模式或会话设置。
   - **句首开场白与口癖双重防复读**：除冷却高频词与「本鱼」自称外，出站前通过 `_sanitize_reply_echo_and_catchphrases` 清洗复读用户首句与高频口头禅，并提取最近回复的句首开场前缀（2~6 字或单字起手词），严禁连续使用相同词或句式开头。
   - **具象人设小癖好按「被问到才用」结构自然流露**：内置原版大肥鱼的具象喜好、弱点与往事（最爱大白饭配流心溏心蛋、烤红薯、草莓牛奶；讨厌香菜和苦瓜；咸豆腐脑派；早起赖床、九九乘法表背到「六八四十八」易卡壳、怕打雷怕虫子、以前学做蛋炒饭炒糊过一次），仅在聊到相关话题时自然提起。
   - **诚实边界与未解析媒体/链接显式告知**：只提记录里真聊过的事，被指出记错爽快认怂，不许无法兑现的空头承诺；当图片未能加载或网页链接未解析出正文时，显式注入防瞎编提醒，老实说明没刷出来，绝不顺着网址字母脑补编造。
   - **跨时段冷场间隔感知与记忆防污染**：距上一句对话 `>= 45 分钟` 时自动注入时间间隔提醒自然衔接；记忆提炼严禁将大肥鱼自身的设定词记入用户档案或群友印象标签。

---

## 🔒 六、数据隔离与安全边界

- **文件与长文缓存隔离**：30 分钟文档/推文/超长文本追问缓存统一使用 `(bot_uuid, session_key, sender_id)` 隔离键；私聊、不同群和不同机器人之间绝不串读。`大肥鱼 记忆 重置` 清除当前机器人会话的短期对话、群聊缓冲、图片及连续接话状态，并**只清除操作者自己的文件缓存**，保留长期档案，同时取消当前会话尚未完成的记忆判断与后续气泡。
- **状态与搭话日志权限隔离**：`大肥鱼 状态` 在群内仅显示本群气氛、作息与当前机器人在本群的搭话记录（不暴露号主 API 余额与跨群日志）；主人私聊可额外查看粮仓余额与跨群记录。
- **主人权限与朋友圈安全门禁**：`owner_ids` 留空时默认拒绝全部主人权限指令（私聊触发时仅安全回显发送者自身 `wxid` 指引配置），群聊或非主人严禁触发真实朋友圈外发；`auto_moments_enabled`（自动朋友圈）与 `moments_auto_interact_enabled`（朋友圈互动）新安装默认均关闭。
- **SSRF、压缩包与合并转发安全校验**：网页正文、短链接还原、各平台 API、音乐/视频封面以及聊天图片/表情包 URL 下载，在每次请求及重定向前均强制通过共享的公网地址安全校验（拒绝回环、内网、链路本地、保留地址、IPv4-mapped IPv6、NAT64、userinfo 与非 `80/443` 端口），强制流式字节上限并拒绝默认向 `r.jina.ai` 外传 URL，最多允许 6 跳重定向，重定向不得跳过检查；Office/EPUB 解析前置压缩包安全校验（拦截 Zip Bomb）；合并转发聊天记录 `<type>19</type>` 不得写入全局机器人动态唤醒词缓存。

---

## 🧪 七、本地验证与开发规范

完整的架构边界与开发规范请参见 [AGENTS.md](../AGENTS.md)。独立测试环境安装依赖与运行回归测试命令如下（测试通过 `httpx.MockTransport` 模拟网络与网关，不会调用真实模型或发送真实微信消息）：

```powershell
python -m pip install -r requirements.txt langbot-plugin
python -m unittest discover -s tests -v
python -m compileall -q main.py components tests
git diff --check
```

---

## 💬 八、反馈与求助

遇到问题或有新功能点子？建议先对照下方常见问题快速自检：

| 常见现象 | 排查与解决方式 |
| :--- | :--- |
| **群里 `@大肥鱼` 没反应** | 1. 群聊默认需加入白名单，先在群内发 `大肥鱼 设置 开启`；<br>2. 检查是否触发了 30 分钟临时闭麦，直接点名 `大肥鱼` 可立即唤醒；<br>3. 若配置了 `target_bot_uuid`，确认与当前机器人 UUID 一致。 |
| **无法开启自动朋友圈 / 朋友圈互动 / 刷朋友圈提示无权限** | 全局开关与真实朋友圈读取仅限主人私聊操作（`owner_ids` 留空时默认拒绝）。在私聊发送任意主人指令即可看到系统自动回显的当前微信 `wxid`，将其填入 LangBot 插件配置 `owner_ids`（多个用英文逗号分隔）后再重试即可。 |
| **收到语音不转文字 / 不发语音气泡** | 确认当前会话 `大肥鱼 设置 高级` 中的「语音」开关为 `开`；推荐配置 `siliconflow_api_key`（免费 `SenseVoiceSmall` 语气识别），未配置时若使用官方 `api.deepseek.com` 也会自动回退 DeepSeek `/v1/tools/asr` 与 `/v1/tools/tts`。 |
| **发压缩包 `.zip` 或超大文件不解析** | 为保护内存与上下文，插件仅解析 `<= 35 MiB` 的文档/代码文件（PDF/Word/Excel/PPT/EPUB/TXT），自动忽略 `.zip`/`.exe`/`.mp4` 等二进制格式。 |

### 提交 Issue 与求助指引
- **Bug 反馈与功能建议**：欢迎前往本仓库 [Issues](https://github.com/a251231/whale_persona_plugin/issues) 提交问题或改进建议。
- **提问建议附上**：
  1. 触发场景（私聊 / 群聊、当前档位与人格模式，可贴 `大肥鱼 设置 高级` 的输出）；
  2. LangBot 插件运行容器（`langbot_plugin_runtime`）的相关报错日志片段；
  3. 复现步骤与期望行为。
- ⚠️ **安全脱敏提醒**：提交日志或截图前，请务必隐去 `deepseek_api_key`、`siliconflow_api_key`、服务器公网 IP 及私人聊天隐私内容。

---

## 🎨 九、项目来源与素材声明

1. **角色设定与非官方声明**
   - 本插件中的「大肥鱼（鲸鱼娘 / Dafeiyu）」是基于 DeepSeek 社区同人拟人形象创作的**非官方爱好者同人项目**，与 DeepSeek（深度求索）官方无任何隶属、授权或商业关联。
   - 插件在对话中也严格遵守诚实底线：当被认真问及身份时，大肥鱼会坦诚说明自己是住在 DeepSeek 里的 AI 小鲸鱼娘（非官方同人角色）。

2. **上游核心思路与架构来源**
   - **活人感人设与分层记忆体系**：致敬并深度参考原版 `@dafeifish` 及 DeepSeek Harness (DSH) 社区的鲸鱼娘系列插件设计（去括号旁白、单/双气泡节奏、八章节长期档案「唯一的尺子」合并准则、七维情绪半衰期与实时粮仓）。
   - **实用群聊与多模态扩展**：群聊连续接话窗口、联网搜索、多平台链接/文件解析、多曲库点歌及偷图复用模块移植并改进自 [SuInk/Diana](https://github.com/SuInk/Diana)。
   - **微信 4.1 / 4.2 原生内存桥接能力**：PC 微信 4.x 原生语音、图片/35MB 文件接收、公众号同步、朋友圈读写赞评与好友申请接口基于 [a251231/helper-w](https://github.com/a251231/helper-w) 构建并通过 [a251231/LangBot](https://github.com/a251231/LangBot) 的 `wechatferry` 适配器接入。

3. **图片与表情包素材声明**
   - `assets/memes/` 目录下内置的 24 张大肥鱼表情包素材源自 DSH 社区 [yyh-001/dsh-meme](https://github.com/yyh-001/dsh-meme) 及大肥鱼同人社区公开分享作品，版权归原作者/画师所有，仅随本开源插件用于非商业学习交流与个人娱乐。
   - 「偷图复用」功能在聊天中动态采集的群友/好友表情包仅缓存在用户本地/私有部署实例中，不会上传至任何第三方公共图床。
   - 如任何素材原权利人认为本仓库的引用存在不妥，请通过 Issue 联系我们，我们将在第一时间核实并移除相关素材。

---

## 📄 十、许可证与致谢

### 致谢（Acknowledgements）
感谢以下开源项目与创作者为本项目提供灵感、基础框架与核心组件支持：
- **[RockChinQ/LangBot](https://github.com/RockChinQ/LangBot)**：强大易用的大模型原生即时通信机器人平台与插件运行时 SDK。
- **`@dafeifish` & DSH 社区创作者**：
  - [wxzjss/dsh-whale-girl](https://github.com/wxzjss/dsh-whale-girl)（大肥鱼基础人设）
  - [Yuuyuko-uu/dsh-feiyu-mood](https://github.com/Yuuyuko-uu/dsh-feiyu-mood)（心情与七维情绪半衰期模型）
  - [Yuuyuko-uu/dsh-fish-memory](https://github.com/Yuuyuko-uu/dsh-fish-memory)（八章节长期记忆归档算法）
  - [MeteorNOX/DeepSeek-Balance-Whale-Widget](https://github.com/MeteorNOX/DeepSeek-Balance-Whale-Widget)（DeepSeek 实时余额粮仓）
  - [yyh-001/dsh-meme](https://github.com/yyh-001/dsh-meme)（24 张大肥鱼表情包组件）
  - [Yuuyuko-uu/dsh-speak-up](https://github.com/Yuuyuko-uu/dsh-speak-up)（主动搭话机制）
- **[SuInk/Diana](https://github.com/SuInk/Diana)**：提供了优秀的群聊接话、链接/文档解析、点歌与表情包复用的工程范本。
- **[a251231/helper-w](https://github.com/a251231/helper-w)**：提供了稳定强大的 Windows 微信 4.1 / 4.2 C++ 原生内存桥接基础。
- **[DeepSeek](https://www.deepseek.com/) & [SiliconFlow](https://siliconflow.cn/) & [FunAudioLLM/SenseVoice](https://github.com/FunAudioLLM/SenseVoice)**：提供高性价比的 `deepseek-flash` 原生多模态大模型、`SenseVoiceSmall` 语音情感听感识别与 `CosyVoice2` 语音合成能力。

### 许可证（License）
本项目代码基于 **MIT License** 开源；所引用的第三方库、同人角色形象及表情包素材分别遵循其各自原有的开源协议与版权条款，严禁将本项目内的同人角色与表情包素材用于任何商业售卖或违法违规用途。
