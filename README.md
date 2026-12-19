[简体中文](README.zh-CN.md) · [Architecture](docs/ARCHITECTURE.md) · [Client](docs/CLIENT.md) · [Integration](docs/TEAM_INTERFACES.md)

# Yining: Ever With You

*Every moment with you becomes a part of her.*

Shen Yining / 沈以寧 is a fictional adult character. It is your first visit to her home. Tell her you prefer oolong, look at a book together and restart both programs. Ask about the book or change your preference to black tea. Watch which cup she points to on your next visit.

**0.1.0 · Windows x64 desktop prototype.** Includes the Unity project, the creator’s integrated VRM and a local Python service. The same player offers a simulated ray and experimental OpenXR support.

## First visit

Use Windows PowerShell or PowerShell 7, Git, Python 3.10 (tested on 3.10.11) and a licensed Unity **6000.7.0f1** installation with Windows Standalone support. Allow network access for the first package restore. Review the [model terms](MODEL_LICENSE.md) before use.

```powershell
git clone https://github.com/ZincDYX/Yining-Ever-With-You.git
Set-Location Yining-Ever-With-You
.\scripts\setup.ps1
.\scripts\setup-voice.ps1
.\scripts\unity.ps1 build
.\scripts\play.ps1
```

If Unity is outside the standard Hub directory, set `$env:UNITY_EDITOR` to the full path of that version's `Unity.exe` before building. Close running Editors before batch commands. The committed scene is ready. Subsequent visits only need `.\scripts\play.ps1`. The launcher requires a Chat Completions model. Keep the window open during play. Speech setup uses Python 3.13 and downloads Whisper base. For keyboard input only, skip setup-voice and disable the microphone in the launcher.

- Press **T**, enter `我喜歡烏龍茶` and press Enter. Try `推薦喝什麼`, `我們約好在遊戲裡一起看書`, `一起看第一本書吧` and `切換燈`. After restarting ask `上次看了什麼書？`. Send `我現在更喜歡紅茶` and repeat the recommendation. The UI uses Traditional Chinese.
- WASD moves, right drag turns, Home returns, left click selects an object for eight seconds. F2 opens memory management, Esc interrupts or opens the menu. Hold **V** to speak. Release, check the transcript and press Enter. The launcher defaults to [local Whisper](docs/ASR.md) and [Windows zh-CN synthesis](docs/CLIENT.md). [Azure speech](docs/TTS.md) is optional and sends spoken lines to Azure.
- `.\scripts\play.ps1 -Sim` or F6 enables simulated aiming with Space. `.\scripts\play.ps1 -XR` requests PCVR with an active OpenXR runtime. Planned controls use the right trigger and grip, left stick and left primary button. Headset and controller support is unverified.
- Text only with a separate simulated world and save file is available via `.\scripts\start-agent.ps1 -Cli`. Type `/list`, `/clear` or `/quit`. For the Editor, run `.\scripts\start-agent.ps1` in one terminal and `.\scripts\unity.ps1 open` in another. Play `Assets/Scenes/YiningDemo.unity`. Use `CharacterTest.unity` for isolated character controls.

## Anniversary visits and writing

Choose **開始約會** to start your first home visit on your first anniversary. Aim at a prop for 2.4 seconds or point to it directly. Camera direction approximates attention. End the day with **結束今天** and choose **下一次約會** to advance. Relaunching resumes the current visit. Five daily outcomes allow another visit. The farewell ending requires a confirmed profile reset to start over.

After setup, open [scripts/studio.cmd](scripts/studio.cmd) to write and preview eight example interactions on loopback port 8768 (8766 is reserved for speech recognition). The editor is in Chinese. Only selected final entries go into [config/story.json](config/story.json). The Agent reads revisions on the next request. Drafts stay in that browser. Back them up before moving from a standalone file to the local editor. Review the public diff in [scripts/sync-story.cmd](scripts/sync-story.cmd) before typing `PUSH` on your existing feature branch. See the [Chinese authoring guide](README.zh-CN.md).

