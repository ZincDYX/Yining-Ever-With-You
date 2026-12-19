# Unity 與 Agent 互動介面 1.0

用 scripts/start-agent.ps1 啟動 127.0.0.1:8765，GET /health 顯示實際 provider。protocols/turn.json 是兩端共用輸入。UTF-8 JSON，UTC 時間含時區，座標為公尺，Y 朝上。新一輪產生新的 request_id 與 turn_id，同一請求重試沿用原值。啟動時換 session_id，跨會話沿用 profile_id。POST /v1/turns 會按需建立會話。

## 場景介面

使用 Assets/Prefabs/Character/YiningCharacter.prefab，Scale 1。將唯一 Camera 頭部交給 BindPlayer，移動根節點時以 SetWalkSpeed 驅動動畫。房間對象掛 RoomItem，配置固定 ID、碰撞體、LookPoint 和狀態。以 DemoWorld 對接 IWorldStateProvider.Capture 及 IActionExecutor.ExecuteAsync。所有可操作內容需同時在 config/objects.json、當前快照及執行器中可用。增減物品、移動或佔用時更新 revision。指向必須隨當前輪附 ID 與時間。

按 TurnPlan.actions 次序執行。每一步都先檢查位置、遮擋、revision 和互斥鎖，失敗立即停止後續步驟。POST /v1/actions/results 帶原會話、輪次、計畫及動作 ID。成功須提供一項實際觀察，包含唯一 event_id、actor、target_id、action、participants 與 active。玩家可見是原型的共同參與代理指標，正式場景建議使用雙方確認。取回 speech_after 才播報結果。MockWorld 不可製造成功經歷。正式行走、抓取、坐下、交付由場景執行器完成路徑、手部與物理判據後再註冊。

## 語音與記憶介面

使用 YiningClient 協調錄音與朗讀。播放時可先打斷再開始錄音。Unity 將 WAV 交給 8766 的本機 Whisper，確認後透過 8765 提交 text 和 source=asr，改寫後送出則為 text。預設 Windows 朗讀使用 Agent 的 /v1/speech，選用 Azure 才經 8767。8768 的創作台有獨立的錄音與草稿，不共享遊戲存檔。空轉錄不提交。按 speech_id 與 turn_id 過濾舊事件，對人物唯一 Voice 音源送音訊及以播放秒數為基準的 viseme。無音素時用 RMS。取消時清除音訊並 POST /v1/turns/{turn_id}/cancel，內容為 profile_id、session_id。正式 TTS 需先取得 zh-TW 能力，記錄缺少音色或時間戳的降級。協議 ASRResult、SpeechRequest、SpeechPlaybackEvent 以 protocols 內 JSON Schema 為準。

GET /v1/memories?profile_id=fixture。PATCH /v1/memories/{id}?profile_id=fixture 的 JSON 為 {"value":"紅茶"}，DELETE 同路徑移除單條。確認後才 POST /v1/memories/clear，內容 {"profile_id":"fixture","confirm":true}。只在開發介面查 /v1/trace/{turn_id}?profile_id=fixture 及 /v1/state?profile_id=fixture。

## 場景綁定範例

[預製人物](../unity/Yining-Ever-With-You/Assets/Prefabs/Character/YiningCharacter.prefab) 的根節點提供 [YiningCharacterController](../unity/Yining-Ever-With-You/Assets/Scripts/Character/YiningCharacterController.cs)。控制器在 Awake 查找同節點的表情、視線、手勢和 Voice。場景內的相機應保留在人物外。依下表在編輯模式配置，再進入 Play。既有 YiningDemo 已配置。

| 物件 | 欄位與責任 | 限制 |
|---|---|---|
| DemoWorld | items 填唯一 RoomItem 陣列，player 指向 Camera，character 指向人物，tabletopRadius 預設 1.4 m | Awake 建立索引。動態裝配時須在物件啟用前完成 Initialize |
| YiningClient | player 與 character 沿用上述引用，world 指向 DemoWorld，profile 預設 local_demo，endpoint 預設回環 8765 | 序列化欄位目前為具體 DemoWorld。換掉整套世界時需同步轉接選取、Find、revision 和 UI，不可只掛一個介面實作 |
| RoomItem | objectId、displayName、lookPoint、可用性、Collider，燈另接 Light 與明暗材質 | 世界狀態以現場觀察為準，移動已選物件後重驗舊版本請求 |
| 語音 | [SpeechAdapters](../unity/Yining-Ever-With-You/Assets/Scripts/Client/SpeechAdapters.cs) 定義識別、合成、事件與取消 | 只在主執行緒且客戶端閒置時替換，不建立第二個音源 |

場景的導航迴圈可以使用下列呼叫。head 為玩家頭部 Transform，speed 來自實際速度，target 是已驗證的 LookPoint。

```csharp
actor.BindPlayer(head);
actor.SetWalkSpeed(speed);
actor.LookAt(target);
bool accepted = actor.PointAt(target);
```

accepted 僅表示受理。需等待 IsLookingAt(target) 和 IsPointing，再檢查目標可用性，結束或取消調用 ClearPoint() 和 LookAtPlayer()。正式移動由場景的導航更動根節點。

在已取得同意並建立 provider 後可執行以下接線。recognizer、playback 分別實作 IRecognitionProvider、ISpeechPlaybackProvider。

```csharp
if (!client.Busy)
    client.BindSpeech(recognizer, playback);
```
