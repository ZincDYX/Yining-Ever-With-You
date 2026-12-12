using System;
using System.Collections;
using System.Linq;
using UnityEngine;
using UniVRM10;
using Object = UnityEngine.Object;

namespace Yining
{
    /// <summary>Opt-in integration exercise for an idle Yining scene. Each failed invariant throws.</summary>
    [Unity.Scripting.LifecycleManagement.AutoStaticsCleanup]
    public static partial class CharacterProbe
    {
        public static Action<string> Capture;

        static void Check(bool ok, string failure)
        {
            if (!ok) throw new InvalidOperationException("YINING_PROBE " + failure);
        }

        static double Now => Time.realtimeSinceStartupAsDouble;

        public static IEnumerator Run()
        {
            yield return null;
            yield return null;
            var actor = Object.FindAnyObjectByType<YiningCharacterController>();
            Check(actor && Camera.main, "missing avatar or main camera");
            var animator = actor.GetComponent<Animator>();
            var face = actor.GetComponent<YiningExpressionController>();
            var gestures = actor.GetComponent<YiningGestureController>();
            var blink = actor.GetComponent<YiningBlinkController>();
            var lips = actor.GetComponent<YiningLipSyncController>();
            var vrm = actor.GetComponent<Vrm10Instance>();
            var voice = actor.Voice;
            Check(animator && animator.isHuman && animator.avatar.isValid && !animator.applyRootMotion, "invalid humanoid");
            Check(face && gestures && blink && lips && vrm && voice && !voice.isPlaying &&
                  !actor.IsGesturing && !actor.IsPointing, "requires idle rig and exclusive playback");
            var originalClip = voice.clip;
            var marker = new GameObject("CharacterProbe anchor").transform;
            AudioClip tone = null;
            string outcome = "";
            void Finished(string name, string result) => outcome = name + "/" + result;
            gestures.GestureFinished += Finished;
            try
            {
                var renderers = actor.GetComponentsInChildren<SkinnedMeshRenderer>();
                var planes = GeometryUtility.CalculateFrustumPlanes(Camera.main);
                Check(renderers.Any(r => r.enabled && r.sharedMesh && GeometryUtility.TestPlanesAABB(planes, r.bounds)),
                    "skinned mesh outside camera frustum");
                Check(vrm.SpringBone.Springs.Count > 0 && animator.GetCurrentAnimatorStateInfo(0).IsName("Base Layer.Idle"),
                    "spring or idle missing");
                Vector3 start = actor.transform.position;
                var right = animator.GetBoneTransform(HumanBodyBones.RightUpperArm);
                var head = animator.GetBoneTransform(HumanBodyBones.Head);
                float rest = gestures.RightHand.position.y;
                var hips = animator.GetBoneTransform(HumanBodyBones.Hips);
                Debug.Log($"YINING_HEIGHT root={start} hips={hips.localPosition} head={head.position} shoulder={right.position}");
                Check(right.position.y - start.y > 1.1f && head.position.y - start.y > 1.3f, "body below floor");
                Check(rest < right.position.y - .24f && gestures.LeftHand.position.y < right.position.y - .24f, "T-pose");
                Capture?.Invoke("idle");
                yield return null;
                Debug.Log($"YINING_PROBE idle hand={rest:F3} shoulder={right.position.y:F3} springs={vrm.SpringBone.Springs.Count}");

                Check(!actor.SetExpression("unknown") && !actor.SetExpression("blink") &&
                      !actor.SetExpression("happy", float.NaN), "invalid expression accepted");
                Check(actor.SetExpression("happy", .72f, .12f) && actor.PlayGesture("wave") &&
                      !actor.PlayGesture("nod"), "gesture exclusivity");
                double until = Now + 7;
                float peak = rest;
                bool caught = false;
                while (actor.IsGesturing && Now < until)
                {
                    peak = Mathf.Max(peak, gestures.RightHand.position.y);
                    if (!caught && peak > right.position.y + .045f && face.GetWeight("happy") > .69f)
                    {
                        Capture?.Invoke("happy-wave");
                        caught = true;
                    }
                    yield return null;
                }
                Check(caught && outcome == "Wave/succeeded", $"wave peak={peak:F3}, result={outcome}");
                yield return new WaitForSeconds(.22f);
                Check(animator.GetCurrentAnimatorStateInfo(1).IsName("Upper.Rest") &&
                      Mathf.Abs(gestures.RightHand.position.y - rest) < .05f, "wave did not return to rest");
                Debug.Log($"YINING_PROBE wave peak={peak:F3} rest=true happy={face.GetWeight("happy"):F2}");

                Check(actor.SetExpression("angry", 1.25f, .12f), "angry unavailable");
                yield return new WaitForSeconds(.22f);
                Check(face.GetWeight("angry") > .98f && face.GetWeight("happy") < .01f, "angry crossfade");
                Capture?.Invoke("angry");
                yield return null;
                blink.BlinkNow();
                float blinkPeak = 0;
                until = Now + .38;
                while (Now < until)
                {
                    blinkPeak = Mathf.Max(blinkPeak, face.GetWeight("blink"));
                    yield return null;
                }
                Check(blinkPeak > .1f && face.GetWeight("blink") < .05f, $"blink envelope peak={blinkPeak:F2}");
                Debug.Log($"YINING_PROBE angry={face.GetWeight("angry"):F2} blink={blinkPeak:F2}");

                foreach (string preset in new[] { "sad", "relaxed", "surprised" })
                {
                    Check(actor.SetExpression(preset, .56f, 0), "missing " + preset);
                    yield return null;
                    Check(Mathf.Abs(face.GetWeight(preset) - .56f) < .02f, "weight mismatch " + preset);
                }
                actor.SetExpression("neutral", 1, 0);
                actor.SetWalkSpeed(1);
                Check(actor.PlayGesture("nod"), "nod unavailable");
                var previousHead = head.rotation;
                float headMotion = 0;
                until = Now + 5;
                while (actor.IsGesturing && Now < until)
                {
                    headMotion = Mathf.Max(headMotion, Quaternion.Angle(previousHead, head.rotation));
                    yield return null;
                }
                Check(headMotion > 6 && outcome == "Nod/succeeded" && animator.GetCurrentAnimatorStateInfo(0).IsName("Base Layer.Walk"),
                    $"nod / walk motion={headMotion:F1}, result={outcome}");
                Check(Vector3.Distance(start, actor.transform.position) < .001f, "unexpected root motion");
                actor.SetWalkSpeed(0);
                Check(actor.PlayGesture("head_tilt"), "tilt unavailable");
                yield return new WaitForSeconds(.25f);
                actor.CancelGesture();
                Check(outcome == "HeadTilt/cancelled", "cancelled gesture");
                Debug.Log($"YINING_PROBE nod={headMotion:F2} walk=true cancel=true");

                marker.position = actor.transform.TransformPoint(0, 1f, -1f);
                Check(!actor.PointAt(marker) && !actor.Reach(marker), "behind avatar");
                marker.position = actor.transform.TransformPoint(.38f, 1f, .62f);
                Check(!actor.Reach(marker), "accepted unreachable wrist");
                foreach (float x in new[] { .39f, -.59f })
                {
                    marker.position = actor.transform.TransformPoint(x, .97f, .61f);
                    Check(actor.PointAt(marker) && !actor.PlayGesture("wave"), "point lock");
                    until = Now + 3;
                    while (!(actor.IsLookingAt(marker) && actor.IsPointing) && Now < until) yield return null;
                    var eye = vrm.Runtime.LookAt.LookAtOriginTransform;
                    float angle = Vector3.Angle(eye.forward, marker.position - eye.position);
                    Check(actor.IsPointing && actor.IsLookingAt(marker),
                        $"point x={x} hand={actor.IsPointing} headError={angle:F2} yaw={vrm.Runtime.LookAt.Yaw:F2}");
                    Debug.Log($"YINING_PROBE point x={x} headError={angle:F2} yaw={vrm.Runtime.LookAt.Yaw:F2}");
                    if (x > 0) Capture?.Invoke("point");
                    yield return null;
                    actor.ClearPoint();
                    actor.LookAtPlayer();
                    yield return new WaitForSeconds(.42f);
                }
                marker.position = right.position + actor.transform.TransformDirection(.105f, -.12f, .27f);
                Check(actor.Reach(marker), "rejected reachable wrist");
                until = Now + 2;
                while (!actor.IsReaching && Now < until) yield return null;
                Check(actor.IsReaching, "wrist IK did not converge");
                marker.gameObject.SetActive(false);
                yield return null;
                Check(!actor.IsReaching && !actor.IsLookingAt(marker), "inactive target");
                actor.LookAtPlayer();
                yield return new WaitForSeconds(.4f);

                Check(Mathf.Abs(YiningLipSyncController.Rms(new[] { .5f, -.5f }) - .5f) < .001f, "RMS");
                const int rate = 24000;
                var data = new float[rate * 6];
                for (int i = 0; i < data.Length; i++)
                    data[i] = .085f * Mathf.Sin(2 * Mathf.PI * 260 * i / rate);
                tone = AudioClip.Create("Yining generated mono test", data.Length, 1, rate, false);
                Check(tone.SetData(data, 0), "test audio unavailable");
                voice.clip = tone;
                actor.SetExpression("angry", .47f, .15f);
                actor.PlayGesture("talk");
                double dspStart = AudioSettings.dspTime;
                voice.Play();
                until = Now + 2;
                while (face.GetWeight("aa") < .1f && Now < until) yield return null;
                if (AudioSettings.dspTime <= dspStart)
                    Debug.LogWarning("YINING_PROBE audio blocked: DSP clock did not advance");
                else
                {
                    Check(face.GetWeight("aa") >= .1f, "audio output did not drive aa");
                    yield return new WaitForSeconds(.26f);
                    Check(face.GetWeight("angry") > .4f && face.GetWeight("aa") > .1f, "angry with speech");
                    Debug.Log($"YINING_PROBE RMS aa={face.GetWeight("aa"):F2} angry={face.GetWeight("angry"):F2}");
                    actor.SetExpression("happy", .62f, .1f);
                    yield return new WaitForSeconds(.35f);
                    Check(face.GetWeight("happy") > .55f && face.GetWeight("aa") > .1f, "happy with speech");
                    Capture?.Invoke("talk");
                    yield return null;
                    var vowels = new[] { "aa", "ih", "ou", "ee", "oh" };
                    voice.Stop();
                    voice.Play();
                    Check(!lips.BeginVisemes("bad", new[] { new VisemeCue(-1, "aa") }), "negative cue time");
                    Check(lips.BeginVisemes("fixture", vowels.Select((s, i) => new VisemeCue(.4f * i, s, .55f)).ToArray()),
                        "viseme cue setup");
                    foreach (var vowel in vowels)
                    {
                        until = Now + 1;
                        while (face.GetWeight(vowel) < .25f && Now < until) yield return null;
                        Check(face.GetWeight(vowel) >= .25f, "missing viseme " + vowel);
                    }
                    voice.Pause();
                    yield return null;
                    Check(lips.SpeechId == null && vowels.All(v => face.GetWeight(v) < .001f), "pause failed to clear lips");
                    Debug.Log("YINING_PROBE viseme=aa,ih,ou,ee,oh pause=true synthetic=true");
                }
            }
            finally
            {
                gestures.GestureFinished -= Finished;
                voice.Stop();
                voice.clip = originalClip;
                lips.ClearVisemes();
                actor.SetWalkSpeed(0);
                actor.CancelGesture();
                actor.LookAtPlayer();
                actor.SetExpression("neutral", 0, 0);
                Object.Destroy(marker.gameObject);
                if (tone) Object.Destroy(tone);
            }
            yield return new WaitForSeconds(.45f);
            Check(!actor.IsGesturing && !actor.IsPointing && !voice.isPlaying &&
                  face.GetWeight("happy") < .01f && face.GetWeight("aa") < .01f, "recovery");
            Debug.Log("YINING_PROBE complete");
        }
    }
}
