[English](README.md) · [架构](docs/ARCHITECTURE.md) · [客户端](docs/CLIENT.md) · [接口](docs/TEAM_INTERFACES.md)

# Yining: Ever With You

*Every moment with you becomes a part of her.*

交往一周年，沈以寧第一次邀请你到她家。把准星停在桌上的书上，听她讲一段往事。结束今天再来，试着说出是谁送的书，或问她「後來呢？」。

**0.1.0 · Windows x64 桌面原型**。同一播放器提供桌面交互、模拟射线与实验性 OpenXR 模式。仓库包含 Unity 工程、完整 VRM 和本地 Python 服务。

## 在 Windows 上体验

准备 Git、PowerShell 5.1 或 7、Python 3.10（实测 3.10.11）、已激活的 Unity **6000.7.0f1** 和 Windows Standalone 模块。首次还原包需要网络。使用前阅读[模型授权范围](MODEL_LICENSE.md)。

```powershell
git clone https://github.com/ZincDYX/Yining-Ever-With-You.git
Set-Location Yining-Ever-With-You
.\scripts\setup.ps1
.\scripts\setup-voice.ps1
.\scripts\unity.ps1 build
.\scripts\play.ps1
```

非 Hub 默认安装路径请先设置 `$env:UNITY_EDITOR` 为该版本 Unity.exe 的完整路径。批处理前关闭 Editor。场景、Prefab、动画和组件均已提交。再次体验只需最后一行。语音环境额外使用 Python 3.13，首次运行会下载 Whisper base。若只打字，可跳过语音安装并在启动器取消麦克风。选择本机或远端 OpenAI 兼容模型，测试后点击「启动模型与游戏」，保持窗口开启。Agent 使用 8765 端口。关闭窗口会停止由它启动的服务，外部服务仍由原进程管理。

- **T** 输入，Enter 发送。按顺序试「我喜歡烏龍茶」「推薦喝什麼」「我們約好在遊戲裡一起看書」「一起看第一本書吧」「切換燈」。重启两端后问「上次看了什麼書？」。再说「我現在更喜歡紅茶」，重复推荐请求。
- WASD 移动，右键拖动，Home 回桌前，左键选中物品后八秒内可说「看看那個」。F2 管理记忆，Esc 打断或打开菜单。**按住 V 说话**，松开后校对，点「送出」或 Enter。默认使用[本机 Whisper](docs/ASR.md) 和 [Windows 普通话朗读](docs/CLIENT.md)。[Azure 台湾华语](docs/TTS.md) 需单独启用，会向 Azure 发送要朗读的台词。
- `.\scripts\play.ps1 -Sim` 或 F6 启用准星和空格选择。`.\scripts\play.ps1 -XR` 尝试启动 PCVR。预期右手扳机选中、握把说话，左摇杆转向、主键菜单。头显与手柄尚未实机验证。
- 纯文本可运行 `.\scripts\start-agent.ps1 -Cli`，使用独立模拟房间和存档，支持 `/list`、`/clear`、`/quit`。编辑器联调时，窗口一执行 `.\scripts\start-agent.ps1`，窗口二执行 `.\scripts\unity.ps1 open`，打开 `Assets/Scenes/YiningDemo.unity` 后 Play。人物单独验收用 `CharacterTest.unity`。必要时 `.\scripts\unity.ps1 prepare` 补齐配置，手调前先备份。

## 一周年与下一次约会

构建后可双击 [scripts/play.cmd](scripts/play.cmd)。在序章点「開始約會」。准星连续对准同一物件约 2.4 秒，或者直接点击、用手柄指向。相机朝向代替眼动。注视只触发介绍，台灯需要明确开关指令。按「結束今天」确认收尾，再选择「下一次約會」。退出重进会延续原进度。

可以先说「我們約好下次一起看書」，当天不打开书。下次她会记得还没履行的约定。听完第一本书的介绍后，试试「再講一次」「第一本書是誰送的？」「這本書是你姊姊送的」。这些是脚本示例，作者定稿后可替换。小模型可能误解否定、暗示和说话者。结局和隔夜变化见[心理说明](docs/PSYCHOLOGY.md)。

## 以寧手记

完成 setup 后双击 [scripts/studio.cmd](scripts/studio.cmd)，保留启动窗口。创作台与口述共用 http://127.0.0.1:8768/ ，8766 留给游戏语音识别。项目定稿仍在同一个文件。旧版浏览器草稿可通过「文件」导出再恢复，或在关闭旧页面、识别服务和创作台后台后，用原来的浏览器配置运行 [迁移助手](scripts/migrate-studio.cmd)。助手仅在本机浏览器内复制旧草稿，保留原件，遇到新版已有草稿会停止。迁移完成后再启动创作台和语音服务。

