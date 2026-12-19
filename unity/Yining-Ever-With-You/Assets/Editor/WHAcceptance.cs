#if UNITY_EDITOR
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

namespace Yining
{
    // Play Mode integration checks. Uses the current camera, real RoomItem colliders and
    // a local mock speech adapter. No direct scene actions or synthetic action receipts.
    public static class WHAcceptance
    {
        static YiningClient running;
        static double Now => Time.realtimeSinceStartupAsDouble;
        static void Need(bool ok, string why) { if (!ok) throw new InvalidOperationException(why); }

        [MenuItem("Tools/Yining/WH 10 - Lock and recall")]
        static void Lock() => Launch(10);
        [MenuItem("Tools/Yining/WH 11 - Expired lock")]
        static void Expiry() => Launch(11);
        [MenuItem("Tools/Yining/WH 12 - Interrupt lamp walk")]
        static void StopLamp() => Launch(12);

        [MenuItem("Tools/Yining/WH - Show QA reports")]
        static void Reports()
        {
            string folder = Path.Combine(Application.persistentDataPath, "WH-QA");
            if (Directory.Exists(folder)) EditorUtility.RevealInFinder(folder);
            else Debug.Log("[WH/QA] No reports yet.");
        }

        static void Launch(int number)
        {
            if (!Application.isPlaying || EditorApplication.isPaused || running || Time.timeScale <= 0f)
            { Debug.LogWarning("[WH/QA] Enter Play Mode, unpause and wait for any previous test."); return; }
            var client = UnityEngine.Object.FindFirstObjectByType<YiningClient>();
            var controls = UnityEngine.Object.FindFirstObjectByType<YiningPlayer>();
            var ui = UnityEngine.Object.FindFirstObjectByType<DialogueView>();
            var nav = UnityEngine.Object.FindFirstObjectByType<YiningNavigationController>();
            if (!client || !client.isActiveAndEnabled || !client.World || client.Busy ||
                client.State != DialogueState.Idle || !controls || controls.Hardware ||
                !ui || !ui.Ready || ui.BlocksMovement || !nav || nav.IsMoving || !Camera.main)
            { Debug.LogWarning("[WH/QA] Start YiningDemo in PC mode. Close dialogs and exit the text field."); return; }
            var flags = BindingFlags.Instance | BindingFlags.NonPublic;
            var asr = typeof(YiningClient).GetField("asr", flags)?.GetValue(client);
            var speech = typeof(YiningClient).GetField("speech", flags)?.GetValue(client);
            if (!(asr is MockSpeech) || !(speech is MockSpeech))
            { Debug.LogWarning("[WH/QA] Only the project's MockSpeech test mode is supported."); return; }
            var serialized = new SerializedObject(client);
            string endpoint = serialized.FindProperty("endpoint")?.stringValue;
            string profile = serialized.FindProperty("profile")?.stringValue;
            if (!Uri.TryCreate(endpoint, UriKind.Absolute, out var uri) || !uri.IsLoopback || string.IsNullOrEmpty(profile))
            { Debug.LogWarning("[WH/QA] Cannot identify the loopback Agent or original profile."); return; }
            var field = ui.transform.Find("Dialogue/Conversation/Text entry")?.GetComponent<InputField>();
            var send = ui.transform.Find("Dialogue/Conversation/送出")?.GetComponent<Button>();
            var label = ui.transform.Find("Dialogue/Selection/Text")?.GetComponent<Text>();
            if (!field || !send || !label || !string.IsNullOrEmpty(field.text))
            { Debug.LogWarning("[WH/QA] Use the original chat UI with an empty input field."); return; }
            var test = new Trial { n = number, c = client, player = controls, nav = nav, field = field,
                send = send, label = label, endpoint = endpoint, previous = profile };
            running = client;
            client.StartCoroutine(test.Run());
        }

        sealed class Trial
        {
            public int n;
            public YiningClient c;
            public YiningPlayer player;
            public YiningNavigationController nav;
            public InputField field;
            public Button send;
            public Text label;
            public string previous, endpoint;
            readonly string id = "wh_qa_" + Guid.NewGuid().ToString("N");
            readonly List<string> rows = new List<string>();
            bool switched;
            double begin;
            string report;
            DemoWorld World => c.World;
            void Log(string text)
            {
                string line = $"[WH/QA] WH{n} +{Now-begin:F2}s {text}";
                Debug.Log(line);
                rows.Add(line);
            }

