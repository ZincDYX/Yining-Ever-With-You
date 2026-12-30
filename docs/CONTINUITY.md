# 以宁如何把一次交谈带到下一次见面

这个版本主要验证一个问题。玩家隔天回来，说同一句话，以宁会不会因为两人先前的不同经历，作出有依据、能被玩家察觉的不同选择？

## 试用

在仓库根目录运行 `.\Start.cmd -Continuity`，选择「流式对话 SSE」。服务需要支持严格 JSON Schema。第一次对照建议用独立新档。要验证跨次保存原话、个人资料和话题意向，请自行勾选允许记住人物、物品、计划和摘录的选项。它允许保存并向所选模型发送相应内容。启动参数不会替你授权。

普通启动和 `-Grounded` 仍可用。切换入口会改变新回合的处理方式，已经写入存档的记录仍在。用不同档做对照可以避免先前的对话影响结果。通过启动器「导出最近耗时」检查文字或语音回合的 `review_path`。新对话路径应为 `continuity`，需要实际操作物品的请求会转给场景流程。

## 在一次交谈里发生什么

[快照](../agent/src/yining_agent/episode_flow.py)同时读取角色当前状态、按授权和日期筛选的记忆、实际说完的话以及房间感知。[话题选择](../agent/src/yining_agent/continuity.py)把玩家刚说的内容、正在关注的物件、上一句玩家输入依次与有效记录比较，最多提示三条词语相关的记忆。它也标出同一物件的真实经历、尚未处理的事件和以宁想再聊的事。词语相近只提供线索。演员可以放下这个话题，核验者仍需判断引用、人物和时间是否正确。当前只做字词关联，换成完全不同的说法时仍可能漏掉。

[对话生成](../agent/src/yining_agent/grounded.py)先输出听到时的表情、引用和台词，再输出表演细节与可选的后续兴趣。回答个人资料时可以省掉问题里已经说过的谓语。[独立核验](../agent/src/yining_agent/grounded_review.py)会同时检查原值、限定条件、归属和后面的感受。台词可以自然地谈到她自己的愿望。提议不证明已完成，台词和模型猜想不能写成玩家说过的话。

获得授权后，玩家明确说过的犹豫或心动可以作为一条可引用的发言保存。它有独立的来源，原话超过 96 字不会截短保存。她当时的心理变化另存，推测仍会过期。仅凭这条发言不能认定玩家采取了行动、欠她一次道歉或已经违约。删除发言或对应推测会清除关联记录。

以宁可以对一条明确的来源留下好奇、分享或重新靠近的意愿。来源只能是本轮唯一的引用，或没有引用时本轮唯一的新记录。意愿不保存新台词，不授权行动。每次在最近 24 个有完整播放回执的回合中重建最多 3 条，重新检查来源仍可见、有效、未被更正。后来再次完整说到同一条记忆，就结束旧意愿。被否决的草稿、替补台词和没听完的话都不会形成新的意愿。

玩家没开口时，原有主动决策器可以等待、看向某处、邀请或搭话。经确认的安静请求仍然有效、上一次主动发言还在播放，或玩家没有接话且感知没有变化时，系统直接等待，不再请求模型。实际递物仍交给场景处理。感知改变只允许重新考虑是否行动。

## 对照验证

以下离线测试使用临时 SQLite、真实 API、模拟模型和无声语音替身。它们能检查数据、时序和回执，不能判断台词是否动人。

```powershell
.venv/Scripts/python.exe -m pytest -q agent/tests/test_continuity_runtime.py agent/tests/test_continuity_statements.py agent/tests/test_continuity_recall.py
.venv/Scripts/python.exe -m pytest -q -s agent/tests/test_continuity_runtime.py -k one_worker_queue
.venv/Scripts/python.exe -m pytest -q evaluation/scripts/test_continuity_report.py
```

真实交互对照使用[双轨输入与评阅规则](../evaluation/scripts/continuity_pairs.json)。需先准备 Windows 播放器和已配置的测试模型，模型调用可能计费。脚本用虚构玩家、独立数据库和字幕，开启测试档的摘录授权。输出包含对话和诊断，只放在仓库外。以下示例在新的 PowerShell 窗口中运行，模型连接由进程环境提供。

```powershell
$env:YINING_PROVIDER = "chat"
$env:YINING_OUTPUT = "live"
$env:YINING_AGENT_RUNTIME = "continuity"
$env:YINING_LIVE_FORMAT = "json_schema"
$env:YINING_STREAM_REVIEWS = "1"
foreach ($arm in "print-A","print-B","permission-A","permission-B") {
    foreach ($day in 1,2) {
        .venv/Scripts/python.exe evaluation/scripts/course.py "../experiment/$arm" paired FullSystem $day --pair $arm
        if ($LASTEXITCODE) { throw "Visit failed" }
    }
}
```

组内第二天输入相同。先隐藏组名和第一天的内容，请评阅者依据第二天的选择、停顿或邀请猜测前情，记下无法区分的情况，再核实是否答对直接追问。单独统计无回复、重复追问和错误归属。新情境可替换词汇、人物或场景，预期只供评阅，不能送入角色请求。

## 如何读延迟

支持提前播放的客户端使用本机回环模型时，先让生成与核验取得推理资源，再做个人资料和心理读取。远端默认并行。两种路径都可以先在本地预合成，只有完整输出与独立核验一致、引用仍有效时才能放行。单槽模拟给两次后台读取各加 80 毫秒，检查核验是否被它们阻塞。回环地址只是单槽服务的近似判断，多并发本地服务可能因此推迟记忆处理。

服务端的 `oral_draft_ms`、`voice_requested_ms`、`oral_review_ms`、`oral_release_ms` 从对话生成开始计时，分别表示草稿、请求预合成、完成核验、放行。整轮 `elapsed_ms` 还包括检索和状态提交。放行时间和播放器启动时间都不能证明有声音。

对已有的 Unity 语音探针目录运行 `.venv/Scripts/python.exe evaluation/scripts/continuity_report.py <目录>`。每份目录包含 `dayN.log` 和可选的 `dayN.json`。报告按天核对完整退出，分开统计从 Unity 提交到首个有效 PCM、音源信号或仅有播放器启动的耗时。中位数和 P90 只用有观测的样本，两秒覆盖率分母包含同一测量方式下未回复的有效提交。中断和未闭合的天另列。字幕对照没有首声数据，PCM 探针也无法测量物理扬声器延迟。