1. 用「约会预演」对比八种情境。数值来自本地心理模块在固定条件下的计算，物件互动使用模拟观察。
2. 把想采用的题目标成「已定稿」，点「保存定稿」检查并写入 [config/story.json](config/story.json)。只改手记不会撤下旧版，需在「查看或撤下已有定稿」中明确撤下。Agent 在下次请求读取更新。
3. 「导出团队版」可给 A、B、C 审阅。需要发布时，在已有远端的个人 `feat/` 分支双击 [scripts/sync-story.cmd](scripts/sync-story.cmd)，核对公开差异后输入 `PUSH`。仅提交定稿文件。请勿写入真实隐私。其他成员拉取同一分支，或等 PR 合并后更新主线。

### 口述、润色和设定检查

在题目下点「口述」，允许麦克风，点「开始说话」。Windows 仓库版安装语音环境后优先使用本机 Whisper，也可切换到 Windows 离线中文听写，每段最多 45 秒，停止后等待转写。请核对同音字、数字与代词。没有中文识别器时可选浏览器听写，浏览器可能向其服务商发送音频。口述原文保存在此浏览器和私人备份，点「采用」才写进本题草稿。旧版页面请先备份并关闭，避免旧版保存时丢失新增的口述原文。

- 「本机整理」处理标点与部分重复。「设定检查」在自动保存后核对手记，另列项目定稿的疑点和补写建议。它依赖有限的文本线索，可能漏报或误报。
- 希望让 Codex 帮忙审稿时，可在「设定检查」中选「留一份给 Codex 审阅」，逐条勾选正文。文件写到仓库外的 `../big_proj/仓库名/创作台审阅稿.json`，未加密，下一次会替换。然后在当前对话里请它读取审阅稿。保存文件不会自动唤起 Codex。
- 如需模型润色和深度审阅，先在 [model.cmd](scripts/model.cmd) 勾选加密保存并测试连接，在「设定检查 → 项目定稿」中重新检测。也可在启动创作台前设置 chat 环境变量。模型润色经确认只发送本题工作区的文字和字段名。深度审阅只使用项目定稿。开启「本页每次保存定稿后自动送审」后，每次写入定稿会调用一次模型，刷新后需重新开启。可能产生费用，模型结论仅供作者参考。

## 使用大模型约会

完成 setup 和 Windows 构建后，双击 [scripts/model.cmd](scripts/model.cmd)。[play.cmd](scripts/play.cmd) 也打开同一个连接窗口。请先关闭之前的 8765 Agent。预先在本机核实监听进程的身份。

1. 填服务商的 Base URL、模型 ID 和 API Key。支持根地址、含 `/v1` 的地址或完整 `/chat/completions` 地址。外部地址要求 HTTPS，本机回环可用 HTTP。更换地址会清空密钥输入框。
2. 点「测试连接」会以虚构的乌龙茶偏好和默认角色发起最多三次请求，可能计费。测试结果会区分接口成功与记忆引用。若提示参数不兼容，按服务商文档选择严格 JSON Schema、JSON 对象或纯文本 JSON，必要时勾选旧版 `max_tokens`。每次只尝试选定的参数。
3. 点「启动模型与游戏」，确认数据范围并保留窗口。按 T 随意输入。可以说「一进饮料店我总是点红茶」，结束当天，下次问「照老样子，你会给我挑哪杯？」。模型效果依实际服务而异。`chat:模型名` 表示本轮已使用模型，`fallback:原因` 表示本轮失败并保留原记忆。注视或指向会将目标和场景上下文用于生成和审核，可能产生两次调用费用。

默认使用独立存档 `runtime/chat.sqlite3`。勾选沿用存档才使用 `runtime/local.sqlite3`。可选的生活细节会在本地保存不超过 64 字的玩家原话片段。关闭该选项后停止新增和召回这些片段，F2 可删除既有记录。普通偏好和事件仍按[记忆设计](docs/MEMORY.md)处理。模型会收到本轮文字、同一会话最近至多四轮对话、相关记忆、部分角色定稿、场景和心理状态。请勿输入真实隐私。服务商可能保留请求。

默认不保存密钥。勾选保存后，在测试或启动时使用 Windows 当前账户的 DPAPI 加密连接资料，保存在忽略的 `runtime/model.windows.dpapi`。有权限以相同用户运行的程序仍可能解密。可在窗口中清除。不要提交密钥、连接文件或存档。