            // Iterate nested checks explicitly so a failed assertion still gets a report and cleanup.
            public IEnumerator Run()
            {
                begin = Now;
                string error = null;
                var stack = new Stack<IEnumerator>();
                stack.Push(Exercise());
                while (stack.Count > 0)
                {
                    object next = null;
                    try
                    {
                        if (!c || Now - begin > 105) throw new TimeoutException("test watchdog");
                        var top = stack.Peek();
                        if (!top.MoveNext()) { stack.Pop(); continue; }
                        next = top.Current;
                        if (next is IEnumerator sub) { stack.Push(sub); continue; }
                    }
                    catch (Exception ex) { error = ex.Message; }
                    if (error != null) break;
                    yield return next;
                }
                if (switched && c)
                {
                    if (c.Busy || c.State == DialogueState.Review) c.CancelTurn();
                    double until = Now + 5;
                    while (c && c.Busy && Now < until) yield return null;
                    try
                    {
                        Need(c && !c.Busy, "Exit Play Mode to restore the original profile.");
                        World.ClearVoiceContext();
                        c.SelectTarget("");
                        c.Configure(endpoint, previous);
                        Log("profile_restored new_session");
                    }
                    catch (Exception ex) { error = (error ?? "") + " restore: " + ex.Message; }
                }
                running = null;
                Log(error == null ? "PASS" : "FAIL " + error);
                try
                {
                    var folder = Path.Combine(Application.persistentDataPath, "WH-QA");
                    Directory.CreateDirectory(folder);
                    report = Path.Combine(folder, $"WH{n}_{DateTime.Now:yyyyMMdd_HHmmss}_{id.Substring(6,6)}.txt");
                    File.WriteAllLines(report, rows);
                    Debug.Log("[WH/QA] report=" + report);
                }
                catch (Exception ex) { Debug.LogWarning("[WH/QA] Report write failed: " + ex.Message); }
            }

            void Pick(string objectId)
            {
                var item = World.Find(objectId);
                Need(item && item.Available, objectId + " missing_or_unavailable");
                var cam = Camera.main;
                var point = cam.WorldToViewportPoint(item.LookPoint.position);
                Need(point.z > 0 && point.x > 0 && point.x < 1 && point.y > 0 && point.y < 1,
                    objectId + " outside view. Press Home with both books in view.");
                var picked = World.Pick(cam.ViewportPointToRay(point));
                Need(picked == item, objectId + " ray hit " + (picked ? picked.Id : "nothing/obstacle"));
                player.SelectTarget(picked.Id);
                Need(World.Selected == objectId, "selection failed: " + objectId);
                Log("simulated_ray=" + objectId);
            }

            IEnumerator WaitIdle()
            {
                double stop = Now + 33;
                while (c.Busy && Now < stop) yield return null;
                Need(!c.Busy && c.State == DialogueState.Idle && string.IsNullOrEmpty(c.Error),
                    "not idle: " + c.State + " " + c.Error);
            }

            IEnumerator CheckEpisodes(int expected)
            {
                var read = c.Memories();
                double stop = Now + 18;
                while (!read.IsCompleted && Now < stop) yield return null;
                Need(read.IsCompleted && !read.IsCanceled && !read.IsFaulted && read.Result != null, "memory read failed");
                int count = 0;
                foreach (var m in read.Result)
                {
                    if (m.kind != "episode") continue;
                    count++;
                    Need(m.value == "book_01" && m.key == "inspect", "unexpected episode: " + m.value);
                }
                Log("episodes=" + count);
                Need(count == expected, "wrong episode count, check visibility and Agent mode");
            }

