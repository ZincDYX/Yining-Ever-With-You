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
    }
}
