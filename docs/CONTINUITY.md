# 以宁如何把一次交谈带到下一次见面

这个版本主要验证一个问题。玩家隔天回来，说同一句话，以宁会不会因为两人先前的不同经历，作出有依据、能被玩家察觉的不同选择？

## 试用

在仓库根目录运行 `.\Start.cmd -Continuity`，选择「流式对话 SSE」。服务需要支持严格 JSON Schema。第一次对照建议用独立新档。要验证跨次保存原话、个人资料和话题意向，请自行勾选允许记住人物、物品、计划和摘录的选项。它允许保存并向所选模型发送相应内容。启动参数不会替你授权。

普通启动和 `-Grounded` 仍可用。切换入口会改变新回合的处理方式，已经写入存档的记录仍在。用不同档做对照可以避免先前的对话影响结果。通过启动器「导出最近耗时」检查文字或语音回合的 `review_path`。新对话路径应为 `continuity`，需要实际操作物品的请求会转给场景流程。

## 在一次交谈里发生什么

[快照](../agent/src/yining_agent/episode_flow.py)同时读取角色当前状态、按授权和日期筛选的记忆、实际说完的话以及房间感知。[话题选择](../agent/src/yining_agent/continuity.py)把玩家刚说的内容、正在关注的物件、上一句玩家输入依次与有效记录比较，最多提示三条词语相关的记忆。它也标出同一物件的真实经历、尚未处理的事件和以宁想再聊的事。词语相近只提供线索。演员可以放下这个话题，核验者仍需判断引用、人物和时间是否正确。当前只做字词关联，换成完全不同的说法时仍可能漏掉。

[对话生成](../agent/src/yining_agent/grounded.py)先输出听到时的表情、引用和台词，再输出表演细节与可选的后续兴趣。回答个人资料时可以省掉问题里已经说过的谓语。[独立核验](../agent/src/yining_agent/grounded_review.py)会同时检查原值、限定条件、归属和后面的感受。台词可以自然地谈到她自己的愿望。提议不证明已完成，台词和模型猜想不能写成玩家说过的话。

获得授权后，玩家明确说过的犹豫或心动可以作为一条可引用的发言保存。若关系读取给出了可信候选（置信度大于 0.5），[发言核对](../agent/src/yining_agent/grounded_affect.py)会再检查原文、说话人、对象、否定、转述及假设。原话超过 96 字不会截短保存。低于心理推断门槛时允许单独留下原话，诊断为 `testimony_only`，用 `input_receipt.testimony_recorded` 核对实际提交。心理评分另存，推测仍会过期。仅凭这条发言不能认定玩家采取了行动、欠她一次道歉或已经违约。没有提名候选、对象含糊或发言未经验证时仍会漏记。删除发言或对应推测会清除关联记录。

对需要独立确认的已发生行为，若原话同时含否定和动作转折，程序可把原分句切成两段候选。独立核验根据完整语境选定肯定动作所在的片段，或放弃。程序核查片段唯一性和否定范围，保留带限定条件的完整原句。无法可靠拆分时仍可能漏记。对正向关心，独立核验另行确认玩家本人、受益者和时态，区分正在表达关心与自述已采取行动。个人资料里，句首的时间和地点可以在实际主体之前。后半句省略主语时仍须验证前文的唯一归属。

若玩家亲口讲述的关心同时获得独立核验支持，而原始评分不足以采纳心理评估，仍可按同样的授权、说话人和原话约束保留第一人称陈述。仅凭这条记录不会增加信任，也不把玩家自述的行为当作以宁亲眼所见。

### 隔天哪些事会影响她

[连续对话](../agent/src/yining_agent/continuity.py)每轮从当前有权引用的关系记录中选至多三项，把相关话题、未解决的事、后续回应和近期经历按优先级提供给对话与主动行为。每项只用本轮编号连接原话、当时想靠近或退开的程度，以及掩饰感受的倾向。最近完整播放的引用标明提及日期。再次提起不代表问题得到解决，收到道歉也不代表原谅。删除或撤回授权后，无法再从这份视图还原当时的话。

新模式在进入下一游戏日时记录 `calendar_rest`。已有模型心理评估时，瞬时情绪向人物基线回落的比例为 `recovery × (1 − persistence)`，随后持续程度乘以 `1 − recovery`。这是可调的角色设计假设。读取存档、等待服务器或反复查询状态都不会加速恢复。信任、关系顾虑和未决事项需要后续证据才会改变。历史存档里的旧过夜记录保留原先语义，事后切换运行模式也不会改变回放。

