[简体中文](README.zh-CN.md) · [Architecture](docs/ARCHITECTURE.md) · [Client](docs/CLIENT.md) · [Integration](docs/TEAM_INTERFACES.md)

# Yining: Ever With You

*Every moment with you becomes a part of her.*

Shen Yining / 沈以寧 is a fictional adult character. It is your first visit to her home. Tell her you prefer oolong, look at a book together and restart both programs. Ask about the book or change your preference to black tea. Watch which cup she points to on your next visit.

**0.1.0 · Windows x64 desktop prototype.** Includes the Unity project, the creator’s integrated VRM and a local Python service. The same player offers a simulated ray and experimental OpenXR support.

## First visit

Install Git, 64-bit Python 3.10–3.13 with Tk and a licensed Unity **6000.7.0f1** Editor with Windows Standalone support. Close the Editor before building. Set `UNITY_EDITOR` to the full path to Unity.exe if Hub uses a custom directory. Read the [model terms](MODEL_LICENSE.md).

```powershell
git clone https://github.com/ZincDYX/Yining-Ever-With-You.git
Set-Location Yining-Ever-With-You
.\Start.cmd
```

To try the [continuity experiment](docs/CONTINUITY.md), run `.\Start.cmd -Continuity` with a streaming provider that accepts strict JSON Schema. Choose a fresh save and opt into personal notes if you want to test recall across visits. The regular launcher and `-Grounded` remain available.

Double-click **Start.cmd** on later visits. Enter your own model ID and key. The public DeepSeek base URL is prefilled for a new installation. For another Chat Completions service, change the URL first. The default is 流式对话 SSE, local Mandarin recognition and the [Qing voice](docs/TTS.md). Saved connection settings take precedence. Select desktop, PCVR or simulated ray and click **启动游戏**. The launcher offers to build the player and prepare missing components. Keep it open during play. Allow about 15 GB for Qing, including 4.54 GB of model weights. A supported GPU streams locally. CPU synthesis waits for a full utterance. The Mandarin model is about 127 MiB.

Use **导出最近耗时** to export up to five recent player turns while the game is running, without making new model requests. **一键诊断** also tests the selected provider with a synthetic memory task (potentially billable), local recognition with a sample, and installed local playback after stopping the game service. Share only the generated JSON in `runtime/diagnostics/`. Reports omit text, audio, endpoints, keys, model IDs, file paths and save identifiers. No report is uploaded automatically.

- Press **T**, enter `我喜歡烏龍茶` and press Enter. Try `推薦喝什麼`, `我們約好在遊戲裡一起看書`, `一起看第一本書吧` and `切換燈`. After restarting ask `上次看了什麼書？`. Send `我現在更喜歡紅茶` and repeat the recommendation. The UI uses Traditional Chinese.
- WASD moves, right drag turns, Home returns, left click selects an object for eight seconds. F2 opens memory management, Esc interrupts or opens the menu. Hold **V** to speak. Release, check the transcript and press Enter. The launcher defaults to [local Mandarin ASR](docs/ASR.md) and [offline Mandarin synthesis](docs/TTS.md) with the selected voice. Only the standard voice can fall back to Windows. [Azure speech](docs/TTS.md) is optional and sends spoken lines to Azure.
- `.\scripts\play.ps1 -Sim` or F6 enables simulated aiming with Space. `.\scripts\play.ps1 -XR` requests PCVR with an active OpenXR runtime. Move with the left stick, click it to sit or stand, and snap turn with the right stick. Use the right trigger to select, right grip to talk and X to open the menu. A picks up or returns an item, the left trigger offers it, and B resets it. Headset and controller support is unverified.
- Text only with a separate simulated world and save file is available via `.\scripts\start-agent.ps1 -Cli`. Type `/list`, `/clear` or `/quit`. For the Editor, run `.\scripts\start-agent.ps1` in one terminal and `.\scripts\unity.ps1 open` in another. Play `Assets/Scenes/YiningDemo.unity`. Use `CharacterTest.unity` for isolated character controls.

