using System.Collections;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.TestTools;

namespace Yining.Tests
{
    public class RuntimeSceneTests
    {
        [UnityTest]
        public IEnumerator DesktopBackOffBedSettlesOnFloorWithoutInput()
        {
            yield return SceneManager.LoadSceneAsync("YiningDemo");
            yield return null;
            var player = ComponentNamed("YiningPlayer");
            var body = player.GetComponent<CharacterController>();
            var bed = GameObject.Find("Room/Bedroom/Bedding/Frame").GetComponent<BoxCollider>().bounds;
            var floor = GameObject.Find("Room/Floor").GetComponent<BoxCollider>().bounds;
            var move = player.GetType().GetMethod("MoveDesktop",
                System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
            Assert.That(move, Is.Not.Null);
            Vector3 original = player.transform.position;
            bool enabledBefore = body.enabled;
            const float dt = 1f / 60f;
            void Step(Vector3 delta) => move.Invoke(player, new object[] { delta, dt });
            void Place(Vector3 p)
            {
                body.enabled = false;
                player.transform.position = p;
                body.enabled = true;
                Physics.SyncTransforms();
            }
            try
            {
                // Stand on the actual mattress. Back out along world +Z, then release S.
                Place(new Vector3(bed.center.x, bed.max.y + .06f, bed.max.z - .32f));
                for (int i = 0; i < 30; ++i) Step(Vector3.zero);
                Assert.That(body.bounds.min.y, Is.EqualTo(bed.max.y).Within(.05f), "bed contact");
                for (int i = 0; i < 31; ++i) Step(Vector3.forward * (1.2f * dt));
                Assert.That(body.bounds.min.z, Is.GreaterThan(bed.max.z), "clear the edge");
                for (int i = 0; i < 60; ++i) Step(Vector3.zero);
                Assert.That(body.bounds.min.y, Is.EqualTo(floor.max.y).Within(.05f), "floor after release");
                float height = player.transform.position.y;
                for (int i = 0; i < 60; ++i) Step(Vector3.zero);
                Assert.That(player.transform.position.y, Is.EqualTo(height).Within(.005f), "no drift");
            }
            finally
            {
                Place(original);
                body.enabled = enabledBefore;
            }
        }

        [UnityTest]
        public IEnumerator DesktopHasOneListenerAndGroundedHumanoid()
        {
            yield return SceneManager.LoadSceneAsync("YiningDemo");
            yield return null;
            yield return null;
            var actors = Object.FindObjectsByType<Animator>();
            Assert.That(Camera.main, Is.Not.Null);
            Assert.That(Object.FindObjectsByType<AudioListener>(), Has.Length.EqualTo(1));
            Animator person = System.Array.Find(actors, a => a.isHuman);
            Assert.That(person, Is.Not.Null);
            Assert.That(person.GetCurrentAnimatorStateInfo(0).IsName("Base Layer.Idle"));
            float root = person.transform.position.y;
            float shoulder = person.GetBoneTransform(HumanBodyBones.RightUpperArm).position.y;
            Assert.That(shoulder - root, Is.InRange(1.1f, 1.5f));
            Assert.That(person.GetBoneTransform(HumanBodyBones.RightHand).position.y, Is.LessThan(shoulder - .24f));
            Assert.That(person.GetBoneTransform(HumanBodyBones.LeftFoot).position.y - root, Is.InRange(-.05f, .24f));
            Assert.That(Camera.main.WorldToViewportPoint(person.GetBoneTransform(HumanBodyBones.Head).position).y, Is.InRange(.1f,.98f));
        }

        static MonoBehaviour ComponentNamed(string name)
        {
            var script = System.Array.Find(Object.FindObjectsByType<MonoBehaviour>(),
                item => item && item.GetType().Name == name);
            Assert.That(script, Is.Not.Null, name);
            return script;
        }

        [UnityTest]
        public IEnumerator VoicePickSurvivesLongUtteranceButCannotRebindDuringReview()
        {
            yield return SceneManager.LoadSceneAsync("YiningDemo");
            yield return null;
            var world = ComponentNamed("DemoWorld");
            var type = world.GetType();
            var flags = System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance;
            void Pick(string id) => type.GetMethod("SelectTarget").Invoke(world, new object[] {id});
            void Call(string method) => type.GetMethod(method).Invoke(world, null);
            void Expire(string field) => type.GetField(field, flags).SetValue(world, System.DateTime.UtcNow.AddMinutes(-1));
            string Target()
            {
                var snapshot = type.GetMethod("Capture").Invoke(world, null);
                return (string)snapshot.GetType().GetField("pointed_object_id").GetValue(snapshot);
            }
            Pick("book_01");
            Call("BeginVoiceSelection");
            Expire("timestamp");
            Call("LockSelectedTargetForVoice");
            Pick("book_02");
            Assert.That(Target(), Is.EqualTo("book_01"));
            Expire("voiceLockExpiresAt");
            Assert.That(Target(), Is.Empty, "a new live pick cannot replace an expired review target");
            Assert.That(type.GetProperty("VoiceTargetLost").GetValue(world), Is.True);
            Call("ClearVoiceContext");
            Assert.That(Target(), Is.EqualTo("book_02"));
            Expire("timestamp");
            Call("BeginVoiceSelection");
            Call("LockSelectedTargetForVoice");
            Assert.That(Target(), Is.Empty, "starting the mic cannot revive stale picks");
            Call("BeginVoiceSelection");
            Pick("book_02");
            Pick("book_01");
            Call("LockSelectedTargetForVoice");
            Assert.That(Target(), Is.EqualTo("book_01"));
        }

        [UnityTest]
        public IEnumerator LostHeadTrackingSuspendsPointAndVoice()
        {
            yield return SceneManager.LoadSceneAsync("YiningDemo");
            yield return null;
            var player = ComponentNamed("YiningPlayer");
            var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
            var type = player.GetType();
            type.GetField("hardware", flags).SetValue(player, true);
            type.GetField("grip", flags).SetValue(player, true);
            try
            {
                type.GetMethod("SuspendPointer", flags).Invoke(player, null);
                Assert.That(type.GetField("grip", flags).GetValue(player), Is.False);
                Assert.That(type.GetField("awaitRelease", flags).GetValue(player), Is.True);
                Assert.That(type.GetProperty("PoseReady").GetValue(player), Is.False);
            }
            finally { type.GetField("hardware", flags).SetValue(player, false); }
        }

        [UnityTest]
        public IEnumerator StickTravelFollowsHeadYawWithoutMovingVertically()
        {
            yield return SceneManager.LoadSceneAsync("YiningDemo");
            yield return null;
            var travel = ComponentNamed("WHPlayerTravel");
            var method = travel.GetType().GetMethod("TravelVector");
            Vector3 Step(Vector2 stick, Vector3 forward) =>
                (Vector3)method.Invoke(null, new object[] { stick, forward, Vector3.forward });
            Assert.That(Step(new Vector2(.13f, .12f), Vector3.forward), Is.EqualTo(Vector3.zero));
            Assert.That(Step(Vector2.right, Vector3.right), Is.EqualTo(Vector3.back));
            Assert.That(Step(Vector2.up, Vector3.down), Is.EqualTo(Vector3.forward));
            var diagonal = Step(Vector2.one, new Vector3(1,-1,0));
            Assert.That(diagonal.magnitude, Is.EqualTo(1).Within(.001f));
            Assert.That(diagonal.y, Is.Zero);
        }

        [UnityTest]
        public IEnumerator ColdLookDoesNotSmileAndClearsOnInterruption()
        {
            yield return SceneManager.LoadSceneAsync("YiningDemo");
            yield return null;
            var actor = System.Array.Find(Object.FindObjectsByType<Animator>(), a => a.isHuman);
            var face = actor.GetComponent("YiningExpressionController");
            var skin = System.Array.Find(actor.GetComponentsInChildren<SkinnedMeshRenderer>(),
                r => r.sharedMesh && r.sharedMesh.GetBlendShapeIndex("Fcl_EYE_Highlight_Hide") >= 0);
            Assert.That(face, Is.Not.Null);
            Assert.That(skin, Is.Not.Null);
            int index = skin.sharedMesh.GetBlendShapeIndex("Fcl_EYE_Highlight_Hide");
            var type = face.GetType();
            var begin = type.GetMethod("BeginDelivery");
            var weight = type.GetMethod("GetWeight");
            begin.Invoke(face, new object[] { "relieved", null, 20 });
            yield return new WaitForSecondsRealtime(.72f);
            Assert.That((float)weight.Invoke(face, new object[] { "happy" }), Is.GreaterThan(.15f));
            type.GetMethod("PrepareStill").Invoke(face, null);
            yield return new WaitForSecondsRealtime(.22f);
            Assert.That(skin.GetBlendShapeWeight(index), Is.GreaterThan(90));
            begin.Invoke(face, new object[] { "still", null, 12 });
            yield return null;
            Assert.That((float)weight.Invoke(face, new object[] { "happy" }), Is.LessThan(.05f));
            type.GetMethod("ReleaseDelivery").Invoke(face, new object[] { false });
            yield return new WaitForSecondsRealtime(.36f);
            Assert.That(skin.GetBlendShapeWeight(index), Is.Zero.Within(.01f));
            Assert.That(type.GetProperty("Delivery").GetValue(face), Is.Null);
        }
    }
}