如果电脑已安装 Ollama，可以在本机 `runtime/local-ollama.json` 写入两个字段。`model` 填已安装的模型 ID，`models` 填 Ollama 模型目录的绝对路径。没有已保存的连接或环境变量时，启动器会预填这个本机模型，测试或启动时才按需启动独立的 11439 服务。若这个本机模型把单项偏好说成了自己的，启动器允许一次额外的本地重写，随后重新检查归属和引用。远程连接不会为此重试。权重与个人路径不会进入仓库。纯 CPU 运行小模型也可能需要一分钟以上。演示前请先测耗时，必要时改用更快的兼容服务。

## 记忆与隐私

```text
玩家输入与六个物体 → FastAPI → 过滤来源与时效 → 事件评价 → 行为规划
          ↑                        ↑                    ↓
  角色、字幕与场景动作 ← 目标校验 ← 模型提议与证据核验
          └──── 实际结果和共同参与证据 → SQLite → 下次会话
```

沈以寧是虚构成年角色。稳定人格、关系状态和短期情绪按事件更新，纠错和删除可重算贡献。共同经历需要有效结果与参与证据。测试房间以可见性近似共同参与，无法证明玩家实际注视。灯光在重载场景后重置。[角色设定](config/character.json) · [心理机制](docs/PSYCHOLOGY.md) · [记忆](docs/MEMORY.md) · [代码与边界](docs/ARCHITECTURE.md)。

游戏需要语言模型。每轮文字或语音转写都交给模型理解。程序用检索到的记忆预演三层心理变化，模型生成对白，再单独核验引用、说话者和动作意愿。失败会显示原因，不会自动重试。固定回复仅供开发基准测试。详见[架构与局限](docs/ARCHITECTURE.md)。命令行也可用[环境变量](.env.example)，文件不会自动加载。以已有的本机兼容服务为例，按实际监听地址填写。

```powershell
$env:YINING_PROVIDER = 'chat'
$env:YINING_CHAT_URL = 'http://127.0.0.1:11434/v1/chat/completions'
$env:YINING_MODEL = Read-Host 'Installed model ID'
.\scripts\start-agent.ps1
```

确认前台服务身份与配置后，在另一个窗口运行 `.\scripts\play.ps1 -NoAgent`。需要鉴权时通过安全环境注入 `YINING_API_KEY`，不要写入 Unity。远程 HTTPS 服务可能收到本轮输入、相关记忆、状态与物品 ID，发送前先获同意。仅在可信本机使用回环服务。`runtime/` 中的 SQLite 未加密。F2 可更正偏好、二次确认删除或清空，Esc 菜单可重设整个存档。删除无法覆盖外部服务和已备份副本。

## 开发与排障

- [Unity 工程](unity/Yining-Ever-With-You) 使用 URP 17.7.0、Input System 6.7.0、UniVRM v0.131.5、OpenXR 1.19.0、XR Management 6.0.0 和 XRI 3.7.0。[Agent](agent/src/yining_agent) 使用 FastAPI、Pydantic、Uvicorn 与 HTTPX，[版本已锁定](agent/requirements.txt)。
- [配置](config) · [协议](protocols) · [人物组件](docs/CHARACTER.md) · [桌面与 XR](docs/CLIENT.md) · [场景设定](config/scenario.json)。
- 模式不匹配时，前台用 Ctrl+C 停旧服务，后台先在资源监视器核实 PID 与 8765 监听归属。没有头显请用桌面模式，没有密钥可用已经安装的本地兼容模型。遇 Burst 管道超时，先关闭该 Editor，检查 Hub 授权和包解析，再用相同版本重试并查 `runtime/build.log`。保留原工程和包锁文件。

## 贡献和署名

每位成员从最新的 `main` 为自己的任务创建独立功能分支。请将示例中的 `feat/voice-input` 换成实际分支名。

```powershell
git switch main
git pull --ff-only
git switch -c feat/voice-input
```

修改场景或语音组件前请阅读[接口与接入步骤](docs/TEAM_INTERFACES.md)。完成后向 `main` 提交 Pull Request，附测试复现步骤和素材许可，避免提交个人数据。

角色原案 © 2026 锌镉。双丸子头蝴蝶结改自 [mioha3](https://mioha3.booth.pm/) 的 [Winter Accessory Set](https://booth.pm/zh-cn/items/7828035)。团队同意公开源代码，通用复用许可待定。完整模型按独立条款发布，扮演权限受限，头饰不得拆分再发行。[代码范围](LICENSE) · [模型条款](MODEL_LICENSE.md) · [第三方署名与授权](THIRD_PARTY_ASSETS.md)。
