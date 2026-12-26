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
- WASD 移动，右键拖动，Home 回桌前，看向物品约 2.4 秒听介绍。点击饮料或书拿起，靠近点击以宁递出，点别处放回。按 T 打字，F4 切换麦克风。F2 管理记忆，Esc 打断或打开菜单。**按住 V 说话**，松开后校对，点「送出」或 Enter。默认使用[本机 Whisper](docs/ASR.md) 和 [Windows 普通话朗读](docs/CLIENT.md)。[Azure 台湾华语](docs/TTS.md) 需单独启用，会向 Azure 发送要朗读的台词。
- `.\scripts\play.ps1 -Sim` 或 F6 启用准星和空格选择。`.\scripts\play.ps1 -XR` 尝试启动 PCVR。左摇杆移动，按下坐到近处的床或椅子，再按站起。右摇杆左右拨动转 30°，X 开菜单。右手扳机选择、握把说话。A 拿取或放回，左扳机递出，B 复位。头显与手柄尚未实机验证。
- 纯文本可运行 `.\scripts\start-agent.ps1 -Cli`，使用独立模拟房间和存档，支持 `/list`、`/clear`、`/quit`。编辑器联调时，窗口一执行 `.\scripts\start-agent.ps1`，窗口二执行 `.\scripts\unity.ps1 open`，打开 `Assets/Scenes/YiningDemo.unity` 后 Play。人物单独验收用 `CharacterTest.unity`。必要时 `.\scripts\unity.ps1 prepare` 补齐配置，手调前先备份。

## 一周年与下一次约会

构建后可双击 [scripts/play.cmd](scripts/play.cmd)。在序章点「新遊戲」。准星连续对准同一物件约 2.4 秒，或者直接点击、用手柄指向。相机朝向代替眼动。注视只触发介绍，台灯需要明确开关指令。按「結束今天」确认收尾，再选择「下一次約會」。

主菜单和游戏内的「選單」（Esc）都能打开「新遊戲」或「讀取存檔」。在已有进度的档上选「新遊戲」，确认资料后会创建独立存档。桌面版可点击名字框使用 Windows 中文输入法，也可按「貼上」。建议用昵称，模型会收到玩家资料。每份存档的称呼、性别、记忆、心理状态和约会进度相互独立。读档会重新载入房间，再按「繼續約會」进入。重新启动后，主菜单默认显示启动器指定的档，其他档从「讀取存檔」选择。

可以先说「我們約好下次一起看書」，当天不打开书。下次她会记得还没履行的约定。听完第一本书的介绍后，试试「再講一次」「第一本書是誰送的？」「這本書是你姊姊送的」。这些是脚本示例，作者定稿后可替换。小模型可能误解否定、暗示和说话者。部分结局有第一人称持刀逼近和突然切黑。确认结束约会前可以返回。结局和隔夜变化见[心理说明](docs/PSYCHOLOGY.md)。

## 房间与语音联动

开始约会后，以宁从门口走到床边坐下。按 **C** 坐书桌椅，**B** 坐床边，**E** 起身回到原位置。按 **F** 邀请她一起走，再按一次停止。也可点右侧按钮。移动中会检查导航路线和两人间距，留出通道再邀请她靠近。

两人都落座后，她会感知距离和一起坐了多久。每次约会有一次机会让这段相处改变亲近感，方向和程度由模型判断。要跨天记住生活细节，请在模型启动时选择允许保存原话摘录。

打开已配置的 `Assets/Scenes/YiningDemo.unity`。以寧的卧室里有靠窗的床、漫画书架、绘图桌和唱片柜。桌上的六件物品保留原来的互动和记忆编号。固定陈设可供对话引用，暂时没有单独的交互动作。AI Navigation 2.0.17 按家具碰撞体生成行走区域。导入项目后直接构建。旧的 Rebuild Demo 菜单会重建初始房间，不能用它还原本场景。

- 物品介绍有两种入口。空闲时直接指向或持续注视，录音时则先按住 V 或右握把，再指向目标。松开时锁定选中的物品，确认框显示的名称才是本轮语音指代。锁定在 30 秒后失效，不会改绑新瞄准的物品。
- 试着问「我指的是哪一杯？」或明确请她开灯。目标超出近身范围时，以寧会先寻找一条不穿过玩家的路径。到位后重新检查物品和遮挡，动作完成后才报告成功。
- `.\scripts\play.ps1 -XR -StickTravel` 仍可使用。新版默认允许摇杆走动，选 `-XR -RoomScaleOnly` 可关闭。无头显可用 `-Sim` 并按 I、J、K、L 体验网格内移动。
- 游戏运行时加载 [一周年剧本](config/story.json)。角色在清华读大三，旧书摊缺失的第六卷属于开场前史。游玩中是否听过物品故事由当前存档记录。