以宁可以对一条明确的来源留下好奇、分享或重新靠近的意愿。来源只能是本轮唯一的引用，或没有引用时本轮唯一的新记录。意愿不保存新台词，不授权行动。每次在最近 24 个有完整播放回执的回合中重建最多 3 条，重新检查来源仍可见、有效、未被更正。后来再次完整说到同一条记忆，就结束旧意愿。被否决的草稿、替补台词和没听完的话都不会形成新的意愿。

玩家没开口时，原有主动决策器可以等待、看向某处、邀请或搭话。经确认的安静请求仍然有效、上一次主动发言还在播放，或玩家没有接话且感知没有变化时，系统直接等待，不再请求模型。实际递物仍交给场景处理。感知改变只允许重新考虑是否行动。

### 关系事件的排序与打断

参考 [Generative Agents 的检索排序](https://github.com/joonspk-research/generative_agents/blob/main/reverie/backend_server/persona/cognitive_modules/retrieve.py#L160-L245)，以宁在话题相关性和未决事项之外，还考虑经历的重要性与时间。单次评估的重要程度取强度与相关度的乘积，随游戏日按半衰期衰减。半衰期取 1 到 4 天，依据当时的情绪持续评分。隔日以后、没有其他关联的经历要达到 1/9 才能继续参与主动排序。同一天已经听完的话题适当靠后。这些数值是角色设计参数，排序不会修改事实、重置存续时间或自动消除关系问题。

[Open-LLM-VTuber 的打断处理](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber/blob/main/src/open_llm_vtuber/conversations/conversation_handler.py#L103-L131)把已听到的部分交给角色记忆。[AIRI 的语音控制器](https://github.com/moeru-ai/airi/blob/main/packages/core-agent/src/voice/controller.ts)区分播放控制与后续通知。以宁使用已有的客户端回执，将上次回复的待确认、中断和完整播放状态同时交给生成与核验。中断后只使用已确认的前缀。未收到回执不预设玩家听到过内容，也不会把早一轮对话误当成刚刚说完的话。是否真正听清仍要靠玩家反馈。

[人称标注](../agent/src/yining_agent/viewpoint.py)只用于帮助模型理解当前说话视角。原文仍然保留，发言者不一定是行为人。引用、转述和角色切换等歧义会抑制标注。对于指代清楚的单数人称，核验器还会收到按各自视角换算后措辞一致的引用编号。条件、时间、否定、疑问仍须核对。标注不能放行台词或作为新事实写回。

同一轮里，玩家若在引文中或紧接的分句里明确撤回、纠正归属或否认对同一人的感受，系统会拒绝对应的关系记录和心理评估。检查只覆盖可识别的说法与相邻语境，不追溯修改旧存档。无关否定不应抹掉另一件事。已回应或关闭的事件仍可用于回答问题，最近一次实际提及的日期会继续参与排序，不会恢复主动续谈意愿。

对于首次提及的失约，读取器选择的动作分句可能省略了约定的内容。连续模式先用玩家本轮原文中唯一对应的完整句子做独立核验。无法确认哪一句时放弃。双方共同约定不能单独证明是谁做的。若玩家明确自述、授权摘录、独立核验通过，且评分超过 0.5 但低于 0.94，只允许在说话人和语境检查通过后保留原话。不会因此创建违约事实或扣减信任。已有关联承诺时沿用原有的关联核验。相同分句不再另外写入一条脱离上下文的个人经历。

## 对照验证

以下离线测试使用临时 SQLite、真实 API、模拟模型和无声语音替身。它们能检查数据、时序和回执，不能判断台词是否动人。

```powershell
.venv/Scripts/python.exe -m pytest -q agent/tests/test_continuity_runtime.py agent/tests/test_continuity_statements.py agent/tests/test_continuity_recall.py agent/tests/test_continuity_choices.py agent/tests/test_continuity_delivery.py agent/tests/test_continuity_ellipsis.py agent/tests/test_continuity_uncited.py agent/tests/test_grounded_scope.py
.venv/Scripts/python.exe -m pytest -q agent/tests/test_continuity_brief.py agent/tests/test_continuity_care_source.py agent/tests/test_continuity_listening.py agent/tests/test_continuity_suggestions.py agent/tests/test_viewpoint.py agent/tests/test_continuity_retractions.py
.venv/Scripts/python.exe -m pytest -q -s agent/tests/test_continuity_runtime.py -k one_worker_queue
.venv/Scripts/python.exe -m pytest -q evaluation/scripts/test_continuity_report.py
.venv/Scripts/python.exe -m pytest -q agent/tests/test_continuity_agreement_source.py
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

支持提前播放的客户端使用本机回环模型时，先让生成与核验取得推理资源，再做个人资料和心理读取。远端使用语音预合成与实时预览时，先把生成请求发给模型，首个非空响应片段到达或等待满 650 毫秒后，立即并行读取资料和心理。650 毫秒限制的是后台任务的推迟时间，不会推迟前台台词。即使生成在首个片段之前失败，也会唤醒读取任务，在剩余预算内等待核对玩家输入。没有实时预览时仍然直接并行。回环地址只是单槽服务的近似判断，多并发本地服务可能因此推迟记忆处理。

没有引用的 `now` 台词如果包含过去的时间线索或双方已经完成的动作，使用同一次独立核验来检查来源与回答中的行为人。来源必须能回到本轮的明确陈述，或符合受限的角色背景、纯态度等条件。核验可以只接受能独立答完问题的完整首句。没有明确标记的隐含往事仍可能误判。若需要重新拟答，保留获准使用的记忆、人称和时间范围，去掉表演范例，明确指出缺答、归属或依据问题，重新独立核验。

地点问题有时在问句末尾就说出了活动，回答只需说出地点。此时允许把独一的口述地点和问题中的谓语按原顺序拼回同一条资料，仍需核验主体及限定条件。多人偏好同时出现时，只有问题明确点名且能唯一确定的亲属才允许以代词送交逐项核验。不能借另一条资料补全一个人的答案。

普通口语核验用一个判定字段同时表示是否放行和证据类型。涉及归属、补引用、时态和省略时保留详细核验。若需要唯一一次重拟，新的台词字段结束后即可并行核验与预合成。原票不能沿用，只有内容和语音参数都一致时才能复用合成。尾部格式错误、字段前后不一致或证据失效时不放行。

完整回答之外，模型可以同时给出独立成立的短答 `brief`。程序只考虑从首稿开头逐字保留到完整句末的短答，拒绝改写、旁白标签及可能截断引语的片段。还须沿用同一组引用，先过本地检查再重新核验。若判定漏答或没有合适的短答，则请求另一次生成。两者共享同一次修正机会。`second_delivery` 记录采用了 `brief` 还是 `rewrite`，不保存未播放的备选台词。首稿通过时不会接着播放短答。场景操作与安全否决不走这个路径。

服务端的 `oral_draft_ms`、`voice_requested_ms`、`oral_review_ms`、`oral_release_ms` 从对话生成开始计时，分别表示首稿、请求预合成、完成核验、放行。重拟另记 `repair_first_content_ms`、`repair_draft_ms`、`repair_envelope_ms`，此时首稿到最终核验之间还包含重拟耗时。整轮 `elapsed_ms` 还包括检索和状态提交。放行时间和播放器启动时间都不能证明有声音。

`draft_vote_start_ms` 和 `repair_vote_start_ms` 记录首稿和重拟通过本地准备后开始独立核验的时间。`draft_rejection_stage` 和 `repair_rejection_stage` 在送审前失败时为 `local`，进入独立核验后未通过时为 `review`。后者还包含应用对模型判定的复核。结合 `speech_issue`、`final_speech_issue` 和 `model_calls` 区分两次失败，不应单凭 `review_unsupported` 判断中转服务质量。只记录阶段与原因，未放行的原始台词不进长期记忆。

对已有的 Unity 语音探针目录运行 `.venv/Scripts/python.exe evaluation/scripts/continuity_report.py <目录>`。每份目录包含 `dayN.log` 和可选的 `dayN.json`。报告按天核对完整退出，分开统计从 Unity 提交到首个有效 PCM、音源信号或仅有播放器启动的耗时。中位数和 P90 只用有观测的样本，两秒覆盖率分母包含同一测量方式下未回复的有效提交。中断和未闭合的天另列。字幕对照没有首声数据，PCM 探针也无法测量物理扬声器延迟。
