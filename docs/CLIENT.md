# 桌面與 PCVR 客戶端

`Assets/Scenes/YiningDemo.unity` 包含六個互動物件、燈光、相機和角色 Prefab。鍵鼠、模擬射線與 OpenXR 共用同一場景和本機 Agent。

## 啟動

1. Windows 遊玩請直接開啟 `scripts/play.cmd`。若要單獨啟動 Editor，先依 `.env.example` 設定模型環境變數，在倉庫根目錄執行 `.\scripts\start-agent.ps1 -LocalVoice`，另依 [ASR](ASR.md) 啟動辨識。服務預設監聽 `127.0.0.1:8765`，`GET /health` 顯示模型來源與語音開關。
2. 在另一個 PowerShell 視窗執行 `.\scripts\unity.ps1 open`，於 Unity 6000.7.0f1 打開 `YiningDemo` 後按 Play。首次匯入會檢查 VRM 及材質。若出現空 Shader，先關閉 Editor，執行 `.\scripts\unity.ps1 import`，檢查 `runtime/import.log` 中的 `YINING_IMPORT ready`。
3. 場景和人物已配置。請直接載入已提交的場景。**Rebuild Demo** 會覆蓋目前的導航與障礙物配置。單獨建立角色請參考[人物控制器](CHARACTER.md)。

## 操作與存檔

主選單和遊戲內「選單」都可選「新遊戲」或「讀取存檔」。在進行中或已結束的存檔選「新遊戲」，確認資料後才會建立另一份本機存檔。Windows 桌面版可在名字欄用中文輸入法或點「貼上」。玩家資料隨存檔固定，舊檔可補填一次。讀檔時會重新載入房間，保留已寫入的記憶、心理與約會進度。手上物品、角色位置與未送出的文字不會保存。

預設啟動器會列出本機已有的 `runtime/chat.sqlite3`、`runtime/local.sqlite3` 和 `runtime/player-saves/` 下的獨立存檔。備份時請先退出遊戲並停止服務。這些檔案可能包含私密對話，請勿提交。

桌面版可按住右鍵轉向。按 1、2、3、4 分別請以寧去茶几、書架、窗邊或原位。等她停穩，對準兩本互動書、紅茶、烏龍茶或水，按 G 拿起，走到她面前約一步遠，按 H 遞給她。她拿著物品時，靠近對準再按 G 接回。按 0 將物品復位。漫畫用左鍵或 M 翻閱。這些手勢與物品指令由 Unity 執行。

在序章按「新遊戲」。桌面中央或頭顯正前方射線持續指向可互動物件 2.4 秒會送出一次注視訊號。模型可以停留、看向物件或提議介紹。每件物品在當次遊戲的同一天只自動送出一次，仍可主動點選。這是相機方向的近似，未接入眼球追蹤。文字輸入、等待語音確認、選單和對話期間暫停觸發。選擇「結束今天」後可取消或確認，再選「下一次約會」。結局與約會進度屬於目前存檔。清空記憶保留當前天數，重設存檔回到序章。

按 T 或點選文字框輸入，Enter 送出。左上角顯示輸入模式、語音來源與最近一輪的 provider。Windows 優先使用微軟正黑體或微軟雅黑。

F2 開啟記憶面板，可查來源、時間和狀態，更正偏好或刪除記錄。刪除與清空需要二次確認。Esc 選單的「重設存檔」會重設目前的 Agent 存檔並保留固定角色設定。重新載入場景會重設燈光，已確認的共同經歷保存在後端。

