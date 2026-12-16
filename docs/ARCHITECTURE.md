# 從一句話到下一次見面

## 創作資料與玩家資料

[創作台](../tools/story_studio/serve.py) 只在本機提供手記與一個寫入端點。只收當前來源、指定標頭與符合 [StoryBook](../protocols/StoryBook.schema.json) 和 [領域校驗](../agent/src/yining_agent/story.py) 的新舊版本。比對舊稿、核對版號並以臨時檔原子替換 `config/story.json`。自由頁、作者秘密、草稿與討論稿沒有寫入路徑。同步 Git 透過獨立命令進行。

每個 API 請求固定使用同一份定稿。角色身分、語氣、目標與共同前史疊加到 `character.json` 與 `scenario.json` 的基礎值。物品的四行分別是初次介紹、後續介紹、記對和記錯的完整陳述。遊戲附的台詞是可替換的編劇示例。日常、重要人物、弱點、稱呼、外貌與聲音可作為聊天模型參考。其餘敘事供團隊製作，劇本不會生成虛假的玩家回憶。

## 約會協議

`GET /v1/dates?profile_id=…` 恢復存檔。`POST /v1/dates` 接受 [DateCommand](../protocols/DateCommand.schema.json) 並回傳 [DateView](../protocols/DateView.schema.json)。依次使用 start、end、next，必須帶當前日號。進行中或過期的輪次不可推進。Unity 的 TurnRequest 帶 date_number，0 保留給尚未開啟約會的工具或評測。

`gaze` 與 `point` 透過同一套可見性、距離、能力及時效檢查觸發 inspect。成功回執要有兩人參與才建立共同觀察。單次查看的介紹完成後，Unity 再送 [Heard](../protocols/Heard.schema.json) 至 `POST /v1/dates/heard`。它只能證明已呈現字幕或播完語音。中斷、失敗、缺席、過期回執與未確認講述不產生重問懲罰。變更物品腳本後，舊版本不能作為新台詞已講過的證據。刪除觀察會一起刪除所衍生的講述與反應，再從其餘資料重算。

此原型把數位生命的連續性限定為可檢驗的狀態、記憶與身體表現。它無法證明意識、感受或真人關係。平常使用本機規則，明確選用 chat 才會呼叫語言模型。即使選用 chat，涉及記憶、身分、隱私及場景的確定性分支仍標為 local:grounded。

```mermaid
flowchart LR
 I[鍵鼠 / 手柄 / 轉錄] --> C[YiningClient]
 W[DemoWorld.Capture] --> C
 C --> A[FastAPI]
 A --> S[Coordinator]
 S --> M[(SQLite)]
 M --> R[過濾與排序]
 R --> P[事件評價與表達策略]
 P --> G[本地意圖 / 可選 Chat]
 G --> V[校驗]
 V --> U[表情、語音、場景執行]
 U --> F[回執與共同參與]
 F --> M
```

## 請求生命週期

所有 Python 模組位於 agent/src/yining_agent。C# 位於 unity/Yining-Ever-With-You/Assets/Scripts。

1. Client/YiningClient.Submit 拒絕空輸入和重入。DemoWorld.Capture 從註冊物體建立快照，指向超過 8 秒失效。contracts.TurnRequest 只接受版本 1.0、有限數值、唯一物件及受限 ID。api.create_app 限原生客戶端，預設只綁定 127.0.0.1，拒絕瀏覽器 Origin，錯誤回應不回顯正文。
2. coordinator.Coordinator.prepare 在 BEGIN IMMEDIATE 內以存檔、輪次和請求 ID 建立唯一預約。同一內容重試會取原計畫，動作 ID 不變。只允許一個待生成或執行輪次。當機殘留的預約 30 秒後可讓出。記憶與心理先在 SAVEPOINT preview 內演算再回滾，避免在網路等待期間持有寫鎖。收到有效輸出後才在短交易重算並提交。取消、刪除或並行修改讓舊預約失效。Unity 本輪不自動重投計畫，接入者不可把 HTTP 重試等同重新執行。
3. memory.statements 只承認完整且可解析的自述。memory.store 保存證據、時效與版本，memory.retrieval 先過濾再對精確鍵及字元片段評分。詳見 [記憶設計](MEMORY.md)。例如「今天想喝水」暫時優先，過期後回到長期偏好。歷史查詢只允許已替換的真實偏好，錯誤陳述不作舊事召回。
4. psychology.service 將承諾和帶玩家參與的看書觀察配對。每次讀取按事件重算，刪掉錯誤事件可移除信任變化。這避免了修復多份狀態快照，長期存檔成本隨記錄數增加。參數、推導與衰減機制見 [心理設計](PSYCHOLOGY.md)。
5. planning.grounded 使用正規化輸入與檢索記錄，推薦飲料時先精確查偏好，再找具有 point_at 的當前實體。未知旅遊、錯誤書號、含糊指向不建立共同經歷。未命中規則時 providers.ChatProvider 將固定設定放 system，輸入和記憶放資料訊息。模型只可提出 Proposal，不能寫 DB、給座標或調用任意程式。validate 對照記憶 ID、場景能力、靜態動詞、遮擋、位置、可達性和距離。模型提出動作時採用執行前短句，改變開關要求明確意圖。輸出失敗時不重試，避免二次計費，回傳 fallback 與空動作。文字防護屬啟發式，未保證自由對話能攔截全部捏造或提示注入。
6. Client/DemoWorld 每幀檢查 revision 和目標。動畫到位後才改燈光狀態。Coordinator.result 要求正確的輪次、會話、計畫、動作、次序、事件及 revision。toggle 後 revision 加一，純觀看不變。accepted/running 不寫結果，終態回執按摘要去重。複合步驟部分失敗保留先前成功。遲到的真實觀察按原動作對帳，speech_after 為空。這個版本假設本機 Unity 回執可信，不能把埠直接暴露到外網。
7. 只有 yining、player 都在場的成功觀察才進情景記憶。視錐和遮擋只能近似可見，無法證明玩家注視。燈的物理狀態由當次場景負責，重啟後保留共同經歷，燈依場景初始值載入。沒有背景監聽、主動雲端推理或離線懲罰。

## 保留與刪除

預設 runtime/local.sqlite3，CLI 用 runtime/cli.sqlite3。SQLite 未加密，使用獨立電腦帳戶保護。為了重試，turns 含生成台詞、檢索 ID、策略和計時，無完整玩家對話，steps 含結果。清除和修改時在同一交易刪步驟、清回覆與 trace，保留最小化的去重記號。重設再移除本存檔資料。應用層刪除無法抹除備份或第三方服務已接收的內容。雲端模式會把本輪文字、局部記憶、狀態和物體識別碼送到配置端點，啟用前先取得同意並審查服務條款。

## 模組邊界

[規劃器](../agent/src/yining_agent/planning.py) 區分命令、拒絕和狀態查詢。若燈已亮，再次要求開燈只會回報狀態。查詢過去的喜好只引用被新選擇替換的紀錄，已更正的錯誤值不會當成真實往事。意圖判斷依賴規則，遇到複雜雙重否定時可能不執行動作。

[客戶端](CLIENT.md) 處理輸入和字幕，[角色控制器](CHARACTER.md) 負責姿勢、視線與口型。場景執行器驗證實際結果。串接新的場景或語音服務時，請沿用[互動介面](TEAM_INTERFACES.md)與[共用協議](../protocols)。
