# 以寧的語音

## 以寧 · 晴（錄製用）

双击项目根目录的 `Start.cmd`，选择「安装并试听晴」即可先听日常与冷声，不需要先构建游戏或填写对话模型资料。新安装默认选中「以寧 · 晴（自动）」。录制前确认实际显示「晴 · 单卡流式」或「晴 · CPU 整句合成（较慢）」。

- 安裝器從 PyTorch、PyPI 和 [Hugging Face 的 Qwen3-TTS 1.7B Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base/tree/fd4b254389122332181a7c3db7f27e918eec64e3) 取得公開軟體及模型。權重約 4.54 GB，建議專案所在磁碟預留 15 GB 或更多。環境在 `runtime/qing-env`，模型在 `runtime/voices/qing-base`，兩者均不進 Git。
- 安裝時依第一張可見 NVIDIA 顯示卡的運算能力選擇 PyTorch 版本。每次載入時再檢查 PyTorch 的 CUDA 支援、運算能力至少 8.0 及可用顯存至少 6 GiB。符合時使用單卡串流。顯存仍需和 Unity、VR 執行環境共享，建議先啟動頭顯環境再試聽。
- 未符合條件時使用相同權重及相同兩段合成參考音，在 CPU 上逐句生成。這需要較多主記憶體。CPU 路徑無法傳遞額外表演提示，語調可能不同，等候時間也較長。若錄製時太慢，可換用符合條件的電腦，或保留原片並在剪輯時加速等待。
- 「晴」不需要雲端語音帳號。執行時只透過本機管道讀取台詞和表演指示。當 Agent 選擇 `still` 時會改用冷聲參考，淡化口音並收住句尾，字幕保持原文。角色合成器不使用玩家錄音。對話及記憶仍會送往玩家自行設定的對話模型。按住 V 的語音辨識另需 `.\scripts\setup-voice.ps1`。
- 要查看完整安裝進度、下載中斷後重試或在開啟啟動器前預裝，執行 `.\scripts\setup-qing.ps1`。若 CUDA 環境無法正常安裝，可加 `-Cpu`。使用原始 1.7B Base 權重時也可先將上述公開版本的完整檔案放在 `runtime/voices/qing-base`，保持 `speech_tokenizer` 子目錄，再執行安裝。安裝器會檢查兩份權重與兩段參考音的 SHA-256。Python 套件仍需下載。
- 若「晴」載入或播放失敗，請先停止服務、釋放記憶體再試聽。選中「晴」時不會自動切換至其他聲線。若先前強制使用 Windows 語音，請先在同一 PowerShell 中執行 `Remove-Item Env:YINING_VOICE_ENGINE -ErrorAction SilentlyContinue` 再開啟啟動器。

## 本地默认（Kokoro 或 Windows）