            IEnumerator Exercise()
            {
                Log("mock_speech desktop_simulation profile=" + id);
                c.Configure(endpoint, id);
                switched = true;
                World.ClearVoiceContext();
                c.SelectTarget("");
                yield return null;
                yield return CheckEpisodes(0);
                if (n == 12) { yield return Interrupt(); yield break; }

                Pick("book_01");
                Need(c.BeginListening(), "BeginListening refused");
                yield return new WaitForSecondsRealtime(.45f);
                c.EndListening();
                double released = Now;
                double stop = Now + 12;
                while ((c.Busy || c.State == DialogueState.Recognizing) && Now < stop) yield return null;
                yield return null;
                Need(c.State == DialogueState.Review && !c.Busy && World.HasPendingVoiceContext &&
                    World.VoiceLockedTarget == "book_01", "review did not lock book_01");
                Pick("book_02");
                Log("review_locked=book_01; waiting");
                yield return new WaitForSecondsRealtime(n == 11 ? 31f : 10.2f);
                Need(c.State == DialogueState.Review && World.HasPendingVoiceContext, "review interrupted");
                // A fresh selection makes the expiry case test accidental fallback, too.
                Pick("book_02");
                yield return null;
                string expected = n == 11 ? "" : "book_01";
                Need(World.VoiceLockedTarget == expected && World.Capture().pointed_object_id == expected,
                    "snapshot used a live selection or an expired lock");
                Need(label.gameObject.activeInHierarchy && label.text.Contains(n == 11 ?
                    "無有效指向" : World.Find("book_01").Label), "review label mismatch");
                Need(World.Selected == "book_02", "live selection lost");
                Log($"confirm_delay={Now-released:F2}s live=book_02 locked=" + (expected == "" ? "none" : expected));
                field.text = "看看那個";
                Need(send.IsInteractable(), "send disabled");
                string prior = c.LastTurnId;
                send.onClick.Invoke();
                Need(!string.IsNullOrEmpty(c.LastTurnId) && prior != c.LastTurnId, "send was rejected");
                yield return WaitIdle();
                Log($"result target={c.LastTargetId} status={c.LastActionStatus} provider={c.Provider}");
                Need(!World.HasPendingVoiceContext, "lock not released");
                Need(!c.Provider.StartsWith("fallback"), "Agent fallback");
                if (n == 11)
                {
                    Need(string.IsNullOrEmpty(c.LastTargetId) && string.IsNullOrEmpty(c.LastActionStatus)
                        && c.Subtitle.Contains("指"), "expired target should trigger clarification");
                    yield return CheckEpisodes(0);
                    yield break;
                }
                Need(c.LastTargetId == "book_01" && c.LastActionStatus == "succeeded", "wrong object or action failed");
                yield return CheckEpisodes(1);
                c.Configure(endpoint, id);
                World.SelectTarget("");
                Need(c.Submit("上次看了什麼書？"), "recall request refused");
                yield return WaitIdle();
                Need(c.Subtitle.Contains("第一本") && !c.Subtitle.Contains("第二本") &&
                    string.IsNullOrEmpty(c.LastTargetId) && !c.Provider.StartsWith("fallback"), "new session recall failed");
                Log("new_session_recall=book_01");
            }

            IEnumerator Interrupt()
            {
                var snapshot = World.CaptureForTurn();
                Need(Array.IndexOf(snapshot.capabilities, "approach_lamp_01") >= 0,
                    "no lamp walk. Restart Play and move player sideways with D before WH12.");
                bool before = c.LampOn;
                Vector3 start = nav.transform.position;
                Need(c.Submit("切換燈"), "toggle refused");
                double stop = Now + 15;
                while (c.Busy && !nav.IsMoving && Now < stop) yield return null;
                Need(nav.IsMoving && c.State == DialogueState.Acting && c.LastTargetId == "lamp_01", "lamp walk not started");
                while (nav.IsMoving && Vector3.Distance(start, nav.transform.position) < .12f && Now < stop)
                    yield return null;
                Need(nav.IsMoving && Vector3.Distance(start, nav.transform.position) >= .12f, "no measurable walk");
                c.CancelTurn();
                yield return WaitIdle();
                yield return new WaitForSecondsRealtime(.6f);
                Need(!nav.IsMoving && c.LampOn == before && c.LastActionStatus != "succeeded",
                    "unexpected lamp effect after interrupt");
                Log("lamp_walk_cancelled unchanged=true");
                yield return CheckEpisodes(0);
                Need(c.Submit("你好"), "post-cancel turn refused");
                yield return WaitIdle();
                Need(!c.Provider.StartsWith("fallback") && !string.IsNullOrWhiteSpace(c.Subtitle), "recovery failed");
                Log("next_turn_ok");
            }
        }
    }
}
#endif
