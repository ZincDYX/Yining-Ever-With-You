# 從一句話到下一次見面

## 創作資料與玩家資料

遊戲透過 [StoryBook](../protocols/StoryBook.schema.json) 和[領域校驗](../agent/src/yining_agent/story.py) 載入 [一週年劇本](../config/story.json)。變更劇本時遞增 revision，確認資料符合 schema，保留物件識別碼。角色前史和實際遊玩證據各有獨立來源。

每個 API 請求固定使用同一份定稿。角色身分、語氣、目標與共同前史疊加到 `character.json` 與 `scenario.json` 的基礎值。物品的四行分別是初次介紹、後續介紹、記對和記錯的完整陳述。遊戲附的台詞是可替換的編劇示例。日常、重要人物、弱點、稱呼、外貌與聲音可作為聊天模型參考。其餘敘事供團隊製作，劇本不會生成虛假的玩家回憶。

## 約會協議

`GET /v1/dates?profile_id=…` 恢復存檔。`POST /v1/dates` 接受 [DateCommand](../protocols/DateCommand.schema.json) 並回傳 [DateView](../protocols/DateView.schema.json)。依次使用 start、end、next，必須帶當前日號。進行中或過期的輪次不可推進。Unity 的 TurnRequest 帶 date_number，0 保留給尚未開啟約會的工具或評測。

`gaze` 與 `point` 透過同一套可見性、距離、能力及時效檢查。模型可選擇 inspect 或不執行動作。成功回執要有兩人參與才建立共同觀察。單次查看的介紹完成後，Unity 再送 [Heard](../protocols/Heard.schema.json) 至 `POST /v1/dates/heard`。它只能證明已呈現字幕或播完語音。中斷、失敗、缺席、過期回執與未確認講述不產生重問懲罰。變更物品腳本後，舊版本不能作為新台詞已講過的證據。刪除觀察會一起刪除所衍生的講述與反應，再從其餘資料重算。

此原型把數位生命的連續性限定為可檢驗的狀態、記憶與身體表現。它無法證明意識、感受或真人關係。一般遊玩需要使用者配置的語言模型。文字與轉錄先經模型理解，指向和注視直接採用場景感測目標。

```mermaid
flowchart LR
 I[鍵鼠 / 手柄 / 轉錄] --> C[YiningClient]
 W[DemoWorld.Capture] --> C
 C --> A[FastAPI]
 A --> S[Coordinator]
 S --> L[語意理解或離線解析]
 L --> M[(SQLite)]
 M --> R[過濾與排序]
 R --> P[事件評價與表達策略]
 P --> G[模型回應或離線台詞]
 G --> V[校驗]
 V --> U[表情、語音、場景執行]
 U --> F[回執與共同參與]
 F --> M
```

## 正式遊戲的感知、記憶和演出

Unity 的 [DialogueView](../unity/Yining-Ever-With-You/Assets/Scripts/Client/ManuscriptView.cs) 把 `world.senses` 附在請求中。`FullSystem` 收到此欄位後走 [acting.draft](../agent/src/yining_agent/acting.py)。場景狀態來自遊戲物件、鏡頭中心射線、稿件頁次、停留和回看等訊號。停在某頁不能證明玩家看了哪一格或喜歡它。系統沒有使用眼動儀。