在 Windows 執行 `.\scripts\setup.ps1` 和 `.\scripts\setup-speech.ps1`。後者會驗證下載檔的 SHA-256，將模型及授權檔放在 Git 忽略的 `runtime/voices`。下載中斷可重新執行，也可用 `-Archive` 指定已下載的 [sherpa-onnx 中文語音包](https://k2-fsa.github.io/sherpa/onnx/tts/all/Chinese-English/kokoro-multi-lang-v1_1.html)。模型來源為 [Kokoro-82M v1.1 zh](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh)，請保留 Apache 2.0 授權。此選項的模型權重不隨工程提交。

重啟遊戲與 Agent，選擇「本地默认」。播放後介面會顯示實際引擎。語音包缺失或第一段合成失敗時，系統會嘗試 Windows Huihui。需要強制使用備用語音時，在啟動 Agent 前執行 `$env:YINING_VOICE_ENGINE = "windows"`。兩者都無法使用時顯示字幕。正常遊玩不儲存音檔。這只描述合成端，對話文字仍會交給你在啟動器選的語言模型。

- `config/story.json` 的 `style` 與 `voice` 描述說話習慣，兩條正式模型路徑都會收到這些設定。語氣詞由模型依對話決定。固定劇情仍照作者定稿朗讀。
- `speech.delivery` 使用角色的表達策略與強度調整音高及音量。`speech.render` 在記憶體內轉換繁簡、分段、合成和淡入淡出。固定使用內建女聲 `zf_007`。興奮時前半句較快，遲疑時停頓較長。發音為普通話，沒有克隆真人或訓練臺灣口音。
- Unity 將 `rate`、`pitch` 和 `tone` 送到 `/v1/speech`。Kokoro 短句返回 WAV，長句支援 `X-Yining-Frames: 1`，格式為 24 kHz 單聲道 PCM16，每段以小端序 32 位元長度開頭，零表示結束。若播放中斷，不會從頭改用備用聲音重複朗讀。Unity 只調音量，口型取自實際聲音。

## 選用可理解表演提示的合成器

整合者可以在啟動服務時為已選定的 provider 提供 `speech_renderer(text, instruction)`。函式會收到角色台詞和單獨的表演提示，應回傳 24 kHz 單聲道 PCM16 小端序位元組。角色台詞與玩家原始錄音分開，Unity 不能在請求中指定網址、聲音檔或更換引擎。只有明確啟用並完成部署的 provider 才會走這條路徑，遊戲內顯示「情感語音」。若服務在播放前不可用，拋出 `RuntimeError` 即可交回本機引擎。

同一個 provider 可以提供 `speech_streamer(text, instruction)`，依序產出 24 kHz 單聲道 PCM16 位元組。每塊必須包含完整的樣本，合計最多 60 秒。Unity 送出 `X-Yining-Frames: 1` 時，即使只有一句話也會走串流。收到約 200 毫秒的音訊或收到短句的結束訊號就能開播。若連線中斷，服務會關閉迭代器並釋放合成器。開始回傳音訊後不會改用另一個聲音重播。未要求串流的用戶端仍取得 WAV。

兩種合成介面都可加上具名參數 `tone`，例如 `speech_streamer(text, instruction, *, tone)`。這個值與 Unity 接收的 `speech_style.tone` 相同。只有原本兩個參數的介面仍可直接使用。`clinging` 帶著笑試探，`relieved` 明顯鬆口氣，`still` 收起笑意，口音變淡，語尾下收，視線停在對方身上。合成器可依此切換同一聲線的韻律參考，字幕與記憶保留原句。

串流從 Agent 檢查完畢的台詞開始。合成器可以依整句決定韻律，邊生成邊傳送音訊。尚未通過記憶及動作檢查的模型草稿不會送往播放器。

例如 [Qwen3-TTS 1.7B CustomVoice](https://github.com/QwenLM/Qwen3-TTS) 可將表演提示傳入 `instruct`，用同一個內建聲音演繹不同情緒。使用遠端實作前要清楚告知玩家台詞的傳送目的地並取得同意。「晴」不使用這個遠端服務。

另一種做法是採用 [Qwen3-TTS 的 VoiceDesign 與 Base 流程](https://github.com/QwenLM/Qwen3-TTS#voice-design-then-clone)。先用文字描述音色，生成原創參考句，再由 Base 將合成語音與對應文字轉換成可重用的提示。每個角色使用固定的參考句，並在連線時驗證其摘要。此路徑的音色來自合成範本，語氣由措辭、韻律和停頓表現，沒有 CustomVoice 的逐句 `instruct` 控制。「晴」採用這個方法，兩段合成參考音在 `config/voice/qing/`。

`spoken_text` 只處理朗讀副本。連續省略號視為一次停頓，已有句末標點時不重複加停頓。`ease_pauses` 只處理 `speech_renderer` 完整輸出中的長靜音段，按語氣保留 220 至 460 毫秒，保護段落兩端、呼吸與正常語音。串流直接使用合成器產生的連續波形，避免在每個區塊重新計算音量或截斷尾音。字幕、記憶及引用檢查保留原文。

## 選用 Azure 臺灣華語

`zh-TW-HsiaoChenNeural` 透過本機代理 `127.0.0.1:8767` 呼叫 Azure Speech。使用前先確認可將角色台詞傳給雲端。

選用 Azure 時，先執行 `.\scripts\setup-voice.ps1 -Azure`，可在啟動服務前將 `YINING_AZURE_REGION` 設為資源的區域。預設為 `eastus`。在獨立終端執行 `.venv-tts\Scripts\python.exe scripts/yining_tts.py` 並輸入金鑰，再執行 `.\scripts\play.ps1 -AzureVoice`。只對同意送往 Azure 的台詞啟用。

Unity 串流客戶端傳 `X-Yining-Frames: 1`，按小端序 32 位元長度讀取 PCM 區塊。長度零表示正常結束，中途斷線不會當成已播完。未帶此標頭的測試工具仍取得原始 PCM。

### Editor 手動配置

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
後保留終端機。使用其他區域時，啟動服務前將 `YINING_AZURE_REGION` 設為該資源的區域代碼。金鑰請勿提交至倉庫。

## Unity 驗證

1. 開啟 `YiningDemo`。進入 Play 前，在 Hierarchy 選取 `Yining`。
2. 在 `Yining Client` 的 `Tts Endpoint` 填入
   `http://127.0.0.1:8767/synthesize-stream`。
3. 按 Play，輸入「你好」並送出。確認角色朗讀字幕。
4. 播放途中點「打斷」，再送出「你叫什麼名字？」。確認舊語音停止，
   且下一輪可正常播放。

若需改用完整 WAV 播放，可將端點改為 `http://127.0.0.1:8767/synthesize`。
已在 macOS 的 Unity Play 模式驗證串流播放與打斷。Windows 尚待驗證。

## 首包调度

仅在定向流式语音和语言模型共用一张显卡时，启动前设置 `YINING_SHARED_VOICE_GPU=1`。默认关闭。分卡或使用外部语言模型时，延后状态更新通常没有收益。

预合成和直接播放共用同一条音频读取路径。开始拉取音频时，尚未发出的记忆补录、归属核对和部分心理复核请求会短暂等待。收到首个非零 PCM 音频块、出错、关闭流或达到 1 秒上限时解除等待。原话解读、来源检查和台词审核仍可提交。重用预合成结果不会再次占用优先时段。

应用无法单方面暂停已经发给外部服务的请求。自管推理服务可在模型适配器提供同步函数 `set_voice_priority(seconds)`，提供该函数即表示共卡时启用。正数表示暂让算力的时限，零表示立即恢复。函数应快速返回，服务端必须自己设恢复时限，避免客户端断线后一直暂停。此接口不提供远程控制地址或认证信息。

性能评估分别记录合成首包和 Unity 提交到首个有效音频信号的时间。预合成可能发生在台词通过核验之前，弃用的草稿也会消耗算力，不能用合成耗时代表玩家等待时间。
