# 以寧如何區分陳述、觀察和推測

正式遊戲另有[對話上下文與自主評價](ARCHITECTURE.md)。`note` 只在玩家同意後保存自述摘錄。`reflection` 記錄可重算的主觀評價，含約會日和畫稿選擇，不能作為玩家自述或共同事件的證據。未同意保存生活摘錄時，`belief`、`goal`、`open_question` 和 `excerpt` 在入庫前清空。已同意保存摘錄且通過核對的短句，可保留不超過 96 字的原話或肯定分句。關係事件是獨立來源，僅憑模型的反思無法新增事件。後續關閉摘錄時，回憶只使用關係事件類別，不傳送摘錄。若刪除記憶，直接相關的記錄會失效，該存檔其餘推測的自由文字也會清除。關閉記錄選項不等於刪除舊資料。

### 跨次約會的歸屬

開啟生活摘錄後，短句保留含主詞和否定的完整原話。模型識別為轉述的記錄使用 `reported_statement`，單獨標記來源。轉述不能更改玩家偏好或構成關係承諾。回憶證據依來源輪次標記約會日，較早存檔無日數時只標明會話。未確認的想法另存於 `reflection`，不參與事實檢索。為了保留上次會面時的感受，從仍有效且可檢索的關係紀錄中，依該輪的強度乘以最大情緒變動絕對值選出一筆。向演出模型提供事實、約會日、原始變化和可引用編號，避免短暫岔題後只記得最後一句。模型仍可能判錯代詞與複合句，可在 F2 檢視或刪除。

## 一輪寫入

在 [store.py](../agent/src/yining_agent/memory/store.py) 的 `MemoryStore` 上使用下列呼叫。API 協調器應把計畫去重及回執與記憶放在相同交易，避免程序退出後留下半筆資料。

```python
from yining_agent.memory import MemoryStore

store = MemoryStore(":memory:")  # 僅本例，正式存檔傳入檔案路徑
with store.transaction() as db:
    op = store.learn(db, "demo", "visit1", "turn1", "我喜歡烏龍茶")
    picked = store.retrieve(db, "demo", "推薦喝什麼？")
    assert op == "ADD" and picked[0].value == "烏龍茶"
store.close()
```

1. `db.py` 在專用連線使用 `BEGIN IMMEDIATE`，同一時間只有一個寫入者，最多等待五秒。開啟外鍵及 SQLite 的 secure_delete。遷移版本另存在 `mem_schema`，保留協調器的 user_version。第 1 版建立存檔、會話、記憶及收據，第 2 版追加含時間、操作與來源的修訂表，較新未知版本拒絕開啟。
2. `statements.py` 先正規化 NFKC、部分簡繁差異與大小寫，再對整句匹配。偏好詞彙及別名在 [memory_policy.json](../config/memory_policy.json)。僅接納列出的飲品、書籍類別及音樂類別。問句、他人陳述、假設、命令混入、無法識別的自由文本不會寫入。這項限制會漏掉合法的複雜語句。使用者更正接口也只能填相同類別的允許值。
3. `learn` 將候選與同一存檔目前有效的值、臨時性及修正鏈比較。重放同一會話的同一輪不會再記一筆。語句只保留正規化後的偏好，`confidence=1` 表示具有明確來源，無法據此推定外部事實。固定角色資料與臨時工作上下文不寫入長期記憶。
4. `observe` 的呼叫者必須已通過 plan、action、目標、時間、世界版號及最終成功校驗。這一層再要求 yining 執行、參與者同時含 player 和 yining，並對 event_id 和 action_id 分別去重。保留目標、動作、時間、來源、雙方及世界版號。模擬器應傳入單獨的 source_kind 並使用隔離存檔，不能作為 VR 實測證據。
5. 所有更新在資料庫交易內進行。UTC 時刻來自可注入時鐘；不含時區的時間會被拒絕。宣告規劃或 accepted、running、單人移動均不足以證明共同體驗。

| 語句或事件 | 實際操作與後續行為 |
| --- | --- |
| 我喜歡烏龍茶 | ADD，重述同一喜好為 NO_OP |
| 我喜歡紅茶，已有不同偏好 | CLARIFY，先問清楚 |
| 我也喜歡紅茶 | MERGE，保留兩者，未指定主次時按分數及新近性排序 |
| 我現在更喜歡水 | UPDATE，先前長期值可透過「以前喜歡」查詢 |
| 我以前說錯了，其實一直不喝茶 | CORRECT，同類既有值標成 corrected，連歷史提問也不能當真 |
| 今天想喝水 | 臨時 ADD，另一臨時選擇會替代它。預設 12 小時到期 EXPIRE，跨時區也按實際時間計，非當地午夜 |
| 請忘記我的飲品偏好 | DELETE，移除該類全部版本及修訂，UI 刪單條要傳正確存檔及記憶 ID |

## 檢索策略

[Generative Agents](https://arxiv.org/abs/2304.03442) 的相關性、新近程度和重要性啟發了排序。核對過原作者 [retrieve.py](https://github.com/joonspk-research/generative_agents/blob/main/reverie/backend_server/persona/cognitive_modules/retrieve.py) 的 `extract_recency`、`extract_importance`、`extract_relevance` 及 `new_retrieve`。這裡自行實作 [retrieval.py](../agent/src/yining_agent/memory/retrieval.py)，先排除不合資格的來源，再按精確偏好或實體分組，同組比較分數。依實際經過秒數取代序位衰減可避免連續對話快速沖淡穩定偏好。[LongMemEval](https://arxiv.org/abs/2410.10813) 將跨會話、時間、更新與適時保留回答區分開來，這裡將它們拆成不同回歸檢查，沒有使用其資料集或宣稱重現論文指標。

`score = 0.65 × relevance + 0.20 × exp(-age_seconds / 604800) + 0.15 × importance`。預設值均屬工程假設，七天為衰減時間常數。精確 key 或物件命中取 1，其他文字用字元及二元組集合的 Jaccard。可為共同事件注入可信的 EmbeddingProvider，使用餘弦相似度映射至 [0,1]；向量長度不符、NaN、零模或逾時則退回文字。未內建外部服務，預設不傳送資料。重複內容去重、最多 6 筆、合計最多 6,000 UTF-8 位元組，作為模型分詞前的保守上限。協調器仍須預留指令、玩家輸入與輸出空間。診斷 `store.explain` 可查 score、reason、selected，勿記錄未選中內容。

| 模式 | 可見證據 |
| --- | --- |
| NoMemory | 不讀記憶，心理也須只看當輪 |
| NaiveMemory | 僅字元檢索，允許誤取被替代的舊偏好，仍排除誤記和過期 |
| StructuredMemory | 完整來源過濾、精確 key 和排序，僅當輪心理 |
| FullSystem | 結構化檢索加跨會話心理事件回放 |

## 清除與恢復

刪除會以外鍵移除修訂；不建立額外摘要、向量快取或原文對話日誌。動態心理由剩餘事件重算。單條刪除僅移除該 ID，若同一偏好曾在不同時間另被陳述，使用類別刪除或清空可移除整條歷史。clear 保留不可重放的收據，其欄位限不含原文的 ID 及操作名；reset 連收據和會話一起移除。協調器須同交易清掉可洩漏舊內容的計畫及 trace，不能將個資放入 ID。SQLite 的清除設定無法保證移除作業系統備份、快照或任何第三方服務的留存。
