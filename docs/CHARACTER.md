# 沈以寧的角色控制器

角色使用 VRM 1.0、Humanoid Avatar、MToon 和 SpringBone。以下路徑相對於 `unity/Yining-Ever-With-You`。

## Prefab 與場景

使用 `Assets/Prefabs/Character/YiningCharacter.prefab`。來源模型為 `Assets/Models/Characters/ShenYining/ShenYining.vrm`，請保留配套的 .meta。站姿含髮飾高約 1.67 m，眼高約 1.51 m，右肩至腕約 0.43 m。這些數值用於場景定位。

儲存場景並退出 Play Mode 後，可從 **Tools → Yining → Setup Character Test** 補齊曲線、Mask 和 Animator。已有的 Prefab 變體會保留手調內容。**Validate Character Prefab** 可檢查引用，**Setup Demo** 用於建立整合場景。重導模型後，若 UniVRM 提示 Collider 或 ColliderGroup 同名，請核對 SpringBone 引用。

## 控制介面

```csharp
var actor = avatar.GetComponent<Yining.YiningCharacterController>();
actor.BindPlayer(activeCamera.transform);
actor.ApplyPresentation("happy", .65f, .25f, "wave", null);
```

`ApplyPresentation` 接受已經過校驗的顯示資料，依序套用表情、注視及手勢。傳入空注視點會回到玩家；若手勢鎖定，回傳 false，先前已套用的臉部和視線仍然有效。移動角色根節點由場景執行器控制，Scale 維持 1，朝向 +Z。使用 `SetWalkSpeed` 在大於 0.04 m/s 時切換到原地 Walk，停下切回 Idle。步頻目前固定，沒有路徑規劃、落腳修正或依速度縮放步幅。

| 層級 | 對應檔案與操作 | 運作方式 |
| --- | --- | --- |
| 動畫 | `Assets/Editor/YiningCharacterAnimations.cs` 與 `YiningGestureController.cs` | 基礎層 Idle 4.1 秒、Walk 1.08 秒循環。Upper 層使用 Mask 和 Rest、Wave、Nod、HeadTilt、Talk。動畫片段含可編輯的獨立標量曲線，驅動呼吸、擺臂、手勢與頭部偏轉。只有掛在這套程式化骨架上才會得到最終動作。未匯入第三方 FBX。 |
| 完成與互斥 | `PlayGesture`、`GestureFinished`、`CancelGesture` | 上身動作開始後讀取實際 Animator 完整狀態名稱、normalizedTime ≥ 1 和轉場狀態，發送 succeeded 並淡回 Rest。接受請求不代表完成。逾時 5 秒、取消、缺少狀態分別處理。同幀重複觸發和指向時的手勢會拒絕。必要時直接呼叫手勢元件的 `PlayGesture(name, true)` 只排下一個。 |
| 頭部與眼睛 | `YiningLookAtController.cs` | 玩家鏡頭和物體 LookPoint 透過 Transform 注入。目標丟失回到玩家，轉向背後時收回正面。目標 yaw 限 ±65°、pitch 限 ±48°，平滑係數為 1 − exp(−9 Δt)。胸、頸、頭共同分攤約 82% 的角度，VRM 的骨骼 LookAt 保留眼球限制。IsLookingAt 會檢查目標身份、收斂誤差小於 5°、頭朝向誤差小於 20°，僅為姿態驗收，不能證明玩家正在注視。 |
| 身體與手 | `YiningPoseRig.cs` | 讀取人形骨骼與原始局部姿勢，逐幀重算指定關節，不累加旋轉。角色專用兩段解析 IK 以雙臂實測長度解算。指向只伸至臂長的 94% 以內並保留彎肘空間。接觸腕點若超過臂長減 5 mm 則拒絕。環境組仍須負責遮擋、碰撞、物體歸屬和物理回執。 |
| 情緒、眨眼、嘴 | `YiningExpressionController.cs` | 依 VRM Clip 和 ExpressionKey 建立可用清單，沒有自訂 Pout、ForcedSmile 等資源。僅情緒做有界的 SmoothStep 交叉淡入，neutral 釋放情緒。眼皮和嘴取各自元件輸入，再由同一處寫入 UniVRM。當前 14 個預設的 overrideBlink / overrideLookAt / overrideMouth 都為 none。 |
| 時序 | `YiningBlinkController.cs`、`YiningLipSyncController.cs` | 眨眼預設間隔 2–6 秒，持續約 0.18 秒，測試可 SetSeed。音源在 LateUpdate 取樣，視線 8200、骨架 8500、表情 9500、VRM 11000，最後由套件執行眼球、表情和 SpringBone。這些常數是動作設計初值。 |

