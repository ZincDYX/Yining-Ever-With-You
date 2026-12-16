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
.\scripts\unity.ps1 build
.\scripts\play.ps1
```

非 Hub 默认安装路径请先设置 `$env:UNITY_EDITOR` 为该版本 Unity.exe 的完整路径。批处理前关闭 Editor。场景、Prefab、动画和组件均已提交。再次体验只需最后一行。启动器在 8765 端口留下供下次访问的本机规则服务，首次启动打印 PID。

- **T** 输入，Enter 发送。按顺序试「我喜歡烏龍茶」「推薦喝什麼」「我們約好在遊戲裡一起看書」「一起看第一本書吧」「切換燈」。重启两端后问「上次看了什麼書？」。再说「我現在更喜歡紅茶」，重复推荐请求。
- WASD 移动，右键拖动，Home 回桌前，左键选中物品后八秒内可说「看看那個」。F2 管理记忆，Esc 打断或打开菜单。**V 为模拟转录**，默认为固定文本与测试音。可在服务未启动时用 `.\scripts\play.ps1 -LocalVoice` 体验 [Windows 普通话合成](docs/CLIENT.md)。
- `.\scripts\play.ps1 -Sim` 或 F6 启用准星和空格选择。`.\scripts\play.ps1 -XR` 尝试启动 PCVR。预期右手扳机选中、握把说话，左摇杆转向、主键菜单。头显与手柄尚未实机验证。
- 纯文本可运行 `.\scripts\start-agent.ps1 -Cli`，使用独立模拟房间和存档，支持 `/list`、`/clear`、`/quit`。编辑器联调时，窗口一执行 `.\scripts\start-agent.ps1`，窗口二执行 `.\scripts\unity.ps1 open`，打开 `Assets/Scenes/YiningDemo.unity` 后 Play。人物单独验收用 `CharacterTest.unity`。必要时 `.\scripts\unity.ps1 prepare` 补齐配置，手调前先备份。

## 一周年与下一次约会

构建后可双击 [scripts/play.cmd](scripts/play.cmd)。在序章点「開始約會」。准星连续对准同一物件约 2.4 秒，或者直接点击、用手柄指向。相机朝向代替眼动。注视只触发介绍，台灯需要明确开关指令。按「結束今天」确认收尾，再选择「下一次約會」。退出重进会延续原进度。

可以先说「我們約好下次一起看書」，当天不打开书。下次她会记得还没履行的约定。听完第一本书的介绍后，试试「再講一次」「第一本書是誰送的？」「這本書是你姊姊送的」。这些是脚本示例，作者定稿后可替换。规则模式按有限句式识别，无法判断所有自然语言的含义。结局和隔夜变化见[心理说明](docs/PSYCHOLOGY.md)。

## 以寧手记

完成 setup 后双击 [scripts/studio.cmd](scripts/studio.cmd)，保留启动窗口。创作台在本机 8766 端口打开。浏览器草稿和旧的离线网页分开保存。换入口前先下载私人备份，再在新入口通过「文件」恢复。

1. 用「约会预演」对比八种情境。数值来自本地心理模块在固定条件下的计算，物件互动使用模拟观察。
2. 把想采用的题目标成「已定稿」，点「保存定稿」检查并写入 [config/story.json](config/story.json)。只改手记不会撤下旧版，需在「查看或撤下已有定稿」中明确撤下。Agent 在下次请求读取更新。
3. 「导出团队版」可给 A、B、C 审阅。需要发布时，在已有远端的个人 `feat/` 分支双击 [scripts/sync-story.cmd](scripts/sync-story.cmd)，核对公开差异后输入 `PUSH`。仅提交定稿文件。请勿写入真实隐私。其他成员拉取同一分支，或等 PR 合并后更新主线。

## 记忆与隐私

```text
玩家输入与六个物体 → FastAPI → 过滤来源与时效 → 事件评价 → 行为规划
          ↑                        ↑                    ↓
  角色、字幕与场景动作 ← 目标校验 ← 规则或可选模型的提议
          └──── 实际结果和共同参与证据 → SQLite → 下次会话
```

沈以寧是虚构成年角色。稳定人格、关系状态和短期情绪按事件更新，纠错和删除可重算贡献。共同经历需要有效结果与参与证据。测试房间以可见性近似共同参与，无法证明玩家实际注视。灯光在重载场景后重置。[角色设定](config/character.json) · [心理机制](docs/PSYCHOLOGY.md) · [记忆](docs/MEMORY.md) · [代码与边界](docs/ARCHITECTURE.md)。

默认 `mock:rules-v1` 离线运行。自由对话可选兼容 Chat Completions 且支持 JSON 的服务，涉及证据的明确分支继续本地处理。真实模型效果未知。[环境变量模板](.env.example) 不会自动加载。以已有的本机兼容服务为例，按实际监听地址填写。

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
- 模式不匹配时，前台用 Ctrl+C 停旧服务，后台先在资源监视器核实 PID 与 8765 监听归属。没有头显请用桌面模式，没有密钥请用默认规则。遇 Burst 管道超时，先关闭该 Editor，检查 Hub 授权和包解析，再用相同版本重试并查 `runtime/build.log`。保留原工程和包锁文件。

## 贡献和署名

每位成员从最新的 `main` 为自己的任务创建独立功能分支。请将示例中的 `feat/voice-input` 换成实际分支名。

```powershell
git switch main
git pull --ff-only
git switch -c feat/voice-input
```

修改场景或语音组件前请阅读[接口与接入步骤](docs/TEAM_INTERFACES.md)。完成后向 `main` 提交 Pull Request，附测试复现步骤和素材许可，避免提交个人数据。

角色原案 © 2026 锌镉。双丸子头蝴蝶结改自 [mioha3](https://mioha3.booth.pm/) 的 [Winter Accessory Set](https://booth.pm/zh-cn/items/7828035)。团队同意公开源代码，通用复用许可待定。完整模型按独立条款发布，扮演权限受限，头饰不得拆分再发行。[代码范围](LICENSE) · [模型条款](MODEL_LICENSE.md) · [第三方署名与授权](THIRD_PARTY_ASSETS.md)。