1. [WorkingSet](../agent/src/yining_agent/working.py) 依存檔、會話、約會日和劇本版本隔離，閒置 30 分鐘失效。記憶體內每份最多 48 回合。模型看最近至多 12 回合，正文加預留開銷合計 2700 字元，另取較早六段玩家原話的短摘錄。這是字元預算，實際 token 數因模型而異。播放器經 `POST /v1/presentation` 確認呈現後，以寧說過的部分才會成為對話上下文。播放中按 V 可以打斷。沒有逐字對時時，Unity 保守地回報已呈現零字。
2. `Reading` 結合角色資料、現場、近期對話與未決目標，估計事件、歸屬、引句、搜尋線索、主觀理解、下一步打算和未解問題。模型評估相關性、利弊、確定程度、責任、應對能力、強度、威脅和掩飾程度。沒有已命名事件也能改變即時感受。猜測與玩家證詞分開存放，猜測不能作為事實檢索。
3. [recall.retrieve](../agent/src/yining_agent/recall.py) 過濾存檔、版本、有效期與同意範圍。最多取 128 筆候選，混合文字相關、近期、關聯和分散抽樣的舊記錄。可接配對重排器，沒有配置時依本機排序。演出階段最多收到 10 筆證據，各有來源、時間與本輪代號。記錄使用遊戲約會日，缺少日期時只標明會話來源。超過候選上限仍可能漏掉相關內容。
4. [心理更新](../agent/src/yining_agent/psychology/update.py) 保留人格特質、關係和即時情緒三層。SQLite 保存點先試算，再回滾。模型選擇每一項感受的增減量與餘韻。程式依強度縮放並限制範圍。涉及信任時另需可驗證事件和幅度限制。否認先前承認的事會留下矛盾，不能直接刪掉承認紀錄。明確更正或刪除另走記憶編輯流程。
5. `Performance` 選擇語句、語氣、表情、視線和手勢，並能決定等待、注視、邀請看畫稿或說話。`Review` 另一次呼叫核對說話者、證據、角色和權限。兩者可以使用同一模型，錯誤可能相關。可修正的回覆最多重寫一次。驗證失敗時交易不提交。程式保留物件能力、動作回執、劇本開場、物品定稿、信任界限和結局條件。
6. 遊戲內空閒時，客戶端在前景發出 `ambient` 觀察。時間只決定何時詢問模型。觀察本身無權寫入玩家偏好、承諾、背叛或改稿。玩家可中止。選擇 `offer` 會提示玩家開啟畫稿。沒有任意導航或背景生活模擬。

### 說話人與事實

緊湊模式從定稿選取日常、稱呼、弱點、語氣和個人目標。未完成的目標與相遇前史分開，試讀台詞不充當對話紀錄。語意欄位將查詢主題和玩家明說的偏好分開。例如借到一本詩集只提供檢索線索，不能憑「詩集」這個詞改動書籍偏好。若允許生活摘錄，短句可保留原書名。跨日證據附約會日、歸屬、時效及編號，改稿不重編引用。核對具體年份時，問題中的假設與未採用的草稿均不能作證。

目前單輪只提議一項主要事實。複合句可能遺漏他人的部分，模型仍可能混淆兩人的親屬。拒絕整句照念含「我」的摘錄只能攔下一部分錯誤。問題應在同一份存檔中用查看、糾正和刪除功能核對。

### 三頁畫稿

按 M 或選取畫稿，使用左右鍵或翻頁按鈕。第二頁是空白格。玩家在這一頁明確提出建議並通過校驗後，當天仍顯示舊稿，下一次約會才顯示定稿。保留版附紅色印記，重畫版加入貓腳印。只看不說不會替玩家做決定。語言模型可以選擇是否談起這件事。

### 推理和隱私

預設結構化協議通常呼叫三次。小型文字服務可選擇 `text` 輸出並在啟動前設定 `YINING_COMPACT=1`，透過 [compact](../agent/src/yining_agent/compact.py) 分開處理語意和主觀評估。無人說話的自主觀察省略語意分類。格式修復、語意重寫和空閒主動觀察會增加請求數、費用與延遲。雲端模式的對話、摘要、感知、場景與記憶資料會送往設定端點。

跨約會保存生活摘錄和主觀文字需要勾選同意。摘錄最多 96 字，敏感資料檢查仍有漏判風險。未勾選時，偏好、關係事件、數值評估與漫畫選擇仍會入檔。刪除來源時一併移除直接衍生的記錄，並保守清除該存檔的推測和打算文字，避免間接沿用已刪內容。先前送到外部服務的資料無法由本機收回。

### 設計來源