對長度 a、b 的上臂與前臂，設肩到腕距離 d、方向 n。肘部沿 n 的投影為 `u=(a²−b²+d²)/(2d)`，另一軸是向外及向下的肘部偏好向量投影到 n 的法平面後正規化，長度取 `sqrt(max(0,a²−u²))`。這使肩到腕的距離、選邊與拒絕條件可以直接驗證，也避免讓另一套手臂控制在 Animator 求值後覆寫姿勢。這套角色定制的兩段求解器不依賴額外 Animation Rigging 套件。若身形、骨架軸向或服裝改變，需要重做手腕扭轉和穿模檢查。

`PointAt(target)` 只開始動作，請等待 `IsPointing && IsLookingAt(target)`，在 `finally` 執行 `ClearPoint()` 和 `LookAtPlayer()`。觸碰則改用 `Reach(wristAnchor)` 與 `IsReaching`，容差 2.5 cm。左右手掌掛接點為 `YiningGestureController.LeftHand / RightHand`。現有 DemoWorld 未啟用拾取、交付或倒茶，IK 到位不會自行寫入共同經歷。

## 語音邊界

播放端只使用角色的 `Voice` 音源。若 TTS 支援音素，先將 provider 的代碼轉成有序的 `VisemeCue`，呼叫 `Voice.Play()` 同幀傳入 `BeginVisemes(speechId, cues)`。五個母音為 aa、ih、ou、ee、oh，其他值閉口。事件時間依據 `timeSamples / clip.frequency`，不使用 HTTP 請求時間。暫停或停止會清空，重新播放時需重綁。提供者還需送出對應的結束、取消或錯誤事件。

缺少事件時取 ch0 的 512 個預配置樣本，用 `clamp01(12 × (sqrt(mean(x²)) − 0.005))` 驅動 aa，時間平滑速率 15/s。這條路徑只有音量張合，安靜段和噪聲底必須用正式語音重新調校。測試音與模擬 viseme 都無法驗證台灣華語音色或發音準確度。

## Unity API

- [UniVRM v0.131.5](https://github.com/vrm-c/UniVRM/releases/tag/v0.131.5) 的本地 `Runtime/Components` 下核對了 Vrm10Instance、Vrm10Runtime、Vrm10RuntimeExpression、Vrm10RuntimeLookAt 和 ExpressionKey 的執行順序與輸入輸出。
- Unity 6000.7 [編輯動畫曲線](https://docs.unity.com/en-us/engine/6000.7/script-reference/unityengine/animationclip/setcurve) 和 [按秒轉場](https://docs.unity.com/en-us/engine/6000.7/script-reference/unityengine/animator/crossfadeinfixedtime) 對應 Editor 建立資產和執行時轉場。曲線、關節公式和測試音為專案自製。
- Unity 6000.7 [Prefab 變體](https://docs.unity.com/en-us/engine/6000.7/script-reference/unityeditor/prefabutility/saveasprefabasset) 和 [音源取樣](https://docs.unity.com/en-us/engine/6000.7/script-reference/unityengine/audiosource/getoutputdata) 對應變體保留引用與取樣陣列大小限制。
