using System;
using UnityEngine;

namespace Yining
{
    /// <summary>Generates a single eyelid envelope. The expression mixer owns both eyelids.</summary>
    [DisallowMultipleComponent]
    public sealed class YiningBlinkController : MonoBehaviour
    {
        [SerializeField, Min(0.3f)] float minInterval = 2f;
        [SerializeField, Min(0.3f)] float maxInterval = 6f;
        [SerializeField, Range(0.08f, .45f)] float duration = .18f;
        System.Random random;
        float elapsed;
        float wait;

        public float Weight { get; private set; }

        void OnEnable() => SetSeed(Environment.TickCount);

        public void SetSeed(int seed)
        {
            random = new System.Random(seed);
            Schedule();
        }

        public void BlinkNow()
        {
            elapsed = 0;
            wait = 0;
        }

        void Schedule()
        {
            elapsed = Weight = 0;
            wait = Mathf.Lerp(minInterval, Mathf.Max(minInterval, maxInterval), (float)random.NextDouble());
        }

        void Update()
        {
            elapsed += Time.deltaTime;
            float t = (elapsed - wait) / Mathf.Max(duration, .08f);
            if (t < 0) return;
            if (t >= 1) Schedule();
            else Weight = Mathf.SmoothStep(0, 1, t < .4f ? t / .4f : (1 - t) / .6f);
        }

        void OnDisable() => Weight = 0;
    }
}