Choose **新遊戲** or **讀取存檔** on the title screen or from the in-game menu (Esc). Starting a new game from an existing visit creates a separate save after you confirm your profile. Loading a save reloads the room, then shows the selected visit. On relaunch, the launcher selects its default file. Use **讀取存檔** to select a different visit.

On Windows, click the name field to use the system IME or choose **貼上** to paste. On a new save, choose a gender or **不透露** and optionally enter a nickname. The name button toggles between the entered name and a repeated last letter, with the actual form of address shown before confirmation. The choice is stored with the save. Older saves can complete this step once. Clearing memories keeps this profile. Resetting the save removes it. The configured conversation model receives this information, so use a nickname.

Press **T** to type, including Chinese IME input. Local speech recognition can preview an unfinished recording while you hold **V**. Release to run the final pass, edit the result and confirm it. The partial text stays on the computer. The optional **手記 → 心情** page shows live values and changes from the latest recorded psychological event. Select **釘在角落** to see a compact view while talking, then **取消釘選** on that page to hide it.

For the optional companion, start a game first. In a second PowerShell window at the repository root, run `.\.venv\Scripts\python.exe scripts\monitor.py` and open [the local dashboard](http://127.0.0.1:8787). Add `--legacy` if you selected the older desktop save in the launcher. The dashboard shows personal memory entries, so keep it outside the recording area unless using a demo save. It listens only on this computer. Press Ctrl+C to stop it.

## Anniversary visits

Choose **新遊戲** to start your first home visit on your first anniversary. Aim at a prop for 2.4 seconds or point to it directly. Camera direction approximates attention. End the day with **結束今天** and choose **下一次約會** to advance. Five daily outcomes allow another visit. After a farewell, **新遊戲** keeps the completed story in the list.

The [anniversary story](config/story.json) supplies the character and the couple's shared backstory. The game keeps session memories separate. Build the checked-in `YiningDemo` scene directly. Rebuilding the original demo layout would replace the baked navigation setup. The bedroom has a quilted bed by the window, a drawing desk, a record player and bookshelves. Paths take account of the furniture. The six tabletop objects keep their original identifiers. Yining checks the destination again before reporting success.

During recording, select an object before releasing V or the right grip. Check its name before sending the transcript. Looking elsewhere during recognition leaves the reviewed selection unchanged. A lock expires after 30 seconds. Stick travel is on by default. To disable it, run `.\scripts\play.ps1 -XR -RoomScaleOnly`. In simulation use I, J, K and L. One optional ending includes a first-person knife attack and a cut to black.

Press M or select the comic to read its three pages. Use the arrow keys or the page buttons. Tell Yining whether you want to keep or redraw the blank second panel. Your confirmed suggestion changes the next visit’s copy. Looking at the page alone leaves it unchanged. Hold V to interrupt and speak.

### Moving around together

On the first visit Yining walks in and sits on the edge of the bed. Press **B** to sit beside her, **C** for the desk chair and **E** to return to your previous standing position. Toggle **F** to invite her to walk along. The same controls are available on the right. Keep the aisle clear. Shared seating gives the model one opportunity per visit to adjust affinity based on how she feels.

## What persists

```text
Unity input + room state → FastAPI → retrieve evidence → appraisal → plan
       ↑                                   ↑                         ↓
 VRM, subtitles and actions ← validate ← proposal          model review
       └──────── observed outcome → SQLite → next session
```

The character uses stable traits, relationship state and transient affect. Event replay supports correction and removal. Only successful observations with evidence of joint participation can become shared episodes. Camera visibility is a proxy for attention. The lamp resets with the scene. [Memory](docs/MEMORY.md) · [Psychology](docs/PSYCHOLOGY.md) · [Architecture and limitations](docs/ARCHITECTURE.md).

Use [scripts/model.cmd](scripts/model.cmd) on Windows to enter a Chat Completions base URL, model ID and key. Test with a synthetic memory, then start the game and keep the window open. Stop any existing Agent on port 8765 first. Choose 流式对话 SSE (live) for the default episode flow. The model proposes the reading, emotional response and draft together. A strictly passive turn can use one combined independent review. Writes, action requests and relationship events normally require separate input and response reviews. Run 录制预检 before recording to test the chosen model, microphone inventory, recognition sample, playback and memory settings. Device enumeration cannot verify a real microphone recording. Disputes, retries and rewrites cost extra. Enable life excerpts to save personal notes. Check the actual flow, notes and mode in /health. During an active visit, pointing, gaze and quiet moments can also trigger billable requests. The model chooses whether to wait, look, offer the comic or talk. The launcher requires a model. Deterministic fixtures are limited to development and benchmarks. A failed performance shows a diagnostic. Independently verified player input can still be saved in the input_only phase. A rejected line cannot execute actions or count as delivered.

The model launcher uses a separate save by default. Opt in to reuse the original save, store short personal excerpts (including verified relationship statements) and the character’s tentative impressions and plans, or save connection details with current-user Windows DPAPI. The service receives the current input, up to twelve recent exchanges and six earlier excerpts, relevant memories, authored context, scene data and psychological state. Avoid entering private information. The [environment template](.env.example) is informational. No automatic dotenv loading. To use an already installed compatible server from the command line, set its actual model name and endpoint in one terminal.

```powershell
$env:YINING_PROVIDER = 'chat'
$env:YINING_CHAT_URL = 'http://127.0.0.1:11434/v1/chat/completions'
$env:YINING_MODEL = Read-Host 'Installed model ID'
.\scripts\start-agent.ps1
```

In a second terminal run `.\scripts\play.ps1 -NoAgent` only after verifying the foreground service. Supply `YINING_API_KEY` through a protected environment when required. Never put credentials in Unity. A remote HTTPS provider can receive the current input, selected memories, state and object IDs. Obtain consent first. Local SQLite files in `runtime/` are unencrypted. F2 lets you correct preferences, delete or clear with confirmation. Esc offers a separate profile reset. Deletion cannot remove external copies or backups. Keep the API on trusted loopback.

For local use with an existing Ollama installation you can also create an ignored `runtime/local-ollama.json` with `model` set to an installed model ID and `models` set to the absolute path of its Ollama model directory. No key is needed. With no saved profile or environment selection, the launcher uses this model on loopback port 11439. It only starts the local process on demand. In this keyless local profile, a speaker attribution error may trigger one additional on-device rewrite within the same time limit. No weights ship in Git. A CPU-only model can take over a minute per turn. For an interactive demo choose a faster compatible endpoint and check the measured time with the connection test.

## Development and troubleshooting

- [Unity project](unity/Yining-Ever-With-You) uses AI Navigation 2.0.17, URP 17.7.0, Input System 6.7.0, UniVRM v0.131.5, OpenXR 1.19.0, XR Management 6.0.0 and XRI 3.7.0. [Python](agent/src/yining_agent) uses FastAPI, Pydantic, Uvicorn and HTTPX with [pinned dependencies](agent/requirements.txt).
- [Configuration](config) · [Contracts](protocols) · [Character controls](docs/CHARACTER.md) · [Desktop and XR](docs/CLIENT.md) · [Character](config/character.json) · [Scenario](config/scenario.json).
- Troubleshooting. Stop a foreground server with Ctrl+C before changing modes. For a hidden server verify the recorded PID and listener in Resource Monitor first. A missing headset permits desktop use. A loopback model can run without a key. For Burst pipe timeouts, close the affected Editor, check Hub licensing and package resolution, then retry with the same Editor and inspect `runtime/build.log`. Keep the original project and package lock.

## Contributions and rights

Start each feature on your own branch from the latest `main`. Replace `feat/voice-input` with a name for your task.

```powershell
git switch main
git pull --ff-only
git switch -c feat/voice-input
```

See the [integration guide](docs/TEAM_INTERFACES.md) for scene and speech provider interfaces. Open a pull request into `main` with reproducible tests, attribution and no private data.

Original character design © 2026 锌镉. The ribbons incorporate a modified [Winter Accessory Set](https://booth.pm/zh-cn/items/7828035) by [mioha3](https://mioha3.booth.pm/). The source is public for review. General code reuse licensing is undecided. The intact model has separate terms and restricted avatar permissions. Never redistribute the accessory separately. [Code scope](LICENSE) · [Model](MODEL_LICENSE.md) · [Third-party credits and permission](THIRD_PARTY_ASSETS.md).
