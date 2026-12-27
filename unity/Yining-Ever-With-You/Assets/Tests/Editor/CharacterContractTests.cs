using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using NUnit.Framework;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Yining.Tests
{
    public sealed class CharacterContractTests
    {
        const BindingFlags Hidden = BindingFlags.Instance | BindingFlags.NonPublic;
        static Type RuntimeType(string name) => Type.GetType("Yining." + name + ", Assembly-CSharp", true);

        [Test]
        public void HeldPoseDoesNotInvalidateUnrelatedPlansButCustodyAndAvailabilityDo()
        {
            var state = RuntimeType("DemoWorld").GetMethod("ItemState", BindingFlags.NonPublic | BindingFlags.Static);
            var owner = RuntimeType("WHRoomInteraction+Holder");
            object At(string who, float offset, bool available = true, bool active = false) =>
                state.Invoke(null, new object[] { available, active, Enum.Parse(owner, who),
                    new Vector3(offset, 1, 0), Quaternion.Euler(0, offset, 0) });
            Assert.AreEqual(At("Player", 0), At("Player", .2f));
            Assert.AreEqual(At("Yining", 0), At("Yining", .2f));
            Assert.AreNotEqual(At("Player", 0), At("Yining", 0));
            Assert.AreNotEqual(At("Yining", 0), At("None", 0));
            Assert.AreNotEqual(At("Player", 0), At("Player", 0, false));
            Assert.AreNotEqual(At("Player", 0), At("Player", 0, true, true));
            Assert.AreNotEqual(At("None", 0), At("None", .2f));
        }

        [TestCase(0, 0, 16000)]
        [TestCase(8000, 48000, 16000)]
        [TestCase(44100, 48000, 44100)]
        [TestCase(48000, 48000, 48000)]
        [TestCase(8000, 8000, 8000)]
        public void CaptureRateIsSupportedByBothDriverAndDecoder(int min, int max, int expected)
        {
            var rate = RuntimeType("LocalRecognition").GetMethod("CaptureRate", BindingFlags.Static | BindingFlags.NonPublic);
            Assert.AreEqual(expected, rate.Invoke(null, new object[] { min, max }));
        }

        [Test]
        public void UnsupportedCaptureRateDoesNotStartAnUndecodableRecording()
        {
            var rate = RuntimeType("LocalRecognition").GetMethod("CaptureRate", BindingFlags.Static | BindingFlags.NonPublic);
            var error = Assert.Throws<TargetInvocationException>(() => rate.Invoke(null, new object[] { 96000, 96000 }));
            Assert.AreEqual("AgentException", error.InnerException.GetType().Name);
        }

        [UnityEngine.TestTools.UnityTest]
        public System.Collections.IEnumerator TransportRecoveryDoesNotRepeatAnOpeningOrCancelledTurn()
        {
            var method = RuntimeType("AgentBridge").GetMethod("RecoverTransport",
                BindingFlags.Static | BindingFlags.NonPublic).MakeGenericMethod(typeof(int));
            int original = 0, recovery = 0;
            Func<CancellationToken, Task<int>> send = _ =>
            {
                original++;
                return Task.FromException<int>(new IOException("lost response"));
            };
            Func<CancellationToken, Task<int>> replay = _ => Task.FromResult(++recovery);
            Task<int> Request(bool spoken, CancellationToken token) => (Task<int>)method.Invoke(null,
                new object[] { send, token, (Func<bool>)(() => spoken), replay });
            var first = Request(false, CancellationToken.None);
            while (!first.IsCompleted) yield return null;
            Assert.AreEqual(1, first.Result);
            var spoken = Request(true, CancellationToken.None);
            while (!spoken.IsCompleted) yield return null;
            Assert.IsInstanceOf<IOException>(spoken.Exception?.InnerException);
            using var cancel = new CancellationTokenSource();
            var interrupted = Request(false, cancel.Token);
            cancel.Cancel();
            while (!interrupted.IsCompleted) yield return null;
            Assert.IsTrue(interrupted.IsCanceled);
            Assert.AreEqual(3, original);
            Assert.AreEqual(1, recovery);
        }

        [Test]
        public void ReplayIsBoundToTheVisibleTurnAndCannotRestoreAnOlderActionLine()
        {
            var host = new GameObject("Voice recovery test");
            host.SetActive(false);
            try
            {
                var type = RuntimeType("YiningClient");
                var client = host.AddComponent(type);
                var failed = type.GetField("failedVoice", Hidden);
                failed.SetValue(client, Activator.CreateInstance(failed.FieldType, "t1", "你好", null, null, null));
                type.GetProperty("SubtitleOnly").SetValue(client, true);
                type.GetProperty("Subtitle").SetValue(client, "你好");
                type.GetProperty("LastTurnId").SetValue(client, "t1");
                bool CanPlay() => (bool)type.GetProperty("CanReplayVoice", Hidden).GetValue(client);
                Assert.IsTrue(CanPlay());
                type.GetProperty("Subtitle").SetValue(client, "操作失敗");
                Assert.IsFalse(CanPlay());
                type.GetProperty("Subtitle").SetValue(client, "你好");
                type.GetProperty("LastTurnId").SetValue(client, "t2");
                Assert.IsFalse(CanPlay());
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        [TestCase("failed", "unavailable", "沒能完成")]
        [TestCase("failed", "unknown_target", "找不到")]
        [TestCase("timed_out", "timeout", "沒趕上")]
        [TestCase("succeeded", "", "燈亮了。")]
        public void ActionVoiceMatchesOutcomeAndSuppressesLateReceipts(string status, string reason, string expected)
        {
            var method = RuntimeType("YiningClient").GetMethod("ActionDelivery", BindingFlags.Static | BindingFlags.NonPublic);
            var result = Activator.CreateInstance(RuntimeType("ActionResult"));
            var receipt = Activator.CreateInstance(RuntimeType("ActionReceipt"));
            result.GetType().GetField("status").SetValue(result, status);
            result.GetType().GetField("reason_code").SetValue(result, reason);
            receipt.GetType().GetField("status").SetValue(receipt, status);
            receipt.GetType().GetField("speech_after").SetValue(receipt, "燈亮了。");
            string Line() => (string)method.Invoke(null, new[] { result, receipt });
            StringAssert.Contains(expected, Line());
            if (status != "succeeded") StringAssert.DoesNotContain("燈亮了", Line());
            receipt.GetType().GetField("reconciled").SetValue(receipt, true);
            Assert.AreEqual("", Line());
            receipt.GetType().GetField("status").SetValue(receipt, "running");
            Assert.Throws<TargetInvocationException>(() => Line());
        }

        [Test]
        public void LiveTurnAndReceiptsHaveShorterBudgetsThanClassicInference()
        {
            var budget = RuntimeType("AgentBridge").GetMethod("RequestBudgetSeconds",
                BindingFlags.Static | BindingFlags.NonPublic);
            int Seconds(object body, float seconds = 0) => (int)budget.Invoke(null, new object[] { body, seconds });
            var request = Activator.CreateInstance(RuntimeType("TurnRequest"));
            Assert.AreEqual(150, Seconds(request));
            Assert.AreEqual(24, Seconds(request, 18));
            Assert.AreEqual(48, Seconds(request, 42));
            Assert.AreEqual(141, Seconds(request, 135));
            foreach (string name in new[] { "ActionResult", "Heard", "Presentation" })
                Assert.That(Seconds(Activator.CreateInstance(RuntimeType(name))), Is.InRange(1, 5));
        }

        [TestCase(true)]
        [TestCase(false)]
        public void RejectedSpeechDoesNotInviteReplayingCommittedInput(bool committed)
        {
            var host = new GameObject("Rejected dialogue test");
            host.SetActive(false);
            try
            {
                var type = RuntimeType("YiningClient");
                var client = host.AddComponent(type);
                var request = JsonUtility.FromJson("{\"turn_id\":\"t\",\"world\":{\"revision\":1}}",
                    RuntimeType("TurnRequest"));
                var plan = JsonUtility.FromJson("{\"protocol_version\":\"1.0\",\"turn_id\":\"t\",\"world_revision\":1," +
                    "\"plan_id\":\"p\",\"provider\":\"fallback:review_unsupported\",\"actions\":[]}", RuntimeType("TurnPlan"));
                plan.GetType().GetField("confirmed_input").SetValue(plan, committed);
                var validate = type.GetMethod("ValidateReply", Hidden);
                var args = new object[] { request, plan, CancellationToken.None };
                if (committed)
                {
                    Assert.AreEqual(false, validate.Invoke(client, args));
                    StringAssert.Contains("繼續聊", (string)type.GetProperty("Error").GetValue(client));
                }
                else
                {
                    var error = Assert.Throws<TargetInvocationException>(() => validate.Invoke(client, args));
                    Assert.AreEqual("AgentException", error.InnerException.GetType().Name);
                }
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        [Test]
        public void FailedFinalRecognitionPreservesPreviewForReviewOnly()
        {
            var host = new GameObject("Preview recovery test");
            host.SetActive(false);
            using var lifetime = new CancellationTokenSource();
            try
            {
                var type = RuntimeType("YiningClient");
                var client = host.AddComponent(type);
                type.GetField("lifetime", Hidden).SetValue(client, lifetime);
                type.GetField("world", Hidden).SetValue(client, host.AddComponent(RuntimeType("DemoWorld")));
                var mic = Activator.CreateInstance(RuntimeType("LocalRecognition"));
                // Simulate a lost final recording after a partial result. No hardware or server access.
                mic.GetType().GetProperty("Interim").SetValue(mic, "  半句話  ");
                type.GetField("asr", Hidden).SetValue(client, mic);
                var state = type.GetProperty("State");
                state.SetValue(client, Enum.Parse(state.PropertyType, "Listening"));
                type.GetMethod("EndListening").Invoke(client, null);
                Assert.AreEqual("Review", state.GetValue(client).ToString());
                Assert.AreEqual("半句話", type.GetProperty("Transcript").GetValue(client));
                Assert.AreEqual("", type.GetProperty("LastTurnId").GetValue(client));
                Assert.AreEqual(false, type.GetProperty("Busy").GetValue(client));
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        [UnityEngine.TestTools.UnityTest]
        public System.Collections.IEnumerator InterruptStartsCaptureBeforePriorReceiptAndKeepsReview()
        {
            var host = new GameObject("Interrupt test");
            host.SetActive(false);
            using var lifetime = new CancellationTokenSource();
            var release = new TaskCompletionSource<bool>();
            try
            {
                var type = RuntimeType("YiningClient");
                var client = host.AddComponent(type);
                type.GetField("lifetime", Hidden).SetValue(client, lifetime);
                type.GetField("world", Hidden).SetValue(client, host.AddComponent(RuntimeType("DemoWorld")));
                var mic = Activator.CreateInstance(RuntimeType("MockSpeech"));
                type.GetMethod("BindSpeech").Invoke(client, new[] { mic, mic });
                var state = type.GetProperty("State");
                state.SetValue(client, Enum.Parse(state.PropertyType, "Speaking"));
                Func<CancellationToken, Task> pending = _ => release.Task;
                var previous = (Task)type.GetMethod("Run", Hidden).Invoke(client, new object[] { pending });
                Assert.AreEqual(true, type.GetMethod("BeginListening").Invoke(client, null));
                Assert.AreEqual("Listening", state.GetValue(client).ToString());
                Assert.AreEqual("", type.GetProperty("Subtitle").GetValue(client));
                type.GetMethod("EndListening").Invoke(client, null);
                release.SetResult(true);
                double deadline = EditorApplication.timeSinceStartup + 3;
                while ((!previous.IsCompleted || (bool)type.GetProperty("Busy").GetValue(client)) &&
                       EditorApplication.timeSinceStartup < deadline) yield return null;
                Assert.IsTrue(previous.IsCompleted);
                Assert.AreEqual("Review", state.GetValue(client).ToString());
                Assert.AreEqual(mic.GetType().GetProperty("Fixture").GetValue(mic),
                    type.GetProperty("Transcript").GetValue(client));
                Assert.AreEqual("", type.GetProperty("LastTurnId").GetValue(client));
            }
            finally
            {
                lifetime.Cancel();
                release.TrySetResult(true);
                UnityEngine.Object.DestroyImmediate(host);
            }
        }

        [Test]
        public void FaceAcceptsTheSpokenTonesAndClearsUnknownDelivery()
        {
            var host = new GameObject("Delivery contract");
            host.SetActive(false);
            try
            {
                var type = Type.GetType("Yining.YiningExpressionController, Assembly-CSharp", true);
                var face = host.AddComponent(type);
                var begin = type.GetMethod("BeginDelivery");
                var current = type.GetProperty("Delivery");
                foreach (var tone in new[] { "fond", "clinging", "still", "relieved", "gentle",
                             "bright", "curious", "questioning", "reserved", "soft", "serious", "unknown" })
                {
                    begin.Invoke(face, new object[] { tone, null, 8 });
                    Assert.AreEqual(tone == "unknown" ? null : tone, current.GetValue(face), tone);
                }
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(host);
            }
        }

        [TestCase("你好。", "a", 1, true)]
        [TestCase("你好。過來坐。", "a", 1, true)]
        [TestCase("別過來。", "a", 1, false)]
        [TestCase("你好。再見。", "b", 1, false)]
        [TestCase("你好。再見。", "a", 2, false)]
        public void ContinuationIsAppendOnly(string text, string id, int revision, bool valid)
        {
            var plan = Type.GetType("Yining.TurnPlan, Assembly-CSharp", true);
            var bridge = Type.GetType("Yining.AgentBridge, Assembly-CSharp", true);
            var check = bridge.GetMethod("ValidateExtension",
                System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic);
            object Make(string line, string key, int world)
            {
                object value = Activator.CreateInstance(plan);
                plan.GetField("speech_before").SetValue(value, line);
                plan.GetField("plan_id").SetValue(value, key);
                plan.GetField("world_revision").SetValue(value, world);
                return value;
            }
            object second = Make(text, id, revision);
            var args = new[] { Make("你好。", "a", 1), second };
            if (valid)
            {
                check.Invoke(null, args);
                Assert.AreEqual(text, plan.GetField("speech_before").GetValue(second));
            }
            else
            {
                var error = Assert.Throws<System.Reflection.TargetInvocationException>(() => check.Invoke(null, args));
                Assert.AreEqual("AgentException", error.InnerException.GetType().Name);
            }
        }

        const string Prefab = "Assets/Prefabs/Character/YiningCharacter.prefab";
        const string Controller = "Assets/Animations/Controllers/Yining.controller";
        static string Fixture => File.ReadAllText(Path.Combine(Application.dataPath, "../../../protocols/turn.json"));

        //测试程序集不能直接依赖预定义 Assembly-CSharp。固定生产 DTO 类型，禁止从输入选择任意类型
        static T RoundTrip<T>(string json, string productionName)
        {
            Type type = Type.GetType(productionName + ", Assembly-CSharp", true);
            var message = JsonUtility.FromJson(json, type);
            return JsonUtility.FromJson<T>(JsonUtility.ToJson(message));
        }

        //仅审计关心的字段。生产 DTO 漏掉字段时二次反序列化将暴露默认值
#pragma warning disable CS0649
        [Serializable] sealed class Input { public string text, source; }
        [Serializable] sealed class Item { public string id; public string[] actions; public float[] position; }
        [Serializable] sealed class World { public Item[] objects; public string[] capabilities; public int revision; }
        [Serializable] sealed class Request
        {
            public string protocol_version, profile_id, session_id, turn_id, request_id;
            public Input input;
            public World world;
        }
        [Serializable] sealed class Face { public string preset; public float weight, transition_seconds; }
        [Serializable] sealed class Step { public string target_id, type, action_id; public float timeout_seconds; }
        [Serializable] sealed class Plan { public Face expression; public Step[] actions; public string[] memory_refs; }
        [Serializable] sealed class Event { public string event_id, target_id, actor; public string[] participants; }
        [Serializable] sealed class Result { public string action_id, status; public Event[] observed_events; public int world_revision; }
#pragma warning restore CS0649

        [Test]
        public void OriginalVrmRemainsSourceOfSelfContainedVariant()
        {
            var root = AssetDatabase.LoadAssetAtPath<GameObject>(Prefab);
            Assert.That(root, Is.Not.Null, "Run Setup Character Test");
            Assert.That(PrefabUtility.GetPrefabAssetType(root), Is.EqualTo(PrefabAssetType.Variant));
            Assert.That(AssetDatabase.GetDependencies(Prefab), Does.Contain("Assets/Models/Characters/ShenYining/ShenYining.vrm"));
            Assert.That(root.GetComponentsInChildren<Camera>(true), Is.Empty);
            Assert.That(root.GetComponentsInChildren<AudioListener>(true), Is.Empty);
            Assert.That(root.GetComponentsInChildren<AudioSource>(true), Has.Length.EqualTo(1));
            Assert.That(root.GetComponent<AudioSource>().playOnAwake, Is.False);
            var animator = root.GetComponent<Animator>();
            Assert.That(animator.avatar.isHuman && animator.avatar.isValid, Is.True);
            Assert.That(animator.applyRootMotion, Is.False);
            Assert.That(AssetDatabase.GetAssetPath(animator.runtimeAnimatorController), Is.EqualTo(Controller));
            var scripts = root.GetComponents<MonoBehaviour>().Select(s => s.GetType().Name).ToArray();
            foreach (string name in new[] { "Vrm10Instance", "YiningCharacterController", "YiningGestureController",
                         "YiningLookAtController", "YiningExpressionController", "YiningBlinkController", "YiningLipSyncController" })
                Assert.That(scripts.Count(s => s == name), Is.EqualTo(1), name);
        }

        [TestCase("Idle", 0, "breath", true)]
        [TestCase("Walk", 0, "stride", true)]
        [TestCase("Rest", 1, "tilt", true)]
        [TestCase("Wave", 1, "raiseArm", false)]
        [TestCase("Nod", 1, "nod", false)]
        [TestCase("HeadTilt", 1, "tilt", false)]
        [TestCase("Talk", 1, "present", false)]
        public void ClipDrivesAuthoredChannel(string stateName, int layer, string channel, bool loop)
        {
            var controller = AssetDatabase.LoadAssetAtPath<AnimatorController>(Controller);
            Assert.That(controller.layers, Has.Length.EqualTo(2));
            Assert.That(controller.layers[1].avatarMask, Is.Not.Null);
            Assert.That(controller.layers[1].defaultWeight, Is.EqualTo(1f));
            var machine = controller.layers[layer].stateMachine;
            Assert.That(machine.defaultState.name, Is.EqualTo(layer == 0 ? "Idle" : "Rest"));
            var state = machine.states.Single(s => s.state.name == stateName).state;
            var clip = state.motion as AnimationClip;
            Assert.That(clip, Is.Not.Null);
            Assert.That(clip.length, Is.GreaterThan(.3f));
            Assert.That(AnimationUtility.GetAnimationClipSettings(clip).loopTime, Is.EqualTo(loop));
            var binding = AnimationUtility.GetCurveBindings(clip).Single(b => b.propertyName == channel);
            Assert.That(binding.type.FullName, Is.EqualTo("Yining.YiningGestureController"));
            Assert.That(binding.path, Is.Empty);
            var keys = AnimationUtility.GetEditorCurve(clip, binding).keys;
            Assert.That(keys.Length, Is.GreaterThanOrEqualTo(3));
            Assert.That(keys.Max(k => k.value) - keys.Min(k => k.value), Is.GreaterThan(.1f));
            Assert.That(keys.Last().value, Is.EqualTo(keys.First().value).Within(.001f));
        }

        [Test]
        public void PythonFixtureSurvivesRealTurnRequestSerialization()
        {
            var copy = RoundTrip<Request>(Fixture, "Yining.TurnRequest");
            var expected = JsonUtility.FromJson<Request>(Fixture);
            Assert.That(copy.protocol_version, Is.EqualTo("1.0"));
            Assert.That(copy.input.text, Is.Not.Empty);
            Assert.That(copy.world.revision, Is.GreaterThan(0));
            Assert.That(copy.world.objects.Select(x => x.id), Is.Unique);
            Assert.That(JsonUtility.ToJson(copy), Is.EqualTo(JsonUtility.ToJson(expected)));
        }

        [Test]
        public void PlanPreservesFractionalTimingAndMemoryReferences()
        {
            const string fixture = @"{""expression"":{""preset"":""angry"",""weight"":0.62,""transition_seconds"":0.25},
                ""memory_refs"":[""mem_a""],""actions"":[{""type"":""point_at"",""target_id"":""book_01"",
                ""action_id"":""act_a"",""timeout_seconds"":3.5}]}";
            var copy = RoundTrip<Plan>(fixture, "Yining.TurnPlan");
            Assert.That(copy.expression.preset, Is.EqualTo("angry"));
            Assert.That(copy.actions.Single().timeout_seconds, Is.EqualTo(3.5f));
            Assert.That(JsonUtility.ToJson(copy), Is.EqualTo(JsonUtility.ToJson(JsonUtility.FromJson<Plan>(fixture))));
        }

        [Test]
        public void ResultPreservesParticipantAndWorldEvidence()
        {
            const string fixture = @"{""action_id"":""act_a"",""status"":""succeeded"",""world_revision"":3,
                ""observed_events"":[{""event_id"":""event_a"",""actor"":""yining"",""target_id"":""book_01"",
                ""participants"":[""player"",""yining""]}]}";
            var copy = RoundTrip<Result>(fixture, "Yining.ActionResult");
            Assert.That(copy.observed_events.Single().participants, Has.Length.EqualTo(2));
            Assert.That(JsonUtility.ToJson(copy), Is.EqualTo(JsonUtility.ToJson(JsonUtility.FromJson<Result>(fixture))));
        }

        [Test]
        public void BedroomHasVisibleGeometryAndBlockingFurniture()
        {
            var scene = EditorSceneManager.OpenPreviewScene("Assets/Scenes/YiningDemo.unity");
            try
            {
                var room = scene.GetRootGameObjects().Single(o => o.name == "Room").transform;
                var bedroom = room.Find("Bedroom");
                Assert.That(bedroom, Is.Not.Null, "The legacy demo generator replaces the bedroom");
                foreach (string name in new[] { "Shell", "Window", "Bedding", "Study", "Wardrobe", "Keepsakes" })
                {
                    var part = bedroom.Find(name);
                    Assert.That(part, Is.Not.Null, name);
                    var mesh = part.GetComponent<MeshFilter>().sharedMesh;
                    Assert.That(mesh && mesh.vertexCount > 0, Is.True, name);
                    var renderer = part.GetComponent<MeshRenderer>();
                    Assert.That(renderer.enabled && renderer.sharedMaterial, Is.True, name);
                    Assert.That(renderer.sharedMaterial.shader.name, Is.EqualTo("Yining/Bedroom"), name);
                }
                foreach (string path in new[] { "Bedding/Frame", "Study/Desk", "Study/Chair", "Study/Bookcase",
                             "Wardrobe/Closet", "Keepsakes/Console", "Keepsakes/Plant" })
                    Assert.That(bedroom.Find(path).GetComponent<BoxCollider>().enabled, Is.True, path);
            }
            finally { EditorSceneManager.ClosePreviewScene(scene); }
        }

        [TestCase("CharacterTest")]
        [TestCase("YiningDemo")]
        public void ScenesHaveOneCharacterCameraAndListener(string name)
        {
            var scene = EditorSceneManager.OpenPreviewScene($"Assets/Scenes/{name}.unity");
            try
            {
                var roots = scene.GetRootGameObjects();
                var components = roots.SelectMany(root => root.GetComponentsInChildren<Component>(true)).ToArray();
                Assert.That(components.Any(c => !c), Is.False, "missing component");
                var cameras = components.OfType<Camera>().Where(c => c.enabled && c.gameObject.activeSelf).ToArray();
                Assert.That(cameras, Has.Length.EqualTo(1));
                Assert.That(cameras[0].CompareTag("MainCamera"), Is.True);
                Assert.That(components.OfType<AudioListener>().Count(l => l.enabled && l.gameObject.activeSelf), Is.EqualTo(1));
                var actor = components.Single(c => c.GetType().Name == "YiningCharacterController");
                Assert.That(actor.transform.lossyScale, Is.EqualTo(Vector3.one));
                var actorToView = cameras[0].transform.position - actor.transform.position;
                Assert.That(Vector3.Dot(actor.transform.forward, actorToView), Is.GreaterThan(.3f));
                if (name == "CharacterTest")
                {
                    Assert.That(components.Count(c => c.GetType().Name == "YiningCharacterPreview"), Is.EqualTo(1));
                    return;
                }

                Assert.That(PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(actor), Is.EqualTo(Prefab));
                Assert.That(components.Count(c => c.GetType().Name == "YiningClient"), Is.EqualTo(1));
                var world = components.Single(c => c.GetType().Name == "DemoWorld");
                var expected = JsonUtility.FromJson<Request>(Fixture).world.objects;
                var items = components.Where(c => c.GetType().Name == "RoomItem").ToArray();
                var registry = new SerializedObject(world).FindProperty("items");
                Assert.That(registry.arraySize, Is.EqualTo(expected.Length));
                Assert.That(items.Length, Is.EqualTo(expected.Length));
                foreach (var item in items)
                {
                    var data = new SerializedObject(item);
                    string id = data.FindProperty("objectId").stringValue;
                    Item record = expected.Single(o => o.id == id);
                    Assert.That(Enumerable.Range(0, registry.arraySize).Count(i =>
                        registry.GetArrayElementAtIndex(i).objectReferenceValue == item), Is.EqualTo(1), id);
                    var anchor = (Transform)data.FindProperty("lookPoint").objectReferenceValue;
                    Assert.That(anchor && anchor.IsChildOf(item.transform), Is.True, id);
                    Assert.That(item.GetComponent<Collider>().enabled, Is.True, id);
                    var actions = data.FindProperty("actions");
                    CollectionAssert.AreEquivalent(record.actions, Enumerable.Range(0, actions.arraySize)
                        .Select(i => actions.GetArrayElementAtIndex(i).stringValue).ToArray(), id);
                    if (record.actions.Contains("toggle")) Assert.That(data.FindProperty("lamp").objectReferenceValue, Is.Not.Null);
                }
            }
            finally { EditorSceneManager.ClosePreviewScene(scene); }
        }
    }
}
