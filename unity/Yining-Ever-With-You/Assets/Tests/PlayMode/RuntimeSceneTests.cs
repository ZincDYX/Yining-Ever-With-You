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
