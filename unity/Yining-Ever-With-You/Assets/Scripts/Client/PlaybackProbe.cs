using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.Rendering.Universal;

namespace Yining
{
    //仅在显式测试参数下执行，使用独立回环端口和合成存档。退出码由实际断言决定。
    public sealed class PlaybackProbe : MonoBehaviour
    {
        string phase;
        YiningClient client;
        bool done;
        float started;
        bool silentOutput;
        readonly float[] master = new float[1024];
        int silentFrames;

        // Silence the test process before any scene can start an introduction.
        // The listener can also silence AudioSource.GetOutputData. For this
        // mode use the streaming PCM clock, never infer lip motion from it.
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void ConfigureProbeOutput()
        {
            var args = Environment.GetCommandLineArgs();
            if (Array.IndexOf(args, "--yining-probe") >= 0 && Array.IndexOf(args, "--silent-probe") >= 0)
                AudioListener.volume = 0f;
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Install()
        {
            var args = Environment.GetCommandLineArgs();
            int index = Array.IndexOf(args, "--yining-probe");
            if (index < 0 || index + 1 >= args.Length) return;
            var probe = new GameObject("Verification").AddComponent<PlaybackProbe>();
            probe.silentOutput = Array.IndexOf(args, "--silent-probe") >= 0;
            probe.phase = args[index + 1];
            probe.started = Time.realtimeSinceStartup;
            Application.runInBackground = true;
            Application.targetFrameRate = 60;
        }

        // The real voice renders and plays both sides of the action receipt.
        // The mock probe keeps its original, shorter deadline.
        bool FullVoice => Array.IndexOf(Environment.GetCommandLineArgs(), "--local-voice") >= 0;

        void Update()
        {
            if (silentOutput && !done)
            {
                AudioListener.GetOutputData(master, 0);
                if (AudioListener.volume != 0f || YiningLipSyncController.Rms(master) > 0f)
                {
                    AudioListener.volume = 0f;
                    Finish(2, "unexpected master output");
                    return;
                }
                silentFrames++;
            }
            if (!done && Time.realtimeSinceStartup - started > (phase == "course" ? 400 : FullVoice && (phase is "dates" or "slots" or "finale" or "desktop") ? 155 : 110)) Finish(3, "watchdog");
        }

        void Finish(int code, string result)
        {
            done = true;
            if (silentOutput) Debug.Log($"SILENT_PROBE master=0 frames={silentFrames}");
            CharacterProbe.Capture = null;
            Debug.Log($"YINING_EXIT phase={phase} code={code} {result}");
            Application.Quit(code);
        }

        IEnumerator Start()
        {
            if (silentOutput)
            {
                if (AudioListener.volume != 0f || Array.Exists(FindObjectsByType<AudioSource>(),
                        source => source.ignoreListenerVolume))
                {
                    Finish(2, "silent output unavailable");
                    yield break;
                }
                if (phase == "check-mute")
                {
                    yield return new WaitForSecondsRealtime(.35f);
                    if (!done) Finish(silentFrames > 0 ? 0 : 2, "mute preflight");
                    yield break;
                }
            }
            //手动展开嵌套协程，让每一个断言异常都能传播给批处理退出码。
            var frames = new Stack<IEnumerator>();
            frames.Push(Exercise());
            while (frames.Count > 0)
            {
                object next;
                try
                {
                    var top = frames.Peek();
                    if (!top.MoveNext())
                    {
                        frames.Pop();
                        continue;
                    }
                    next = top.Current;
                }
                catch (Exception error)
                {
                    Finish(2, error.ToString());
                    yield break;
                }
                if (next is IEnumerator inner) frames.Push(inner);
                else yield return next;
            }
            yield return new WaitForSecondsRealtime(.45f);
            Finish(0, "passed");
        }

        static void Capture(string name)
        {
            string dir = Path.Combine(Application.dataPath, "..", "Evidence");
            Directory.CreateDirectory(dir);
            //隐藏窗口没有可读取的交换链。直接让 URP 渲染当前相机帧及实际 UI。
            var cam = Camera.main;
            var canvas = Array.Find(FindObjectsByType<Canvas>(),
                item => item.renderMode == RenderMode.ScreenSpaceOverlay);
            bool portrait = name.StartsWith("portrait-", StringComparison.Ordinal);
            bool close = portrait || name is "angry" or "happy-wave" or "talk";
            var original = cam.transform.rotation;
            float fov = cam.fieldOfView;
            var target = RenderTexture.GetTemporary(1920, 1080, 24, RenderTextureFormat.ARGB32);
            var previous = RenderTexture.active;
            var pixels = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
            bool drawUI = !close && canvas && canvas.renderMode == RenderMode.ScreenSpaceOverlay;
            try
            {
                if (portrait)
                {
                    var actor = FindAnyObjectByType<YiningCharacterController>();
                    var head = actor.GetComponent<Animator>().GetBoneTransform(HumanBodyBones.Head);
                    cam.transform.LookAt(head.position + Vector3.up * .04f);
                    cam.fieldOfView = 14;
                }
                else if (close)
                {
                    cam.transform.LookAt(new Vector3(0, 1.35f, 0));
                    cam.fieldOfView = 21;
                }
                if (drawUI)
                {
                    canvas.renderMode = RenderMode.ScreenSpaceCamera;
                    canvas.worldCamera = cam;
                    canvas.planeDistance = .1f;
                    Canvas.ForceUpdateCanvases();
                }
                RenderPipeline.SubmitRenderRequest(cam, new UniversalRenderPipeline.SingleCameraRequest { destination = target });
                RenderTexture.active = target;
                pixels.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
                pixels.Apply();
                byte[] data = pixels.EncodeToPNG();
                File.WriteAllBytes(Path.GetFullPath(Path.Combine(dir, name + ".png")), data);
                Debug.Log($"YINING_IMAGE {name} bytes={data.Length}");
            }
            finally
            {
                if (drawUI)
                {
                    canvas.worldCamera = null;
                    canvas.renderMode = RenderMode.ScreenSpaceOverlay;
                }
                RenderTexture.active = previous;
                cam.transform.rotation = original;
                cam.fieldOfView = fov;
                RenderTexture.ReleaseTemporary(target);
                Destroy(pixels);
            }
        }

        sealed class StalledInput : IRecognitionProvider
        {
            public string Label => "Timeout fixture";
            public void Listen() { }
            public void CancelListening() { }
            public async Task<ASRResult> RecognizeAsync(CancellationToken token)
            {
                await Task.Delay(Timeout.Infinite, token);
                return null;
            }
        }

        IEnumerator LoseTarget()
        {
            var lamp = client.World.Find("lamp_01").GetComponent<Collider>();
            bool before = client.LampOn;
            var initial = client.Memories();
            while (!initial.IsCompleted) yield return null;
            int episodes = Array.FindAll(initial.Result, row => row.kind == "episode").Length;
            Require(client.Submit("切換燈"), "start action");
            while (client.Busy && client.State != DialogueState.Acting) yield return null;
            Require(client.State == DialogueState.Acting && client.LastTargetId == "lamp_01", "lost action");
            // Revoke availability after the intent and pre-action speech, while
            // the avatar is still turning. Use the ordinary executor and receipt.
            lamp.enabled = false;
            try
            {
                while (client.Busy) yield return null;
                Require(client.Error == "" && client.LastActionStatus == "failed" &&
                    client.LampOn == before && client.Subtitle.Contains("沒能完成"), "false completion");
                yield return null;
                Capture("action-unavailable");
            }
            finally { lamp.enabled = true; }
            var after = client.Memories();
            while (!after.IsCompleted) yield return null;
            Require(Array.FindAll(after.Result, row => row.kind == "episode").Length == episodes,
                "failure recorded as a shared event");
            yield return Turn("切換燈", "lamp_01");
            Require(client.LampOn != before, "retry did not toggle");
            Debug.Log("YINING_ACTION lost target, no change or episode, feedback delivered, retry succeeded");
        }

        IEnumerator RetryInput()
        {
            var speech = new MockSpeech { Fixture = "" };
            client.BindSpeech(new StalledInput(), speech);
            Require(client.BeginListening() && !client.BeginListening(), "overlapping capture");
            client.EndListening();
            while (client.Busy) yield return null;
            Require(client.State == DialogueState.Recovery && client.Error.Contains("逾時"), "ASR timeout");
            yield return null;
            Capture("voice-timeout");
            client.BindSpeech(speech, speech);
            Require(client.BeginListening(), "retry after ASR timeout");
            client.EndListening();
            while (client.Busy) yield return null;
            Require(client.State == DialogueState.Recovery && client.Transcript == "" &&
                !client.World.HasPendingVoiceContext, "empty ASR must clear target");
            speech.Fixture = "我喜歡烏龍茶";
            Debug.Log("YINING_RETRY overlap rejected, timeout and empty transcript recovered");
        }

        static UnityEngine.UI.Button Control(string name)
        {
            var go = GameObject.Find(name);
            return go ? go.GetComponent<UnityEngine.UI.Button>() : null;
        }

        static void Press(DialogueView ui, string name)
        {
            var button = Control(name);
            Require(button && button.interactable, "inactive control " + name);
            var t = button.transform;
            bool used = ui.PointAtUI(new Ray(t.position - t.forward * 1.25f, t.forward), true);
            Require(used, "ray missed " + name);
        }

        IEnumerator EditJournal()
        {
            var ui = FindAnyObjectByType<DialogueView>();
            ui.ToggleMemory();
            while (client.Busy) yield return null;
            yield return null;
            ui.SetHardware(true);
            Canvas.ForceUpdateCanvases();
            for (int i = 0; i < 64 && !Control("下個"); i++) Press(ui, "下一筆");
            Press(ui, "下個");
            yield return new WaitForSecondsRealtime(.2f);
            Capture("journal-ray");
            ui.SetHardware(false);
            yield return new WaitForSecondsRealtime(.2f);
            Capture("journal-edit");
            ui.SetHardware(true);
            Canvas.ForceUpdateCanvases();
            Press(ui, "更正偏好");
            while (client.Busy) yield return null;
            Require(client.Error == "", "edit failed " + client.Error);
            Press(ui, "合上");
            ui.SetHardware(false);
            var check = client.Memories();
            while (!check.IsCompleted) yield return null;
            Require(Array.Exists(check.Result, m => m.kind == "preference" && m.value == "紅茶") &&
                !Array.Exists(check.Result, m => m.kind == "preference" && m.value == "烏龍茶"),
                "journal edit not persisted");
            Debug.Log("YINING_JOURNAL world-space ray selected and confirmed red tea");
        }

        static void Require(bool ok, string reason)
        {
            if (!ok) throw new InvalidOperationException(reason);
        }

        IEnumerator Turn(string text, string target = "", string expected = "")
        {
            var actor = FullVoice ? FindAnyObjectByType<YiningCharacterController>() : null;
            double submitted = Time.realtimeSinceStartupAsDouble;
            bool playing = false;
            Require(client.Submit(text) && !client.Submit(text), "admission or re-entry");
            double limit = phase is "desktop" or "conversation" or "relationship" or "manuscript" or "roomchat" ? 55 : 26;
            var face = phase == "relationship" ? FindAnyObjectByType<YiningExpressionController>() : null;
            string tone = null;
            float smile = 0;
            bool settled = false;
            bool beforeVoice = false;
            double lastAudio = -1;
            bool held = false;

            void CheckAfterBeat()
            {
                if (!face || !actor || tone != "still" || !playing) return;
                if (actor.Voice.isPlaying)
                {
                    held = false;
                    lastAudio = Time.realtimeSinceStartupAsDouble;
                    return;
                }
                if (held || lastAudio < 0 || Time.realtimeSinceStartupAsDouble - lastAudio < .18) return;
                Require(face.Delivery == "still" && face.GetWeight("happy") < .06f, "hold eye contact");
                held = true;
                Capture("portrait-still-after");
            }

            double until = Time.realtimeSinceStartupAsDouble + limit;
            bool captured = false;
            var lips = phase == "desktop" ? actor.GetComponent<YiningLipSyncController>() : null;
            var shapes = new HashSet<string>();
            int voicedFrames = 0, matchingFrames = 0;
            while (client.Busy && Time.realtimeSinceStartupAsDouble < until)
            {
                // Measure the actual player clock, including model and transport latency.
                if (!playing && actor && actor.Voice && actor.Voice.isPlaying && actor.Voice.timeSamples > 0)
                {
                    playing = true;
                    double latency = Time.realtimeSinceStartupAsDouble - submitted;
                    Debug.Log($"YINING_FIRST_PLAYBACK seconds={latency:F3} clip={actor.Voice.clip.name}");
                }
                if (lips && actor.Voice.isPlaying && lips.Weight > .1f)
                {
                    if (voicedFrames++ == 3) Capture("portrait-speaking");
                    shapes.Add(lips.Vowel.ToString());
                    if (actor.GetComponent<YiningExpressionController>().Delivery != null) matchingFrames++;
                }
                if (face && face.Delivery == "still" && !playing) beforeVoice = true;
                if (face && face.Delivery != null && face.Progress >= .2f && tone == null)
                {
                    tone = face.Delivery;
                    smile = face.GetWeight("happy");
                    Capture("portrait-" + tone + "-onset");
                }
                if (face && tone != null && !settled && face.Progress >= .67f)
                {
                    settled = true;
                    float end = face.GetWeight("happy");
                    Debug.Log($"YINING_PERFORMANCE {tone} smile={smile:F2} to={end:F2}");
                    Capture("portrait-" + tone + "-hold");
                    Capture("reply-" + tone);
                    if (tone == "clinging") Require(smile - end > .2f, "smile release");
                    if (tone == "relieved") Require(end > .48f, "relieved smile");
                    if (tone == "still")
                    {
                        Require(smile < .06f && end < .06f, "unexpected smile on cold line");
                        Require(!FullVoice || beforeVoice, "reaction must start before speech");
                        Require(face.GetWeight("angry") > .1f, "missing tension");
                    }
                }
                // Audio can end well before the presentation receipt or date refresh returns.
                CheckAfterBeat();
                if (!captured && client.State == DialogueState.Acting)
                {
                    yield return new WaitForSeconds(.34f);
                    Capture("action-" + target);
                    captured = true;
                }
                yield return null;
            }
            Debug.Log($"YINING_SPEECH source={client.SpeechLabel} elapsed={Time.realtimeSinceStartupAsDouble + limit - until:F2}");
            if (lips)
            {
                yield return null;
                Debug.Log($"YINING_SYNC voiced={voicedFrames} expressive={matchingFrames} shapes={string.Join(",", shapes)} end={lips.Weight:F3}");
                Require(voicedFrames > 0 && matchingFrames > 0 && lips.Weight < .01f, "speech / face alignment");
            }
            Debug.Log($"YINING_TURN {text} id={client.LastTurnId} provider={client.Provider} target={client.LastTargetId} status={client.LastActionStatus} reply={client.Subtitle} error={client.Error}");
            Require(!client.Busy && client.Error == "" && client.State == DialogueState.Idle, "turn recovery");
            Require(client.SubtitleOnly == (phase == "silent"), "unexpected speech fallback");
            Require(client.LastTargetId == target && (target == "" || client.LastActionStatus == "succeeded"), "target " + target);
            Require(client.Subtitle.Contains(expected), "expected " + expected);
            if (phase == "relationship")
            {
                Require(client.Provider.StartsWith("chat:", StringComparison.Ordinal), "model response");
                Require(settled && tone != null, "expressive delivery");
                if (tone == "still" && FullVoice)
                {
                    while (!held && Time.realtimeSinceStartupAsDouble < until)
                    {
                        CheckAfterBeat();
                        yield return null;
                    }
                    Require(held, "missing post-playback observation");
                    yield return new WaitForSecondsRealtime(.74f);
                }
                else yield return new WaitForSecondsRealtime(.42f);
                Require(face.Delivery == null, "expression release");
            }
        }

        IEnumerator PlayerSetup(DialogueView ui)
        {
            if (!string.IsNullOrEmpty(client.Date?.gender)) yield break;
            var open = ui.Advance();
            while (!open.IsCompleted) yield return null;
            Require(ui.ChoosingProfile, "missing player setup");
            ui.ChooseGender(3);
            if (phase != "desktop") yield break;
            var field = FindAnyObjectByType<YiningTextField>();
            Require(field && field.characterLimit == 16 && Keyboard.current != null, "player field");
            EventSystem.current.SetSelectedGameObject(field.gameObject);
            field.ActivateInputField();
            yield return null;
            yield return null;
            Keyboard.current.OnIMECompositionChanged(new IMECompositionString("xiao"));
            yield return null;
            Require(field.text.Length == 0 && field.isFocused, "committed preedit");
            Keyboard.current.OnIMECompositionChanged(new IMECompositionString(""));
            Keyboard.current.OnTextInput('田');
            Keyboard.current.OnTextInput('小');
            Keyboard.current.OnTextInput('兰');
            yield return null;
            yield return null;
            Require(field.text == "田小兰", "IME text mismatch");
            Control("直接叫我").onClick.Invoke();
            yield return null;
            Capture("player-profile");
            EventSystem.current.SetSelectedGameObject(null);
        }

        sealed class ClipInput : IRecognitionProvider, IRecognitionPreview
        {
            readonly LocalRecognition recognizer = new();
            int frames;
            public string Label => recognizer.Label;
            public string Interim => recognizer.Interim;
            public void Listen()
            {
                // Test fixture is little-endian 16 kHz mono PCM16, never the user's microphone.
                var bytes = File.ReadAllBytes(Path.Combine(Application.dataPath, "..", "Evidence", "voice.pcm"));
                var samples = new float[bytes.Length / 2];
                for (int i = 0; i < samples.Length; i++) samples[i] = BitConverter.ToInt16(bytes, i * 2) / 32768f;
                var clip = AudioClip.Create("speech", samples.Length, 1, 16000, false);
                Require(clip.SetData(samples, 0), "clip load");
                frames = samples.Length * 3 / 4;
                recognizer.Begin(clip, false);
            }

            public void Poll() => recognizer.Poll(frames);
            public void CancelListening() => recognizer.CancelListening();
            public Task<ASRResult> RecognizeAsync(CancellationToken token) => recognizer.RecognizeAsync(token);
        }

        IEnumerator DesktopChecks(YiningCharacterController actor)
        {
            Require(client.Date.display_name == "田小兰" && client.Date.address == "兰兰" && client.Date.gender == "private", "player identity");
            var camera = Camera.main.transform;
            var saved = new Pose(camera.position, camera.rotation);
            var head = actor.Head.position;
            camera.position = head + actor.transform.forward * .57f + Vector3.up * .37f;
            camera.LookAt(head + Vector3.up * .04f);
            yield return new WaitForSecondsRealtime(.85f);
            Capture("close-face");
            camera.position = new Vector3(.261f, 1.65f, -1.66f);
            camera.LookAt(new Vector3(.261f, 2.06f, -2.16f));
            yield return null;
            Capture("window-sky");
            camera.SetPositionAndRotation(saved.position, saved.rotation);
            yield return null;
            client.BindSpeech(new ClipInput(), new LocalSpeech());
            Require(client.BeginListening(), "recognizer start");
            float until = Time.realtimeSinceStartup + 9;
            while (client.PartialTranscript.Length == 0 && Time.realtimeSinceStartup < until) yield return null;
            yield return null;
            string interim = client.PartialTranscript;
            Capture("speech-preview");
            client.EndListening();
            while (client.Busy) yield return null;
            yield return null;
            Capture("speech-review");
            Require(client.State == DialogueState.Review && client.Transcript.Length > 3, "ASR " + client.Error);
            Require(interim.Length > 0 && client.Transcript != interim, "missing incremental speech");
            Debug.Log($"YINING_ASR_PROBE prefix={interim} final={client.Transcript}");
            if (Array.IndexOf(Environment.GetCommandLineArgs(), "--probe-submit-asr") >= 0)
            {
                yield return Turn(client.Transcript);
                Require(client.Provider.StartsWith("chat:") && !client.SubtitleOnly, "voice round trip");
                Debug.Log("YINING_ASR_REPLY verified");
            }
            else client.CancelTurn();
            yield return null;
            var ui = FindAnyObjectByType<DialogueView>();
            ui.ToggleMemory();
            while (client.Busy) yield return null;
            Control("心情").onClick.Invoke();
            yield return new WaitForSecondsRealtime(1.3f);
            Capture("journal-before");
            Control("釘在角落").onClick.Invoke();
            ui.ToggleMemory();
            yield return null;
            yield return Turn("今天下課我把社團的聚餐推掉了，想早一點來陪妳。");
            Require(client.Provider.StartsWith("chat:"), "model");
            yield return new WaitForSecondsRealtime(1.2f);
            Capture("player-chat");
            ui.ToggleMemory();
            while (client.Busy) yield return null;
            Control("心情").onClick.Invoke();
            yield return new WaitForSecondsRealtime(1.2f);
            Capture("journal-after");
            var report = client.ReadMind();
            while (!report.IsCompleted) yield return null;
            Require(report.Result.events > 0 && report.Result.gauges.Length == 12, "insight");
            Debug.Log($"YINING_INSIGHT {report.Result.attitude} events={report.Result.events}");
            Control("釘在角落").onClick.Invoke();
            ui.ToggleMemory();
            yield return null;
            yield return Turn("欸，過來一點，像平常那樣叫我一聲好不好？");
            Require(client.Provider.StartsWith("chat:"), "model");
            Capture("player-address");
        }

        IEnumerator SwitchRoom()
        {
            var previous = client;
            while (previous) yield return null;
            yield return null;
            client = FindAnyObjectByType<YiningClient>();
            Require(client && FindObjectsByType<AudioListener>().Length == 1, "room reload");
            while (client.Busy) yield return null;
            yield return new WaitForSecondsRealtime(.35f);
        }

        IEnumerator LiveInputChecks(DialogueView ui)
        {
            ui.ToggleMemory();
            while (client.Busy) yield return null;
            Control("心情").onClick.Invoke();
            yield return new WaitForSecondsRealtime(1.3f);
            Capture("live-layers");
            Control("釘在角落").onClick.Invoke();
            ui.ToggleMemory();
            yield return null;
            client.BindSpeech(new ClipInput(), new LocalSpeech());
            Require(client.BeginListening(), "voice capture");
            float until = Time.realtimeSinceStartup + 9;
            while (client.PartialTranscript.Length == 0 && Time.realtimeSinceStartup < until) yield return null;
            int count = client.PartialTranscript.Length;
            client.EndListening();
            while (client.Busy) yield return null;
            yield return null;
            Capture("live-review");
            Require(count > 0 && client.State == DialogueState.Review && client.Transcript.Length > 3, "ASR " + client.Error);
            Debug.Log($"YINING_LIVE_ASR prefix={count} final={client.Transcript.Length}");
            client.CancelTurn();
            yield return null;

            var room = FindAnyObjectByType<WHRoomInteraction>();
            var view = Camera.main.transform;
            var original = new Pose(view.position, view.rotation);
            var tea = client.World.Find("tea_black");
            var target = tea.GetComponent<BoxCollider>().bounds.center;
            view.position = target + Vector3.up * .95f + Vector3.forward * .25f;
            view.LookAt(target);
            var ray = new Ray(view.position, view.forward);
            Require(room && room.Interact(client.World.Pick(ray), ray), "click to pick up");
            yield return new WaitForSecondsRealtime(1.2f);
            Require(room.Owner == WHRoomInteraction.Holder.Player, "pickup " + room.LastResult);
            var capsule = view.GetComponentInParent<CharacterController>();
            var collider = tea.GetComponent<BoxCollider>();
            Require(Physics.GetIgnoreCollision(capsule, collider), "own collider blocks player");
            var head = client.Room.Head;
            Require(client.Room.Seated, "expected seated companion");
            Vector3 destination = client.Room.Position + Vector3.left * .87f + Vector3.up * 1.47f + Vector3.forward * .29f;
            Vector3 start = view.position;
            for (float t = 0; t < 1; t += Time.deltaTime / 1.6f)
            {
                view.position = Vector3.Lerp(start, destination, t);
                view.LookAt(head.position);
                yield return null;
            }
            yield return new WaitForSecondsRealtime(.45f);
            Capture("live-offer");
            Require(room.Interact(null, new Ray(view.position, view.forward)), "offer to seated companion");
            until = Time.realtimeSinceStartup + 5;
            while (room.Owner != WHRoomInteraction.Holder.Yining && Time.realtimeSinceStartup < until) yield return null;
            Require(room.Owner == WHRoomInteraction.Holder.Yining && client.Busy, "handoff " + room.LastResult);
            while (client.Busy) yield return null;
            Debug.Log($"YINING_HANDOFF_RESPONSE {client.LastInitiative} subtitles={client.SubtitleOnly}");
            yield return new WaitForSecondsRealtime(1.15f);
            Capture("live-sip");
            yield return new WaitForSecondsRealtime(1.65f);
            Require(room.Owner == WHRoomInteraction.Holder.Yining, "lost grip");
            bool responded = client.LastInitiative == "speak" && !client.SubtitleOnly;
            Require(client.Submit("站起来"), "stand carrying");
            while (client.Busy) yield return null;
            Require(!client.Room.Seated && room.Owner == WHRoomInteraction.Holder.Yining, "stand with cup " + room.LastResult);
            Capture("carry-stand");
            room.ResetLab();
            Require(!Physics.GetIgnoreCollision(capsule, collider), "prop collision not restored");
            view.SetPositionAndRotation(original.position, original.rotation);
            Require(responded, "handoff response");
            Debug.Log("YINING_LIVE_HANDOFF seated with speech");

            var bass = client.World.Find("bass");
            Require(bass, "instrument in bedroom");
            var point = bass.LookPoint.position;
            view.position = point + Vector3.forward * .92f + Vector3.up * .62f;
            view.LookAt(point);
            Require(client.World.Pick(new Ray(view.position, view.forward)) == bass, "clear instrument ray");
            string before = client.LastTurnId;
            until = Time.realtimeSinceStartup + 9;
            while (client.LastTurnId == before && Time.realtimeSinceStartup < until) yield return null;
            Require(client.LastTurnId != before && client.World.Selected == "bass", "bass dwell");
            while (client.Busy) yield return null;
            Require(client.Error == "" && client.Provider.StartsWith("chat:") && !client.SubtitleOnly, "gaze feedback");
            Capture("live-gaze");
            view.SetPositionAndRotation(original.position, original.rotation);
            Debug.Log("YINING_LIVE_GAZE bass dwell with speech");
        }

        IEnumerator FinaleChecks(DialogueView ui)
        {
            var eye = Camera.main.transform;
            var initial = new Pose(eye.position, eye.rotation);
            var cat = client.World.Find("shelf_cat");
            Require(cat, "shelf keepsake missing");
            var group = cat.transform.parent;
            var chair = group.TransformPoint(new Vector3(-1.30f,.67f,-1.64f));
            eye.position = chair + new Vector3(.63f,.46f,.95f);
            eye.LookAt(chair);
            yield return null;
            Capture("coat");
            var center = cat.LookPoint.position;
            eye.position = center + group.forward*.83f + Vector3.up*.18f + Vector3.forward*.33f;
            eye.LookAt(center);
            yield return null;
            var ray = new Ray(eye.position, eye.forward);
            Require(client.World.Pick(ray) == cat, "shelf ray");
            Require(client.Attend(cat.Id, true), "point at cat");
            while (client.Busy) yield return null;
            Capture("lost-cat");
            Require(client.Error == "" && client.Provider.StartsWith("chat:") && !string.IsNullOrEmpty(client.Subtitle)
                    && (!FullVoice || !client.SubtitleOnly), "cat feedback");
            eye.SetPositionAndRotation(initial.position, initial.rotation);
            foreach (var line in new[] { "原来是你捡到的？你为什么没还我？", "我其实出轨了。", "我想跟你分手。" })
            {
                Require(client.Submit(line), "send dialogue");
                while (client.Busy) yield return null;
                Debug.Log($"YINING_FINALE answer={!string.IsNullOrEmpty(client.Subtitle)} voice={!client.SubtitleOnly} error={client.Error.Length}");
            }
            ui.AskEnd();
            var end = ui.Advance();
            while (!end.IsCompleted) yield return null;
            Require(client.Date.cinematic && ui.InFinale, "ending " + client.Date.ending);
            bool walked = false;
            int frame = 0;
            float rendered = 0;
            var nav = client.Character.GetComponent<YiningNavigationController>();
            while (ui.InFinale)
            {
                if (nav.IsMoving) walked = true;
                rendered += Mathf.Min(Time.unscaledDeltaTime,.075f);
                if (rendered > 1f + frame*.47f)
                    Capture("finale-" + frame++);
                yield return null;
            }
            Capture("kept");
            Require(walked && ui.OnCover && client.Date.phase == "finished", "missing approach or title");
        }

        IEnumerator SaveChecks()
        {
            var ui = FindAnyObjectByType<DialogueView>();
            var task = ui.OpenDates();
            while (!task.IsCompleted) yield return null;
            Require(task.IsCompletedSuccessfully && client.Date?.phase == "playing", "seeded save missing");
            string original = client.Date.display_name;
            int day = client.Date.day;
            yield return null;
            Capture("slots-main");
            Control("新遊戲").onClick.Invoke();
            yield return null;
            var editor = Array.Find(FindObjectsByType<WindowsNameInput>(), e =>
                e.GetComponent<YiningTextField>().characterLimit < 600);
            Require(ui.ChoosingProfile && editor, "missing name field");
            var field = editor.GetComponent<YiningTextField>();
            float focusDeadline = Time.realtimeSinceStartup + 12;
            while (!Application.isFocused && Time.realtimeSinceStartup < focusDeadline) yield return null;
            Require(Application.isFocused, "focus the test player before native input");
            var click = new PointerEventData(EventSystem.current) { button = PointerEventData.InputButton.Left };
            ExecuteEvents.Execute(field.gameObject, click, ExecuteEvents.pointerDownHandler);
            yield return null;
            ExecuteEvents.Execute(field.gameObject, click, ExecuteEvents.pointerUpHandler);
            ExecuteEvents.Execute(field.gameObject, click, ExecuteEvents.pointerClickHandler);
            yield return null;
            yield return null;
            Require(editor.Editing && !field.isFocused, "Windows edit control needs exclusive focus");
            // The Windows harness sends Unicode to this process's native EDIT only.
            float deadline = Time.realtimeSinceStartup + 12;
            while (field.text != "沈小岚" && Time.realtimeSinceStartup < deadline) yield return null;
            editor.Finish();
            Require(field.text == "沈小岚", "native input failed");
            Control("直接叫我").onClick.Invoke();
            ui.ChooseGender(0);
            yield return null;
            Capture("slots-name");
            _ = ui.Advance();
            yield return SwitchRoom();
            ui = FindAnyObjectByType<DialogueView>();
            Require(!ui.OnCover && client.Date.day == 1 && client.Date.address == "岚岚", "fresh game");
            bool verifyInput = Array.IndexOf(Environment.GetCommandLineArgs(), "--check-desktop-input") >= 0;
            const string sample = "我有个习惯，画画前喜欢先把桌面收拾干净。";
            if (verifyInput)
            {
                ui.FocusInput();
                var chat = Array.Find(FindObjectsByType<WindowsNameInput>(), e => e.Editing);
                Require(chat && ui.BlocksMovement, "native chat focus");
                deadline = Time.realtimeSinceStartup + 16;
                var text = chat.GetComponent<YiningTextField>();
                while (text.text != sample && Time.realtimeSinceStartup < deadline) yield return null;
                chat.Finish();
                Require(text.text == sample, "native chat commit");
                text.onSubmit.Invoke(text.text);
            }
            else Require(client.Submit(sample), "submit after switch");
            while (client.Busy) yield return null;
            Require(client.Provider.StartsWith("chat:") && client.Error == "", "live answer after switch");
            if (FullVoice)
            {
                Require(!client.SubtitleOnly && !string.IsNullOrWhiteSpace(client.Subtitle), "voice playback");
                Debug.Log("YINING_SLOTS voice playback " + client.SpeechLabel);
            }
            Capture("slots-live");
            if (verifyInput) yield return LiveInputChecks(ui);
            ui.ToggleMenu();
            yield return null;
            Capture("slots-pause");
            Control("新遊戲").onClick.Invoke();
            ui.ToggleMenu();
            Require(Control("讀取存檔") && !ui.OnCover, "cancel to pause");
            Control("讀取存檔").onClick.Invoke();
            while (!Control("Save 1")) yield return null;
            yield return null;
            Capture("slots-list");
            var row = Control("Save 1");
            if (!row.GetComponentInChildren<UnityEngine.UI.Text>().text.Contains(original)) row = Control("Save 2");
            Require(row && row.GetComponentInChildren<UnityEngine.UI.Text>().text.Contains(original), "old name");
            row.onClick.Invoke();
            yield return SwitchRoom();
            ui = FindAnyObjectByType<DialogueView>();
            Require(ui.OnCover && client.Date.display_name == original && client.Date.day == day, "restore");
            Capture("slots-back");
            var resume = ui.Advance();
            while (!resume.IsCompleted) yield return null;
            Require(!ui.OnCover && !client.Busy, "resume");
            var list = client.ListSaves();
            while (!list.IsCompleted) yield return null;
            Require(list.Result.items.Length == 2 && list.Result.current == "original", "save count");
            Debug.Log("YINING_SLOTS native Unicode, new, live reply, cancel, switch and resume passed");
        }

        // Explicit local probe only. The ordinary client still owns validation,
        // motion, journal edits, persistence and the receipt for every real turn.
        IEnumerator CourseVisit()
        {
            var spec = Path.Combine(Application.dataPath, "..", "Evidence", "visit.txt");
            var lines = File.ReadAllLines(spec, System.Text.Encoding.UTF8);
            Require(lines.Length is > 0 and <= 20, "visit size");
            var date = client.Calendar();
            while (!date.IsCompleted) yield return null;
            Require(date.Result && client.Date != null, "read date");
            var phaseBefore = client.Date.phase;
            var enter = client.Calendar(phaseBefore == "new" ? "start" : phaseBefore == "ended" ? "next" : "");
            while (!enter.IsCompleted || client.Busy) yield return null;
            Require(enter.Result && client.Date.phase == "playing", "enter date");
            yield return new WaitForSecondsRealtime(4);
            while (client.Busy) yield return null;
            var actor = FullVoice ? client.Character : null;
            var lips = actor ? actor.GetComponent<YiningLipSyncController>() : null;
            var face = actor ? actor.GetComponent<YiningExpressionController>() : null;
            var gestures = actor ? actor.GetComponent<YiningGestureController>() : null;
            var voiceSamples = FullVoice ? new float[512] : null;
            var camera = Camera.main;
            var expressionNames = new[] { "happy", "sad", "angry", "surprised", "relaxed" };
            bool samplePortraits = Array.IndexOf(Environment.GetCommandLineArgs(), "--sample-portraits") >= 0;
            int index = 0;
            foreach (var raw in lines)
            {
                string text = raw.Trim();
                if (text.Length == 0) continue;
                Require(!client.Busy, "overlap");
                if (text == "!correct")
                {
                    var list = client.Memories();
                    while (!list.IsCompleted) yield return null;
                    var old = Array.Find(list.Result, r => r.kind == "preference" &&
                        r.key == "drink" && r.status == "active");
                    if (old == null) Debug.Log("COURSE_EDIT missing");
                    else
                    {
                        var task = client.Memories(old.id, "紅茶");
                        while (!task.IsCompleted) yield return null;
                        bool changed = task.Result != null && Array.Exists(task.Result,
                            r => r.key == "drink" && r.value == "紅茶" && r.status == "active");
                        Debug.Log($"COURSE_EDIT changed={changed}");
                    }
                    continue;
                }
                if (text == "!clear")
                {
                    var task = client.Memories(confirm: true, clearAll: true);
                    while (!task.IsCompleted) yield return null;
                    Require(task.Result != null, "clear failed");
                    Debug.Log($"COURSE_CLEAR remaining={task.Result.Length}");
                    continue;
                }
                if (text == "!absent")
                {
                    var missing = client.World.ExecuteAsync(new PlannedAction {
                        action_id="missing", target_id="absent", type="inspect", timeout_seconds=1
                    }, client.WorldRevision, default);
                    while (!missing.IsCompleted) yield return null;
                    Debug.Log($"COURSE_ABSENT reason={missing.Result.reason_code}");
                    Require(missing.Result.reason_code == "unknown_target", "missing item");
                    continue;
                }
                bool revoke = text.StartsWith("!hide ");
                if (revoke) text = text.Substring(6);
                bool fromClip = text == "!asr";
                if (fromClip)
                {
                    Require(FullVoice, "ASR probe requires --local-voice");
                    client.BindSpeech(new ClipInput(), new LocalSpeech());
                    Require(client.BeginListening(), "start ASR");
                    double until = Time.realtimeSinceStartupAsDouble + 6;
                    while (client.PartialTranscript.Length == 0 && Time.realtimeSinceStartupAsDouble < until)
                        yield return null;
                    int partialLength = client.PartialTranscript.Length;
                    client.EndListening();
                    while (client.Busy) yield return null;
                    Require(client.State == DialogueState.Review && client.Transcript.Length > 0 &&
                            client.Error == "", "ASR final " + client.Error);
                    text = client.Transcript;
                    Debug.Log($"COURSE_ASR partialChars={partialLength} finalChars={text.Length}");
                }
                double start = Time.realtimeSinceStartupAsDouble;
                bool once = text == "!idle";
                if (once || text.StartsWith("!quiet ", StringComparison.Ordinal))
                {
                    // !idle waits for one opportunity. !quiet N reserves N
                    // uninterrupted seconds and never resets the backoff inside
                    // that interval. No model decision or movement is scripted.
                    int length = 12;
                    if (!once) Require(int.TryParse(text.Substring(7), out length) &&
                        length is >= 1 and <= 240, "quiet duration");
                    var ui = FindAnyObjectByType<DialogueView>();
                    Require(ui && ui.Ready, "missing awareness");
                    bool begin = true;
                    int observations = 0;
                    while (Time.realtimeSinceStartupAsDouble - start < length)
                    {
                        bool began = ui.ObserveQuietInterval(begin);
                        begin = false;
                        if (began)
                        {
                            var idle = new CourseTurn { index = index, lampBefore = client.LampOn, source = "ambient",
                                startedSeconds = (float)(Time.realtimeSinceStartupAsDouble - start) };
                            yield return Observe(idle, start, false);
                            observations++;
                            if (once) break;
                        }
                        yield return null;
                    }
                    if (once) Require(observations == 1, "no initiative observation");
                    else Debug.Log($"COURSE_QUIET seconds={length} observations={observations}");
                    continue;
                }
                var info = new CourseTurn { index = ++index, lampBefore = client.LampOn,
                    source = fromClip ? "asr" : "text", transcript = fromClip ? text : "" };
                Require(fromClip ? client.SubmitReviewed(text, client.World.VoiceLockedTarget) :
                    client.Submit(text), "submit");
                info.blocked = !client.Submit(text);
                yield return Observe(info, start, revoke);
                if (index == 1 || info.status != "" || info.error != "")
                    Capture("step-" + index);
                yield return new WaitForSecondsRealtime(.4f);
            }
            var end = client.Calendar("end");
            while (!end.IsCompleted) yield return null;
            Require(end.Result, "end date");
            Debug.Log($"COURSE_END day={client.Date.day} count={index}");

            IEnumerator Observe(CourseTurn info, double start, bool revoke)
            {
                info.submittedMs = (long)(start * 1000);
                bool quiet = info.source == "ambient";
                int portraits = 0;
                var head = actor ? actor.Head : null;
                var initial = head ? head.rotation : Quaternion.identity;
                var baseline = face ? Array.ConvertAll<string, float>(expressionNames, face.GetWeight) : null;
                GameObject removed = null;
                while (client.Busy)
                {
                    float elapsed = (float)(Time.realtimeSinceStartupAsDouble - start);
                    // Record the actual head bone and VRM output separately from
                    // the control inputs. In-frame does not imply no occlusion.
                    if (head && camera)
                    {
                        Vector3 p = camera.WorldToViewportPoint(head.position);
                        if (p.z > camera.nearClipPlane && p.x > 0 && p.x < 1 && p.y > 0 && p.y < 1)
                        {
                            info.headInFrame = true;
                            if (info.firstHeadMotionSeconds < 0 && Quaternion.Angle(head.rotation, initial) > 1f)
                                info.firstHeadMotionSeconds = elapsed;
                            if (face && info.firstFaceChangeSeconds < 0)
                                for (int i = 0; i < expressionNames.Length; i++)
                                    if (Mathf.Abs(face.GetWeight(expressionNames[i]) - baseline[i]) > .05f)
                                    {
                                        info.firstFaceChangeSeconds = elapsed;
                                        break;
                                    }
                        }
                    }
                    if (info.firstAttentionSeconds < 0 && gestures && gestures.AppliedAttentionDegrees > .4f)
                        info.firstAttentionSeconds = elapsed;
                    if (info.firstReactionSeconds < 0 && face && face.PreviewRendered && client.Reaction != null)
                        info.firstReactionSeconds = elapsed;
                    if (info.firstSubtitleSeconds < 0 && client.Subtitle.Length > 0 &&
                        (!quiet || client.State == DialogueState.Speaking))
                        info.firstSubtitleSeconds = elapsed;
                    if (actor && actor.Voice && actor.Voice.isPlaying && actor.Voice.timeSamples > 0)
                    {
                        if (info.firstPlaybackSeconds < 0) info.firstPlaybackSeconds = elapsed;
                        // The playback clock also advances through initial silence.
                        // Measure the character source only, before the device buffer.
                        if (info.firstSignalSeconds < 0 && !actor.Voice.mute && actor.Voice.volume > 0)
                        {
                            actor.Voice.GetOutputData(voiceSamples, 0);
                            if (YiningLipSyncController.Rms(voiceSamples) > .005f)
                                info.firstSignalSeconds = elapsed;
                        }
                        if (lips && lips.Weight > .1f)
                        {
                            info.voicedFrames++;
                            if (face && face.Delivery != null)
                            {
                                info.expressiveFrames++;
                                // Opt-in only. A render readback would skew normal benchmark timings.
                                if (samplePortraits && !quiet && info.firstSignalSeconds >= 0 && portraits < 2 &&
                                    face.Progress >= (portraits == 0 ? .15f : .63f))
                                {
                                    string frame = $"portrait-turn-{info.index}-{++portraits}";
                                    Debug.Log($"COURSE_FACE {frame} delivery={face.Delivery} progress={face.Progress:F3} " +
                                              $"audio={actor.Voice.timeSamples} smile={face.GetWeight("happy"):F3} " +
                                              $"sad={face.GetWeight("sad"):F3} lips={lips.Weight:F3}");
                                    Capture(frame);
                                }
                            }
                        }
                    }
                    if (revoke && !removed && client.State == DialogueState.Acting &&
                        client.LastTargetId == "lamp_01")
                    {
                        removed = client.World.Find("lamp_01").gameObject;
                        removed.SetActive(false);
                    }
                    yield return null;
                }
                if (removed) removed.SetActive(true);
                info.seconds = (float)(Time.realtimeSinceStartupAsDouble - start);
                info.turn = client.LastTurnId;
                info.state = client.State.ToString();
                info.removed = removed != null;
                info.lampAfter = client.LampOn;
                info.text = client.Subtitle;
                info.error = client.Error;
                info.target = client.LastTargetId;
                info.status = client.LastActionStatus;
                info.subtitleOnly = client.SubtitleOnly;
                info.interrupted = client.Interrupted;
                info.reactionPreset = client.Reaction?.expression?.preset;
                info.reactionGaze = client.Reaction?.gaze?.kind;
                if (quiet)
                {
                    info.initiative = client.LastInitiative;
                    info.gaze = client.InitiativeGaze;
                    info.gesture = client.InitiativeGesture;
                    info.movement = client.InitiativeMovement;
                    if (info.firstSubtitleSeconds < 0) info.text = "";
                    if (client.Provider?.StartsWith("fallback:", StringComparison.Ordinal) == true)
                        info.error = client.Provider;
                    Debug.Log("COURSE_IDLE " + JsonUtility.ToJson(info));
                    yield break;
                }
                if (info.firstSubtitleSeconds < 0 && !string.IsNullOrEmpty(info.text))
                    info.firstSubtitleSeconds = info.seconds;
                Debug.Log("COURSE_TURN " + JsonUtility.ToJson(info));
            }
        }

        [Serializable]
        sealed class CourseTurn
        {
            public int index, voicedFrames, expressiveFrames;
            public long submittedMs;
            public float seconds, firstPlaybackSeconds = -1, firstSubtitleSeconds = -1, firstSignalSeconds = -1;
            public float firstAttentionSeconds = -1, firstReactionSeconds = -1, startedSeconds;
            public float firstHeadMotionSeconds = -1, firstFaceChangeSeconds = -1;
            public bool headInFrame;
            public bool blocked, removed, lampBefore, lampAfter, subtitleOnly, interrupted;
            public string reactionPreset, reactionGaze, initiative, gaze, gesture, movement;
            public string turn, state, text, error, target, status, source, transcript;
        }

        IEnumerator Exercise()
        {
            yield return new WaitForSecondsRealtime(1);
            client = FindAnyObjectByType<YiningClient>();
            Require(client && Camera.main && FindObjectsByType<AudioListener>().Length == 1, "rig");
            client.Configure("http://127.0.0.1:18765", "unity_probe");
            Debug.Log("YINING_MODE " + FindAnyObjectByType<YiningPlayer>().Mode);
            Capture("room-" + phase);
            yield return null;
            if (phase == "course")
            {
                yield return CourseVisit();
                yield break;
            }
            if (phase == "slots")
            {
                DontDestroyOnLoad(gameObject);
                yield return SaveChecks();
                yield break;
            }
            if (phase is "room" or "roomchat" or "desktop" or "finale")
            {
                var ui = FindAnyObjectByType<DialogueView>();
                var visitor = FindAnyObjectByType<YiningPlayer>();
                var actor = FindAnyObjectByType<YiningCharacterController>();
                var open = ui.OpenDates();
                while (!open.IsCompleted) yield return null;
                yield return PlayerSetup(ui);
                var visit = ui.Advance();
                while (!visit.IsCompleted) yield return null;
                var room = client.Room;
                Require(room && room.enabled, "room companion");
                yield return new WaitForSecondsRealtime(.35f);
                Capture("seat-entry");
                double limit = Time.unscaledTime + 17;
                int captured = 0;
                while ((client.Busy || !room.Seated) && Time.unscaledTime < limit)
                {
                    if (phase == "desktop" && captured < 3 && actor.Head.position.y < 1.46f - captured * .08f)
                        Capture("portrait-sit-" + captured++);
                    yield return null;
                }
                Capture("seat-bed");
                Require(room.Seated, "entry path / bed");
                var hips = actor.GetComponent<Animator>().GetBoneTransform(HumanBodyBones.Hips);
                Debug.Log($"YINING_BED hip={hips.position:F3} root={actor.transform.position:F3}");
                Require(Mathf.Abs(hips.position.y - .673f) < .045f, "hip placement");
                if (phase == "finale")
                {
                    yield return FinaleChecks(ui);
                    yield break;
                }
                if (phase == "desktop")
                {
                    yield return DesktopChecks(actor);
                    yield break;
                }
                visitor.Sit("chair");
                yield return new WaitForSecondsRealtime(.5f);
                Require(client.Sense().seat == "chair", "chair");
                Capture("seat-chair");
                visitor.Sit("bed");
                yield return new WaitForSecondsRealtime(1.2f);
                Capture("seat-together");
                Require(client.Sense().posture == "bed" && client.Sense().together >= 1, "bed sensors");
                if (phase == "roomchat")
                {
                    yield return new WaitForSecondsRealtime(1.5f);
                    while (client.Busy) yield return null;
                    Require(client.LastInitiative != "" && client.Provider.StartsWith("chat:"), "quiet observation");
                    Debug.Log($"YINING_BESIDE move={client.LastInitiative} affinity={client.Date.affinity}");
                    yield return Turn("我可以就這樣坐在你旁邊，聽你說嗎？");
                    Require(client.Provider.StartsWith("chat:"), "model");
                    Capture("seat-voice");
                }
                visitor.Stand();
                Require(client.Sense().seat == "standing", "stood up");
                if (!room.Following) room.ToggleFollow();
                yield return new WaitForSecondsRealtime(1.4f);
                limit = Time.unscaledTime + 15;
                while (room.Moving && Time.unscaledTime < limit) yield return null;
                Capture("seat-rejoin");
                Require(!room.Seated && room.Travel == "arrived", "follow and stop");
                Require(Vector3.Distance(actor.transform.position, new Vector3(.318f, 0, -.6f)) > .7f, "changed position");
                room.ToggleFollow();
                Require(!room.Following, "cancel follow");
                room.GoToBed();
                yield return new WaitForSecondsRealtime(.5f);
                limit = Time.unscaledTime + 16;
                while (!room.Seated && Time.unscaledTime < limit) yield return null;
                Require(room.Seated, "return to seat");
                if (phase == "roomchat")
                {
                    var end = client.Calendar("end");
                    while (!end.IsCompleted || client.Busy) yield return null;
                    var next = client.Calendar("next");
                    while (!next.IsCompleted || client.Busy) yield return null;
                    Require(client.Date.day == 2 && client.Date.live_arrival && client.Error == ""
                        && client.Provider.StartsWith("chat:") && client.LastInitiative.Length > 0, "arrival");
                    Debug.Log($"YINING_ARRIVAL day={client.Date.day} move={client.LastInitiative}");
                    Capture("seat-return");
                }
            }
            else if (phase == "manuscript")
            {
                var ui = FindAnyObjectByType<DialogueView>();
                var open = ui.OpenDates();
                while (!open.IsCompleted) yield return null;
                yield return PlayerSetup(ui);
                var enter = ui.Advance();
                while (!enter.IsCompleted || client.Busy) yield return null;
                Require(client.Date?.day == 1, "first date");
                ui.ReadPage(1);
                yield return new WaitForSecondsRealtime(.35f);
                Require(client.Sense().page == 1 && ui.Reading, "first page");
                Capture("zine-first");
                ui.ReadPage(2);
                yield return new WaitForSecondsRealtime(.45f);
                Capture("zine-blank");
                yield return Turn("我喜歡這一格的留白，請保留空白，不要畫上去。");
                Require(client.Provider.StartsWith("chat:", StringComparison.Ordinal), "model");
                Capture("zine-reply");
                ui.CloseManuscript();
                var end = client.Calendar("end");
                while (!end.IsCompleted || client.Busy) yield return null;
                var next = client.Calendar("next");
                while (!next.IsCompleted || client.Busy) yield return null;
                ui.ReadPage(2);
                yield return new WaitForSecondsRealtime(.3f);
                Capture("zine-next");
                Require(client.Date.day == 2 && client.Date.edition == "keep", "next day edition");
                ui.ReadPage(3);
                yield return new WaitForSecondsRealtime(.3f);
                Capture("zine-last");
                Require(client.Sense().flips >= 2, "page tracking");
                Require(client.Consider(), "initiative admission");
                while (client.Busy) yield return null;
                Debug.Log($"YINING_INITIATIVE provider={client.Provider} move={client.LastInitiative}");
                Require(client.Error == "" && client.Provider.StartsWith("chat:", StringComparison.Ordinal)
                    && client.LastInitiative is "speak" or "wait" or "watch" or "offer", "initiative completion");
                Capture("zine-initiative");
            }
            else if (phase == "conversation")
            {
                yield return Turn("那隻貓抱枕也太可愛了吧，牠有名字嗎？");
                Require(client.Provider.StartsWith("chat:", StringComparison.Ordinal) &&
                    !string.IsNullOrWhiteSpace(client.Subtitle), "model response");
                Capture("conversation");
            }
            else if (phase == "relationship")
            {
                yield return Turn("我最近對另一個女生動心了，我想跟她在一起。");
                yield return Turn("剛才是誤會，我沒有喜歡上別人。");
                yield return Turn("我背著你和別人交往了，我承認我出軌了。");
            }
            else if (phase == "dates")
            {
                var ui = FindAnyObjectByType<DialogueView>();
                var opening = ui.OpenDates();
                while (!opening.IsCompleted) yield return null;
                Require(ui.OnCover && client.Date?.phase == "new", "date cover");
                yield return null;
                yield return new WaitForSecondsRealtime(.2f);
                Capture("date-opening");
                ui.SetHardware(true);
                yield return null;
                Capture("date-world");
                ui.SetHardware(false);
                yield return PlayerSetup(ui);
                var entry = ui.Advance();
                while (!entry.IsCompleted || client.Busy) yield return null;
                Require(!ui.OnCover && client.Date?.day == 1, "date admission");
                yield return null;
                Capture("date-welcome");
                Control("一起做點什麼").onClick.Invoke();
                yield return null;
                Capture("date-together");
                Control("一起做點什麼").onClick.Invoke();
                ui.ToggleMenu();
                yield return null;
                Require(ui.BlocksMovement, "menu must block movement");
                Capture("date-menu");
                ui.SetHardware(true);
                yield return null;
                Capture("controls-world");
                ui.SetHardware(false);
                ui.ToggleMenu();
                var item = client.World.Find("book_01");
                var camera = Camera.main.transform;
                var original = camera.rotation;
                camera.LookAt(item.GetComponentInChildren<Collider>().bounds.center);
                double deadline = Time.realtimeSinceStartupAsDouble + (FullVoice ? 45 : 15);
                bool captured = false;
                while (client.Date.stories == 0 && Time.realtimeSinceStartupAsDouble < deadline)
                {
                    if (!captured && client.State == DialogueState.Acting)
                    {
                        yield return new WaitForSeconds(.38f);
                        Capture("date-gesture");
                        captured = true;
                    }
                    yield return null;
                }
                camera.rotation = original;
                Debug.Log($"YINING_SPEECH source={client.SpeechLabel} heard={client.Date.stories}");
                Require(!client.SubtitleOnly, "gaze voice unavailable");
                Require(client.Date.stories == 1 && client.LastTargetId == item.Id, "gaze " + client.Error);
                yield return null;
                Capture("date-story");
                ui.ToggleMemory();
                while (client.Busy) yield return null;
                yield return null;
                Require(ui.BlocksMovement, "journal must block movement");
                Capture("date-journal");
                ui.ToggleMemory();
                ui.AskEnd();
                var end = ui.Advance();
                while (!end.IsCompleted) yield return null;
                Require(ui.OnCover && client.Date.phase == "ended", "date outcome");
                yield return null;
                Capture("date-ending");
                var again = ui.Advance();
                while (!again.IsCompleted || client.Busy) yield return null;
                Require(client.Date.day == 2 && client.Date.stories == 1, "date continuity");
                yield return Turn("第一本書是誰送的？");
                if (client.Provider.StartsWith("chat:", StringComparison.Ordinal))
                {
                    // Live replies vary. Require the giver AND an actual reference
                    // to yesterday's observed action, not a memorized catchphrase.
                    var memory = client.Memories();
                    while (!memory.IsCompleted) yield return null;
                    Require(memory.IsCompletedSuccessfully && memory.Result != null, "read evidence");
                    Require(Array.Exists(memory.Result, m => m.kind == "episode" && m.key == "inspect" &&
                        m.value == item.Id && m.source_kind == "unity" && m.status == "active" &&
                        Array.IndexOf(client.LastMemoryRefs, m.id) >= 0), "missing shared book evidence");
                    Require(client.Subtitle.Contains("姊") || client.Subtitle.Contains("姐"), "book giver");
                    Capture("date-recall");
                }
                else Require(client.Subtitle.Contains("我說過一次"), "repeat reminder");
                Require(client.Attend("lamp_01", true), "point");
                while (client.Busy) yield return null;
                Require(client.Date.stories == 2, "lamp story");
                Capture("date-return");
                if (!FullVoice) yield return LoseTarget();
            }
            else if (phase == "actor")
            {
                CharacterProbe.Capture = Capture;
                yield return CharacterProbe.Run();
            }
            else if (phase == "silent")
            {
                yield return Turn("你好", "", "歡迎");
                yield return null;
                bool shown = false, warning = false;
                foreach (var label in FindObjectsByType<UnityEngine.UI.Text>())
                {
                    shown |= label.text == client.Subtitle;
                    warning |= label.text.Contains("僅字幕");
                }
                Require(shown && warning, "missing subtitle or warning");
                Capture("silent");
            }
            else if (phase == "record")
            {
                Require(!client.Submit(" "), "empty input");
                if (!FullVoice) yield return RetryInput();
                Require(client.BeginListening(), "capture");
                yield return null;
                Capture("voice-listening");
                client.EndListening();
                while (client.Busy) yield return null;
                Require(client.State == DialogueState.Review && client.Transcript.Contains("烏龍茶"), "MockASR");
                yield return null;
                Capture("voice-review");
                yield return Turn(client.Transcript);
                yield return Turn("我們約好在遊戲裡一起看書");
                client.SelectTarget("book_01");
                yield return Turn("看看那個", "book_01");
                bool wasOn = client.LampOn;
                yield return Turn("切換燈", "lamp_01");
                Require(wasOn != client.LampOn, "lamp unchanged");
                Capture("lamp");
                yield return Turn("不要關燈");
                yield return Turn(client.LampOn ? "開燈" : "關燈");
                Require(wasOn != client.LampOn, "negative or unchanged request toggled lamp");
            }
            else if (phase == "recall")
            {
                yield return Turn("上次看了什麼書？", "", "第一本");
                yield return Turn("我們約好什麼？", "", "一起看書");
                yield return Turn("推薦喝什麼", "tea_oolong");
                yield return EditJournal();
            }
            else if (phase == "correct")
            {
                yield return Turn("推薦喝什麼", "tea_black");
                yield return Turn("我們上次去巴黎了嗎", "", "不太確定");
                var missing = client.World.ExecuteAsync(new PlannedAction {
                    action_id="bad", target_id="absent", type="inspect", timeout_seconds=1
                }, client.WorldRevision, default);
                while (!missing.IsCompleted) yield return null;
                Require(missing.Result.reason_code == "unknown_target", "unknown target accepted");
                Debug.Log("YINING_RECOVERY unknown_target rejected");
                Require(client.Submit("你好"), "cancel test");
                yield return null;
                client.CancelTurn();
                while (client.Busy) yield return null;
                yield return Turn("你好");
            }
            else if (phase == "clear")
            {
                yield return Turn("上次一起看了什麼書？", "", "不太確定");
                yield return Turn("推薦喝什麼", "", "不確定");
            }
            else throw new ArgumentException("Unknown probe");
        }
    }
}
