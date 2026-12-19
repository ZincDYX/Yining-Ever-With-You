# Azure 語音合成

`YiningDemo` 可透過本機服務將 Agent 回覆轉為語音。預設使用 Azure
的 `zh-TW-HsiaoChenNeural`。服務監聽 `127.0.0.1:8767`，並透過網路
呼叫 East US 的 Azure Speech。

## 啟動

先依[客戶端說明](CLIENT.md#啟動)啟動 Agent。於另一個終端機，
從倉庫根目錄執行下列命令。前兩行只需執行一次。

### Windows PowerShell

```powershell
py -3.13 -m venv .venv-tts
.\.venv-tts\Scripts\python.exe -m pip install -r scripts/requirements-tts.txt
.\.venv-tts\Scripts\python.exe scripts/yining_tts.py
```

### macOS Terminal

```bash
python3.13 -m venv .venv-tts
./.venv-tts/bin/python -m pip install -r scripts/requirements-tts.txt
./.venv-tts/bin/python scripts/yining_tts.py
```

啟動時依提示輸入 Azure Speech 金鑰。看到 `Azure TTS ready on port 8767`
後保留終端機。若使用其他區域的 Speech 資源，將 `AZURE_URL` 中的
`eastus` 改為該資源的區域代碼。金鑰請勿提交至倉庫。

## Unity 驗證

1. 開啟 `YiningDemo`。進入 Play 前，在 Hierarchy 選取 `Yining`。
2. 在 `Yining Client` 的 `Tts Endpoint` 填入
   `http://127.0.0.1:8767/synthesize-stream`。
3. 按 Play，輸入「你好」並送出。確認角色朗讀字幕。
4. 播放途中點「打斷」，再送出「你叫什麼名字？」。確認舊語音停止，
   且下一輪可正常播放。

若需改用完整 WAV 播放，可將端點改為 `http://127.0.0.1:8767/synthesize`。
已在 macOS 的 Unity Play 模式驗證串流播放與打斷。Windows 尚待驗證。