| 操作 | 鍵盤與滑鼠 | PCVR 接口 |
|---|---|---|
| 移動與視角 | WASD、按住右鍵拖曳、Home 回到桌前 | 左搖桿依頭向在水平面移動，按下就近坐下或起身，右搖桿左右撥動各轉 30° |
| 指向 | 注視約 2.4 秒，或左鍵點選。F6 切換 XR 模擬後可用空白鍵選準星物體 | 右手扳機，UI 按鈕優先 |
| 拿取及交接 | 點書或飲料拿起。走近點以寧遞出，點別處放回 | 右手指向按 A 拿起或接過，以左扳機遞出。A 放回，B 復位，Y 邀以寧走動 |
| 語音 | F4 切換麥克風。按住 V 再放開，或點「說話」再點「結束」 | 右手握把按下與放開 |
| 確認與重試 | 檢閱轉錄，修改後仍標示語音來源，或按重試 | 右手射線選「送出」「重試」 |
| 打斷、退出 | 「打斷」或忙碌時 Esc，空閒時 Esc 開啟選單 | 左手主鍵開啟選單 |
| 調試 | Editor 與 Development Build 可使用 F3 開啟或隱藏 | 正常體驗不顯示內部心理數值 |

Windows Player 的 `--xr-sim` 模擬中央射線，`--xr` 請求啟動 OpenXR。程式會等候 `XRBootstrap.Ready`，檢查裝置是否實際啟用，失敗顯示 PC 提示。這套接口直接讀取 XRNode 裝置並把射線交給共用物品註冊表。它沒有實作完整 XRI 抓取、傳送與虛擬鍵盤。頭顯追蹤、按鍵映射與控制器操作仍需實機驗證。

## 臥室移動與就座

[RoomCompanion](../unity/Yining-Ever-With-You/Assets/Scripts/Client/RoomCompanion.cs) 在首訪讀取定稿的 window_arrival。窗邊可落腳、與玩家距離足夠且能走到床邊時，以寧會先面向玩家停留 2.2 秒，再走向床沿。窗邊不可用時會嘗試原來的入口。沒有通路或玩家佔住落腳處時會取消。導航根節點停在床前，姿勢控制器讓骨盆移向床墊，並在坐下和起身時混合四肢姿勢。場景快照在就座時按人物實際位置檢查視線。茶几和導航障礙需同步移動，修改房間佈局後要檢查入口到床前的雙向路徑。

| 操作 | 效果 |
| --- | --- |
| B、C | 坐床邊、坐書桌椅。可直接換座。頭顯保留追蹤和旋轉 |
| E 或再按所在座位的按鈕 | 站起來，回到原先站立位置 |
| F | 邀請同行，再按一次停止。手動邀請優先於模型的移動意願 |

上次約會有模型評價時，`next` 會在新會話提交一次標記 `arrival` 的安靜觀察。模型可依前一日的感受選擇招呼、注視或沉默。這會額外使用一次推理，仍可打斷。第一次進房保留作者寫好的周年開場。

在有房間能力的場景，模型可提出 `stay`、`follow`、`approach` 或 `bed`。同行時在玩家附近取樣，檢查完整路徑和安全距離，優先選擇不擋視線的位置。`approach` 需要可用的注視目標和站位。物品動作有獨立回執，優先於社交移動。玩家靠近不會自動生成一起看過物品的記憶。

## 畫稿和安靜時的反應

用 M、畫稿按鈕或場景中的漫畫打開三頁稿件，畫面上可以翻頁和收起。桌面另有左右方向鍵。第二頁接受明確的留白或重畫建議。新版本下一次約會才生效。相機方向、頁面停留、折返和距離變化是觀察值，無法判定喜好。

前景約會空閒時，遊戲會詢問模型是否主動接話、邀請看畫稿、看向別處或等待。輸入文字能中止主動回合。按住 V 可打斷語音並開始錄音。送出前仍需核對轉錄。這項功能沒有開啟常駐麥克風。

## 導航和語音指向

