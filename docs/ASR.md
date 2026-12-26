# 本機語音辨識

`YiningDemo` 預設使用 [sherpa-onnx 中文串流 Zipformer](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html) 在 CPU 上辨識玩家語音。按住 V（或點選「說話」）開始錄音時，Unity 將累積音訊分次送至 `127.0.0.1:8766`，文字框會顯示暫定結果。放開 V（或點「結束」）後補入末尾音訊，等候最後一個字再顯示確認稿。玩家可確認或修改後再送出。對話回覆仍由 `127.0.0.1:8765` 的 Agent 處理。

每次按下都有獨立的隨機識別碼 `X-Yining-Utterance`，不包含玩家或裝置資料。新版服務只解碼這次錄音中新增加的取樣，漏送一段可以從下一個累積前綴補回。放開按鍵、重錄或閒置 25 秒後丟棄舊狀態。舊版客戶端缺少識別碼時，每個請求獨立處理。

預覽請求帶有 `X-Yining-Partial: 1`，一次只允許一個預覽。音量、說話長度和 CPU 負載會影響出字時間，短句可能只見終稿。按 T 可使用中文輸入法修正，先確認候選字，再按 Enter 送出。

## 更新已有安裝

關閉舊遊戲與啟動器，在專案根目錄執行下列指令。若曾單獨啟動舊辨識服務，先從原終端按 Ctrl+C 關閉。

```powershell
.\scripts\setup-voice.ps1
.\scripts\unity.ps1 build
.\scripts\play.ps1 -XR
```

啟動後在另一個終端執行 `(Invoke-RestMethod http://127.0.0.1:8766/health).model`，結果應為 `zipformer-zh`。出現 `base` 表示仍在使用 Whisper。桌面試音可按 F4 切換裝置，先看音量條有無變化，再檢查暫定文字與完整轉寫。

## 啟動

建議先用 Python 3.13 執行 `.\scripts\setup-voice.ps1`，再開 `scripts/play.cmd`。啟動器會檢查 `GET /health` 的服務標識及版本，按需啟動本機辨識。ASR 只接受回環連線，轉錄使用 `POST /transcribe`、`X-Yining-ASR: 1` 和不超過 5 MB 的 WAV。原音只在記憶體處理，玩家確認後才把文字送給 Agent。錄音結束時鎖定有效指向。校對後仍保留 asr 來源，送出前比對畫面所示的物件與快照，失效時不改用下一個物件。

### 手動啟動服務

在倉庫根目錄執行下列命令。語音辨識環境使用 Python 3.13，與 Agent 的 Python 環境分開。

### Windows PowerShell

```powershell
py -3.13 -m venv .venv-asr
.\.venv-asr\Scripts\python.exe -m pip install -r scripts/requirements-asr.txt
.\.venv-asr\Scripts\python.exe scripts/install_mandarin.py
.\.venv-asr\Scripts\python.exe scripts/yining_asr.py
```

### macOS Terminal

```bash
python3.13 -m venv .venv-asr
./.venv-asr/bin/python -m pip install -r scripts/requirements-asr.txt
./.venv-asr/bin/python scripts/install_mandarin.py
./.venv-asr/bin/python scripts/yining_asr.py
```

安裝程式從 [官方發行頁](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models) 下載 `sherpa-onnx-streaming-zipformer-zh-int8-2025-06-30`，驗證 SHA-256 後存到 runtime，不隨程式庫發布。串流模型未安裝時保留 Whisper base 相容模式。看到 `Speech recognizer ready on http://127.0.0.1:8766` 後保留終端機。之後只需執行最後一行。按 Control-C 可停止服務。

另開終端機啟動 Agent，參考[客戶端啟動方式](CLIENT.md#啟動)。

## 操作與驗證

1. 開啟 `YiningDemo`。進入 Play 前，在 Hierarchy 選取 `Yining`，於 `Yining Client` 元件確認 `Use Local Recognition` 已勾選。
2. 按 Play，點「說話」後說「我想喝烏龍茶」，再點「結束」。若系統詢問麥克風權限，允許後重新錄音。
3. 確認文字框中的轉錄，必要時可直接修改。點「送出」後，檢查字幕是否回應烏龍茶的選擇。