## What persists

```text
Unity input + six objects → FastAPI → retrieve evidence → appraisal → plan
       ↑                                   ↑                         ↓
 VRM, subtitles and actions ← validate ← proposal          optional chat
       └──────── observed outcome → SQLite → next session
```

The character uses stable traits, relationship state and transient affect. Event replay supports correction and removal. Only successful observations with evidence of joint participation can become shared episodes. Camera visibility is a proxy for attention. The lamp resets with the scene. [Memory](docs/MEMORY.md) · [Psychology](docs/PSYCHOLOGY.md) · [Architecture and limitations](docs/ARCHITECTURE.md).

Use [scripts/model.cmd](scripts/model.cmd) on Windows to enter a Chat Completions base URL, model ID and key. Test with a synthetic memory, then start the game and keep the window open. Stop any existing Agent on port 8765 first. Each text or confirmed transcript turn uses up to three potentially billable calls for interpretation, response with a preview of psychological changes, and a separate review of claims and actions. Gaze and pointing supply the target directly and can trigger two calls. The launcher requires a model. Deterministic fixtures are limited to development and benchmarks. Failed turns show a diagnostic and discard proposed changes.

The model launcher uses a separate save by default. Opt in to reuse the original save, store short lifestyle excerpts, or save connection details with current-user Windows DPAPI. The service receives the current input, up to four recent exchanges, relevant memories, authored context, scene data and psychological state. Avoid entering private information. The [environment template](.env.example) is informational. No automatic dotenv loading. To use an already installed compatible server from the command line, set its actual model name and endpoint in one terminal.

```powershell
$env:YINING_PROVIDER = 'chat'
$env:YINING_CHAT_URL = 'http://127.0.0.1:11434/v1/chat/completions'
$env:YINING_MODEL = Read-Host 'Installed model ID'
.\scripts\start-agent.ps1
```

In a second terminal run `.\scripts\play.ps1 -NoAgent` only after verifying the foreground service. Supply `YINING_API_KEY` through a protected environment when required. Never put credentials in Unity. A remote HTTPS provider can receive the current input, selected memories, state and object IDs. Obtain consent first. Local SQLite files in `runtime/` are unencrypted. F2 lets you correct preferences, delete or clear with confirmation. Esc offers a separate profile reset. Deletion cannot remove external copies or backups. Keep the API on trusted loopback.

For local use with an existing Ollama installation you can also create an ignored `runtime/local-ollama.json` with `model` set to an installed model ID and `models` set to the absolute path of its Ollama model directory. No key is needed. With no saved profile or environment selection, the launcher uses this model on loopback port 11439. It only starts the local process on demand. In this keyless local profile, a speaker attribution error may trigger one additional on-device rewrite within the same time limit. No weights ship in Git. A CPU-only model can take over a minute per turn. For an interactive demo choose a faster compatible endpoint and check the measured time with the connection test.

## Writing by voice

Open [the studio](scripts/studio.cmd) and select the microphone beside a question. After voice setup, local Whisper is selected by default. Windows offline dictation remains available. Audio is processed independently of the game. Browser recognition may send audio to a speech service. Review the text before adopting it as a draft. Local checks run after edits. Optional model polishing and review of saved editions require a configured provider and explicit consent. A separate selection dialog can write a private review copy outside the repository. See the [Chinese workflow](README.zh-CN.md).

## Development and troubleshooting

- [Unity project](unity/Yining-Ever-With-You) uses URP 17.7.0, Input System 6.7.0, UniVRM v0.131.5, OpenXR 1.19.0, XR Management 6.0.0 and XRI 3.7.0. [Python](agent/src/yining_agent) uses FastAPI, Pydantic, Uvicorn and HTTPX with [pinned dependencies](agent/requirements.txt).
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