- `YiningNavigationController` 使用 AI Navigation 2.0.17。`Navigation` 載入已烘焙的 NavMesh，角色等到場景啟用後才在出生點綁定。選站位時會避開玩家到目標的視線，操作後轉身面向玩家。只在移動家具後重設禁行區並重新烘焙。為避免初始鏡頭與移動方向相反，水平轉向保留在 Player 根節點，相機只保存俯仰角。
- `CaptureForTurn` 只對可見但未能直接觸及的目標評估路徑。有效的 `approach_<id>` 能力允許先移動。一般動作預算 5 秒，帶路徑的動作 18 秒。若玩家阻路、目標狀態改變或逾時則中止。`-XR` 預設啟用左搖桿移動，可用 `-XR -RoomScaleOnly` 關閉。模擬模式可按 I、J、K、L。
- 開始錄音時只接收前 8 秒內的選擇。錄音期間可點選物品或按右手扳機換目標，長句不會讓選擇過期。握把與扳機同一幀按下時先開啟錄音，鬆開握把前接收最後一次點選。結束錄音後最多鎖定 30 秒。`SubmitReviewed` 比對畫面物品和當前快照。玩家確認後才更新指向時間。目標失效時提示只送文字，不會自動綁定下一個瞄準物。頭顯失去追蹤會暫停指向與移動，右手在握住時失去追蹤會取消該次錄音。

## 場景與互動