分開觀察、回憶和行動的設計參考 [Generative Agents 程式](https://github.com/joonspk-research/generative_agents/blob/main/reverie/backend_server/persona/persona.py) 和 [Hindsight](https://github.com/hindsightai/hindsight)。前一刻的狀態和人格參與下一次情緒評估，靈感來自 [MECoT](https://aclanthology.org/2025.findings-acl.435/)。本作以可重算的狀態更新實作，沒有複製論文的隨機轉移模型。跨日記憶、時序、未知問題與角色連貫性的測試設計參考 [LongMemEval](https://arxiv.org/abs/2410.10813) 和 [REMP](https://aclanthology.org/2026.findings-emnlp.602/)。這些基準沒有替本作評分。

### 同一輪的歸屬、感受與演出

`Reading` 把原話的歸屬和角色的感受分開。可批次推理的文字服務能以 `generate.batch(jobs)` 同批評估事實與感受。明確宣告 `batch_width >= 3` 時，另將未決意圖分開生成。參數為依序排列的系統訊息、資料與輸出上限三元組，回傳同順序的文字陣列。安靜同坐時，支援三組輸入的服務可在空出的語意分類位置單獨評估靠近感。標準 OpenAI 相容服務可直接使用結構化輸出。一般文字介面逐一處理請求。所有路徑共用來源檢查、狀態試算和最後的台詞審核。遇到多分句的否定歧義可能再請模型核對完整肯定分句，未通過時不建立關係事實。

`Performance` 可表達同行、靠近可見物或回座的意願。Unity 依可用導航網格、角色狀態和玩家位置決定能否執行，下一輪回報座位、姿態、距離和移動結果。詳見[客戶端操作](CLIENT.md)與[心理更新](PSYCHOLOGY.md)。

## 舊版介面與對照模式的語言理解

以下適用於省略 `world.senses` 的相容請求及原有評估路徑。正式 Unity 遊戲採用上節的流程。


[Coordinator.turn](../agent/src/yining_agent/coordinator.py) 把對話和物品關注交給 [Dialogue](../agent/src/yining_agent/dialogue.py)。正式入口只接受 `chat`。測試和離線基準明確注入 `MockProvider`，無法透過遊戲設定啟用。無聲的注視、指向不傳虛構台詞，也不判定感情事件。場景回執與日期在本機處理。

1. [ChatProvider.interpret](../agent/src/yining_agent/providers.py) 將當前一句、最近至多四輪暫存、可見物件和播完的故事送往配置的 Chat Completions 端點。[Interpretation](../protocols/Interpretation.schema.json) 包括說話者、關係事件、原文引句、偏好操作、檢索詞、時間意圖、目標與動作。模型可辨識不同措辭，事件種類有明確範圍。
2. [decide](../agent/src/yining_agent/semantic.py) 核對原文、可信度、歸屬和物件版本。低把握、引述、假設或不符合觀察的說法不應直接改變信任。一般關心與貶低可以影響即時情緒。背叛、心動與澄清有較嚴的歸屬門檻。這些都是遊戲啟發式，模型自報的把握程度未經校準。語意相反、諷刺或否定仍可能誤判。
3. [recall.retrieve](../agent/src/yining_agent/recall.py) 用模型產生的主題、時間意圖、實體與原話取證。先過濾存檔、有效期、授權和版本。更正的舊值永不召回，只有明確詢問變更前的真實偏好才開放 superseded。選取至多 32 筆，保留最近記錄與詞片重合的候選。若 provider 提供非同步 `rerank(query, documents)`，它會收到查詢和去除識別碼的候選內容，必須按順序傳回等長且介於 0 和 1 的有限數列。分數不代表機率校準。低於 0.01 的項目只保留模型指定的類別、物件、歷史偏好或已播完的直接證據。未接重排器時，沿用模型選題與通用字元重合。最多提供六筆，以本輪 m 編號表示。重排時不持有 SQLite 交易，返回後再次檢查存檔和候選。生活細節僅依使用者選項保存、召回，引句至多 64 字。
4. 在 SQLite 保存點試算一次事件。回滾後才呼叫 [ChatProvider.respond](../agent/src/yining_agent/providers.py)，提供個性、關係、即時情緒的前後快照、表情策略、角色定稿和匿名記憶代號。[Reaction](../protocols/Reaction.schema.json) 只回傳接受與否、台詞和引用。第二步可以否決第一步，不同階段仍使用同一個模型，仍可能犯同樣的錯。模型無權直接修改信任值、設定結局或傳入任意動作。開關燈另外要求明確指令與現場狀態一致。
5. [reply](../agent/src/yining_agent/semantic.py) 檢查台詞、引用、完成聲稱與動作能力。只改標點後照抄玩家原句會遭拒。引用結構化偏好時，台詞還須包含該偏好名稱或其已知別名。這項限制可能拒絕自然的省略表達，模型仍可能把否定說反。另一次模型呼叫按 [Verdict](../protocols/Verdict.schema.json) 審核原句、台詞、提議和實際引用的證據。不同階段使用相同模型，可能重複誤判。已取消、已刪除、證據過期或審核失敗的提案不寫入，失敗顯示 `fallback` 診斷。文字或轉錄一般三次呼叫，注視或指向一般兩次，遠端可能計費且不自動重試。只有啟動器管理的本機 Ollama 使用無密鑰嚴格模式時，若把單項玩家喜好說成女友的偏好，允許模型單獨重寫一次。重寫不重做事件判斷，不能觸發場景動作或新增引用，仍經同一套驗證。
6. 遠端推理合計最多 42 秒，回環模型 135 秒。Unity HTTP 最多等 150 秒，未完成輪次在 200 秒後可以讓出。`/v1/trace/{turn_id}` 提供階段耗時、操作與事件種類。密鑰和完整原話不寫入追蹤。

短期對話暫存在服務程序中，按存檔、會話、約會與定稿版本區分，閒置 15 分鐘後不再使用。換日、編輯、清空和重設會捨棄對應上下文。語意供應商可能已收到資料，刪除無法撤回已送出的請求。Windows 入口將可選的連線資料用 [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 綁定目前帳戶，SQLite 仍為未加密本地資料庫。

### 引用和行動權限

- [StoryBook](../config/story.json) 的前史另編為 c 編號。可在對話中引用並交給模型複核，不能存成遊戲中的目擊事件，也不能授權指向動作。物件介紹播完後，證據才附帶該版本的原句。默默看向物品只檢索相關物件。
- 依照回憶挑選物件時改用 [Recommendation](../protocols/Recommendation.schema.json)。後端列出有效偏好或共同觀察能支持、目前又允許 point_at 的選項。模型選一個 ref 或不選。選擇必須有引用、接受提案、能唯一映射到目標，複核後才能發出。實際完成仍需客戶端回執。拒絕、無合適選項、非法代號和傳輸失敗都不會預設選第一杯。
- 可選的 `approach_<id>` 表示客戶端已確認該目標有可用路徑。這只補充可達性，其他能力、可見性、狀態與距離限制照舊。客戶端仍應在執行前重新驗證路徑。這項協議本身不會製作導航網格或移動動畫。
- 這裡借鑑 [Hindsight](https://arxiv.org/abs/2512.12818) 對不同來源記憶的區分和檢索後再推理的流程。實作採用 SQLite 和可選的配對重排，沒有移植其整套記憶網路。跨次、更新與未知問題可參照 [LongMemEval](https://arxiv.org/abs/2410.10813) 設計測項。角色個性、狀態更新限幅、冒險行動否決與關係結局仍有明確的遊戲約束。

設計參考 [Generative Agents](https://arxiv.org/abs/2304.03442) 的記憶檢索與行動分工、[LongMemEval](https://arxiv.org/abs/2410.10813) 的跨會話、時間、更新和保留回答，以及 [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) 的輸出約束。專案另做本機領域校驗。這些參考沒有提供本作的實測成績。

## 請求生命週期

所有 Python 模組位於 agent/src/yining_agent。C# 位於 unity/Yining-Ever-With-You/Assets/Scripts。

1. Client/YiningClient.Submit 拒絕空輸入和重入。DemoWorld.Capture 從註冊物體建立快照，指向超過 8 秒失效。contracts.TurnRequest 只接受版本 1.0、有限數值、唯一物件及受限 ID。api.create_app 限原生客戶端，預設只綁定 127.0.0.1，拒絕瀏覽器 Origin，錯誤回應不回顯正文。
2. coordinator.Coordinator.prepare 在 BEGIN IMMEDIATE 內以存檔、輪次和請求 ID 建立唯一預約。同一內容重試會取原計畫，動作 ID 不變。只允許一個待生成或執行輪次。當機殘留的預約 200 秒後可讓出。記憶與心理先在 SAVEPOINT preview 內演算再回滾，避免在網路等待期間持有寫鎖。收到有效輸出後才在短交易重算並提交。取消、刪除或並行修改讓舊預約失效。Unity 本輪不自動重投計畫，接入者不可把 HTTP 重試等同重新執行。
3. 測試基準中的 memory.statements 只承認完整且可解析的自述。memory.store 保存證據、時效與版本，memory.retrieval 先過濾再對精確鍵及字元片段評分。詳見 [記憶設計](MEMORY.md)。例如「今天想喝水」暫時優先，過期後回到長期偏好。歷史查詢只允許已替換的真實偏好，錯誤陳述不作舊事召回。
4. psychology.service 將承諾和帶玩家參與的看書觀察配對。每次讀取按事件重算，刪掉錯誤事件可移除信任變化。這避免了修復多份狀態快照，長期存檔成本隨記錄數增加。參數、推導與衰減機制見 [心理設計](PSYCHOLOGY.md)。
5. 僅測試路徑的 planning.grounded 使用正規化輸入與檢索記錄，推薦飲料時先精確查偏好，再找具有 point_at 的當前實體。未知旅遊、錯誤書號、含糊指向不建立共同經歷。在模型模式，providers.ChatProvider 將固定設定放 system，輸入和記憶放資料訊息。模型輸出經本地檢查組成 Proposal，不能寫 DB、給座標或調用任意程式。validate 對照記憶 ID、場景能力、靜態動詞、遮擋、位置、可達性和距離。模型提出動作時採用執行前短句，改變開關要求明確意圖。最終驗證失敗時回傳 fallback 與空動作。文字防護屬啟發式，未保證自由對話能攔截全部捏造或提示注入。
6. Client/DemoWorld 每幀檢查 revision 和目標。動畫到位後才改燈光狀態。Coordinator.result 要求正確的輪次、會話、計畫、動作、次序、事件及 revision。toggle 後 revision 加一，純觀看不變。accepted/running 不寫結果，終態回執按摘要去重。複合步驟部分失敗保留先前成功。遲到的真實觀察按原動作對帳，speech_after 為空。這個版本假設本機 Unity 回執可信，不能把埠直接暴露到外網。
7. 只有 yining、player 都在場的成功觀察才進情景記憶。視錐和遮擋只能近似可見，無法證明玩家注視。燈的物理狀態由當次場景負責，重啟後保留共同經歷，燈依場景初始值載入。沒有背景監聽或離線懲罰。前景約會的主動觀察可能呼叫已設定的雲端服務。

## 保留與刪除

預設 runtime/chat.sqlite3，勾選沿用舊存檔時使用 runtime/local.sqlite3，CLI 用 runtime/cli.sqlite3。SQLite 未加密，使用獨立電腦帳戶保護。為了重試，turns 含生成台詞、檢索 ID、策略和計時，無完整玩家對話，steps 含結果。清除和修改時在同一交易刪步驟、清回覆與 trace，保留最小化的去重記號。重設再移除本存檔資料。應用層刪除無法抹除備份或第三方服務已接收的內容。雲端模式會把本輪文字、局部記憶、狀態和物體識別碼送到配置端點，啟用前先取得同意並審查服務條款。

## 模組邊界

正式遊戲由語言模型識別命令、拒絕與狀態查詢。[動作檢查](../agent/src/yining_agent/semantic.py) 只允許可達且符合能力的目標。切燈另外要求原句證據與狀態變更。模型不能宣告動作成功，必須等待 Unity 的實際回執。定稿故事、日程、心理狀態更新、結局門檻和物理限制仍由程式掌握。

[客戶端](CLIENT.md) 處理輸入和字幕，[角色控制器](CHARACTER.md) 負責姿勢、視線與口型。場景執行器驗證實際結果。串接新的場景或語音服務時，請沿用[互動介面](TEAM_INTERFACES.md)與[共用協議](../protocols)。

## 臥室美術

[臥室網格](../unity/Yining-Ever-With-You/Assets/Scripts/Bedroom)沿用原場景的互動錨點、碰撞和導航。窗框、電線、風鈴和盆栽是近景幾何，遠景以有深度間隔的晚霞畫面呈現。[材質](../unity/Yining-Ever-With-You/Assets/Materials/Environment/Bedroom.shader)用頂點的第一個紋理座標分量區分表面，其餘兩個分量放印刷圖案、遠景或杯中的局部座標。`EveningCampus.png` 與 `AfterTone.png` 是為本作以 OpenAI 圖像生成工具製作的原創場景插圖，保留來源簽章。替換圖檔需重新核對來源、隱私和雜湊。