- 按 M 或选取漫画打开画稿，用左右键或翻页按钮阅读。第二页留白处可以告诉她想保留还是重画，确认后的建议会改变下次约会的版本。只看不说不会选版本。按住 V 可以打断她并说话。

## 使用大模型约会

完成 setup 和 Windows 构建后，双击 [scripts/model.cmd](scripts/model.cmd)。[play.cmd](scripts/play.cmd) 也打开同一个连接窗口。请先关闭之前的 8765 Agent。预先在本机核实监听进程的身份。

1. 填服务商的 Base URL、模型 ID 和 API Key。支持根地址、含 `/v1` 的地址或完整 `/chat/completions` 地址。外部地址要求 HTTPS，本机回环可用 HTTP。更换地址会清空密钥输入框。
2. 点「测试连接」会以虚构的乌龙茶偏好和默认角色发起最多三次请求，可能计费。测试结果会区分接口成功与记忆引用。若提示参数不兼容，按服务商文档选择严格 JSON Schema、JSON 对象或纯文本 JSON，必要时勾选旧版 `max_tokens`。每次只尝试选定的参数。
3. 点「启动模型与游戏」，确认数据范围并保留窗口。按 T 随意输入。可以说「一进饮料店我总是点红茶」，结束当天，下次问「照老样子，你会给我挑哪杯？」。模型效果依实际服务而异。`chat:模型名` 表示本轮已使用模型，`fallback:原因` 表示本轮未能交付台词。若 trace.phase 为 input_only，已独立核准的输入仍可入档。选择「流式对话 SSE」并确认 /health 的 flow 为 episodes。每轮通常调用四次模型，争议复核、重读和改写会产生额外调用。前景约会中，注视、指向和安静等待也可能触发计费请求。她可以等待、看向物件、邀请看画稿或主动开口。

默认使用独立存档 `runtime/chat.sqlite3`。勾选沿用存档才使用 `runtime/local.sqlite3`。勾选保存生活摘录会在本地记录不超过 96 字的玩家原话片段，包括核对过的关系陈述，以及角色的推测和打算。关闭该选项后停止新增和召回这些片段，F2 可删除既有记录。普通偏好和事件仍按[记忆设计](docs/MEMORY.md)处理。模型会收到本轮文字、本次约会近期至多十二轮对话和六段更早的原话摘录、相关记忆、部分角色定稿、场景和心理状态。请勿输入真实隐私。服务商可能保留请求。

默认不保存密钥。勾选保存后，在测试或启动时使用 Windows 当前账户的 DPAPI 加密连接资料，保存在忽略的 `runtime/model.windows.dpapi`。有权限以相同用户运行的程序仍可能解密。可在窗口中清除。不要提交密钥、连接文件或存档。

如果电脑已安装 Ollama，可以在本机 `runtime/local-ollama.json` 写入两个字段。`model` 填已安装的模型 ID，`models` 填 Ollama 模型目录的绝对路径。没有已保存的连接或环境变量时，启动器会预填这个本机模型，测试或启动时才按需启动独立的 11439 服务。若这个本机模型把单项偏好说成了自己的，启动器允许一次额外的本地重写，随后重新检查归属和引用。新版互动允许对未通过审查的答复重写一次。权重与个人路径不会进入仓库。纯 CPU 运行小模型也可能需要一分钟以上。演示前请先测耗时，必要时改用更快的兼容服务。

## 记忆与隐私

```text
玩家输入与六个物体 → FastAPI → 过滤来源与时效 → 事件评价 → 行为规划
          ↑                        ↑                    ↓
  角色、字幕与场景动作 ← 目标校验 ← 模型提议与证据核验
          └──── 实际结果和共同参与证据 → SQLite → 下次会话
```

沈以寧是虚构成年角色。稳定人格、关系状态和短期情绪按事件更新，纠错和删除可重算贡献。共同经历需要有效结果与参与证据。测试房间以可见性近似共同参与，无法证明玩家实际注视。灯光在重载场景后重置。[角色设定](config/character.json) · [心理机制](docs/PSYCHOLOGY.md) · [记忆](docs/MEMORY.md) · [代码与边界](docs/ARCHITECTURE.md)。

游戏需要语言模型。每轮文字或语音转写都交给模型理解。程序用检索到的记忆预演三层心理变化，模型生成对白，再单独核验引用、说话者和动作意愿。核验不通过时可改写一次。最终失败会显示原因，未通过的台词和动作不会算作已执行。固定回复仅供开发基准测试。详见[架构与局限](docs/ARCHITECTURE.md)。命令行也可用[环境变量](.env.example)，文件不会自动加载。以已有的本机兼容服务为例，按实际监听地址填写。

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