- `YiningDemo.unity` 的 `Room/Bedroom` 是 6 × 5.72 公尺的臥室。`Assets/Environment/Bedroom.yiningroom` 列出 13 個網格。`Scripts/Bedroom` 的編輯器匯入器讀取這份清單，依名稱產生家具、床品、窗景與桌面細節，共用 `Materials/Environment/Bedroom.shader`。開啟場景就能預覽，播放器直接載入網格。請保留清單中子資產的名稱及順序和原本的 .meta，避免場景參照失效。
- 移動家具時一併檢查子物件的碰撞體，再用 `Tools/Yining/WH - Prepare Room` 更新八個禁行區，在 `Navigation` 重新 Bake 並存檔。烘焙與角色使用相同的 0.22 公尺半徑和 1.65 公尺高度。重烘焙需要重新檢查輸出檔內容及摘要。編輯 `config/story.json` 的 `finals.layout` 同步固定陳設。模型可根據這些資料回答背景問題，只有當前可見且通過驗證的互動目標能執行動作。
- 角色根節點維持等比。六個 `RoomItem` 都有固定語意 ID、獨立碰撞體和 `LookPoint`。`config/objects.json` 提供名稱與動作清單。未在程式實作的動作會在重建時拒絕。`YiningClientPlayer.cs` 透過獨立的 partial 方法裝配桌面與 XR 共用的 Player、相機和 UI。
- `Scripts/Client/InteractionContracts.cs` 對應 [協議目錄](../protocols)。[Unity 6.7 JsonUtility](https://docs.unity.com/en-us/engine/6000.7/script-reference/unityengine/jsonutility) 依欄位序列化，集合採物件包裝，因此記憶 API 回傳 `{"items":[...]}`。`AgentBridge.cs` 僅接受 `127.0.0.1` 的 HTTP 服務，關閉重新導向、代理，請求預設 150 秒逾時。程式不更改 Unity 全案的明文連線設定，不在玩家端存取模型密鑰。
- `YiningClient.cs` 是唯一的輪次協調器。`Submit` 在忙碌時回傳 false。協調器核對協議、turn、revision 及不重複的 action ID，再依序播放前句、執行、回報、播放後句。已發生的物理效果在打斷時仍回報原有 action ID。連線異常只對相同回執重試一次，不重新執行場景效果。應用程式若在回執確認前崩潰，尚無本地耐久化 outbox 保證補送。
- `DemoWorld.cs` 在快照和執行期間比對位置、旋轉、可用性與燈狀態。物品被移動時舊 revision 失效。桌面動作驗證前方、1.4 公尺範圍和遮擋，等待 `IsLookingAt`，指向另需 `IsPointing`，連續穩定 0.48 秒才成功。燈須有可用 Light 且讀回狀態確實改變。燈是直接場景切換，未實作手指按壓與開關物理。失敗動作不發送成功觀察。`MockWorld` 永遠不會製造場景成功證據。
- 共同參與的演示判據為實際執行成功，且結束時玩家相機在 4 公尺內可看見目標、連線沒有被其他碰撞體遮住。這是同屏可見代理，無法證明玩家確實看向該物體。整合場景時可改接明確確認操作、手柄交互或取得授權的其他證據。臥室場景另有本機互動指令，詳見「臥室互動」。
- `YiningPlayer.cs` 以 [GetDeviceAtXRNode](https://docs.unity.com/en-us/engine/6000.7/script-reference/unityengine/xr/inputdevices/getdeviceatxrnode) 讀取左右手資料，與桌面共享 `DemoWorld.Pick`。`DialogueView.cs` 使用 UGUI 的普通面板與開發面板。`YiningIme.cs` 對接專案鎖定的 Input System 之 `onIMECompositionChange` 和 `SetIMECursorPosition`。Windows 的姓名與對話欄使用原生編輯控制項處理候選字和貼上，其他平台保留 Unity 輸入。不同鍵盤配置仍須實機確認。

## Windows 本機語音

`.\scripts\play.ps1` 開啟啟動器，按「安装并试听晴」可使用[以寧 · 晴](TTS.md)。這個選項由啟動器管理獨立合成程序，載入失敗時保留字幕，不會換聲。「本地默认」安裝語音包後優先使用 Kokoro，否則使用 Windows OneCore 的 Microsoft Huihui。切換語音設定前先停止原有服務。若分開啟動預設語音，請在服務端執行 `.\scripts\start-agent.ps1 -LocalVoice`，播放器端執行 `.\scripts\play.ps1 -NoAgent -LocalVoice`。可用下列命令查詢已安裝的聲線。

```powershell
powershell.exe -NoProfile -File scripts\speech-local.ps1 -ListVoices
```

本機合成只在顯式啟用時接受文字。「晴」透過本機管道合成，Kokoro 在 Agent 內合成，Windows 備用語音透過標準輸入傳給固定腳本，音訊只留在記憶體。Unity 的 LocalSpeech 解碼 PCM16 後交給角色的 AudioSource。缺少聲線或合成失敗時保留字幕。按 V 使用本機麥克風。僅字幕的故事不會標記為已聽完。

## 自訂語音服務

實作 `IRecognitionProvider` 和 `ISpeechPlaybackProvider`，在場景啟動後且空閒時呼叫 `client.BindSpeech(recognizer, playback)`。不得再建第二個對話協調器或重複播放。`Listen` 僅於授權及按鍵觸發後採集，`RecognizeAsync` 回傳逐輪的文字、locale、UTC 時間範圍及可選置信度。20 秒未放開、10 秒辨識期限、空結果和中斷都應停止採集。辨識結果在確認之前不送 Agent。

`Supports(locale, voiceProfile)` 只回報服務已知支援的能力。`PlayAsync` 使用傳入的角色 `Voice` 音源，對應 `SpeechRequest` 的文字、輪次、識別碼、語速、音高、音量與語氣。啟動後同一幀可呼叫 `YiningLipSyncController.BeginVisemes(speechId, cues)`，cue 時間單位為播放秒數。沒有可用時間戳時讓口型讀取實際振幅。停止、失敗與取消必須清理音訊、嘴型和延遲回呼。provider 要遵守 CancellationToken，並將 Unity API 操作切回主執行緒。`MockSpeech` 從不宣告支援任何真實聲線，僅限自動測試 `--yining-probe` 的轉錄固定為「我喜歡烏龍茶」。短音只用於測試口型、播放權限與取消。

## 臥室互動

在約會進行中，以文字或確認後的語音輸入「走到窗邊」「拿起紅茶」「遞給我」「放回原位」「坐下」「站起來」。Unity 的 `WHRoomInteraction` 解析明確指令，`YiningClient` 協調角色移動與物品操作。請等待開場動作結束，每次送出一條指令。驗收時同時檢查角色位置、物品歸屬與回覆，受阻時應回報失敗。

桌面移動回歸測試為 `DesktopBackOffBedSettlesOnFloorWithoutInput`。錄音預設使用系統麥克風，可在啟動前設定環境變數 `WH_MIC`，指定日誌 `[WH/Mic]` 列出的裝置編號（從 0 開始）。更換音訊裝置後請重新核對編號。
