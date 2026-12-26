using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        const float QuiltCentre = 1.35f;

        void Bedding()
        {
            // A slatted oak frame, upholstered headboard and fitted sheet.
            foreach (int side in new[] { -1, 1 })
            {
                float x = QuiltCentre + side * .755f;
                foreach (float z in new[] { -2.406f, -.612f })
                    Taper(new Vector3(x, 0, z), new Vector3(x, .227f, z),
                        .034f, .049f, "975D41", Finish.Wood);
                Box(new Vector3(x, .246f, -1.535f), new Vector3(.104f, .175f, 1.94f),
                    "B37955", .016f, Finish.Wood);
            }
            // Preserve the underside and support the mattress at y=.309.
            Box(new Vector3(QuiltCentre, .2475f, -1.53f), new Vector3(1.51f, .123f, 1.87f),
                "774931", .012f, Finish.Wood);
            Box(new Vector3(QuiltCentre, .245f, -.57f), new Vector3(1.63f, .184f, .088f),
                "BC835F", .016f, Finish.Wood);
            Box(new Vector3(QuiltCentre, .66f, -2.519f), new Vector3(1.656f, 1.018f, .115f),
                "AC7050", .051f, Finish.Wood);
            Box(new Vector3(QuiltCentre, .812f, -2.453f), new Vector3(1.565f, .615f, .097f),
                "D7AC99", .045f, Finish.Cloth);
            Box(new Vector3(QuiltCentre, .465f, -1.512f), new Vector3(1.593f, .312f, 1.902f),
                "F2E3D1", .082f, Finish.Cloth);

            Grid(76, 62, (u, v) => QuiltPoint(2.36f * u - 1.18f, -2.426f + 2.24f * v, 0),
                "F9EBDB", Finish.Cloth, true);
            // Turned-back edge. Its depth varies across the bed so it settles into the duvet.
            Grid(76, 11, (u, v) =>
            {
                float w = 2.32f * u - 1.16f;
                float z = -1.86f + .272f * v + .044f * Mathf.Sin(5.6f * w - .2f);
                float roundness = Mathf.Clamp01(Mathf.Sin(v * Mathf.PI));
                return QuiltPoint(w, z, .004f + .045f * Mathf.Pow(roundness, .55f));
            }, "DCAD9C", Finish.Cloth, true);
            QuiltBlanket();

            QuiltPillow(new Vector3(.961f, .905f, -2.228f), new Vector3(.751f, .458f, .278f),
                new Vector3(-22, 4, 4), "FBEDDA", "E9CDB4");
            QuiltPillow(new Vector3(1.734f, .891f, -2.219f), new Vector3(.743f, .474f, .291f),
                new Vector3(-18, -7, -3), "FFF2DF", "E9CDB4");
            QuiltPillow(new Vector3(1.661f, .869f, -1.951f), new Vector3(.462f, .434f, .241f),
                new Vector3(-20, -14, -11), "CA8277", "EAB2A0");
            QuiltKitten();
        }

        // The pattern coordinates are distances along the fabric, including the parts
        // hanging off the mattress. All layers use the same rounded bend and creases.
        static Vector3 QuiltPoint(float w, float z, float loft)
        {
            const float r = .127f;
            float x = Mathf.Abs(w);
            float a = Mathf.Clamp((x - .733f) / r, 0, Mathf.PI * .5f);
            float b = Mathf.Clamp((z + .645f) / r, 0, Mathf.PI * .5f);
            float downX = r * (1 - Mathf.Cos(a)) + Mathf.Max(0, x - .733f - a * r);
            float downZ = r * (1 - Mathf.Cos(b)) + Mathf.Max(0, z + .645f - b * r);
            float drape = Mathf.Sqrt(downX * downX + downZ * downZ);
            float wave = .015f * Mathf.Sin(10 * w + 2 * z) * Mathf.Sin(7 * z - w)
                       + .009f * Mathf.Sin(17 * w + 6 * z + Mathf.Sin(14 * z))
                       + .004f * Mathf.Sin(36 * w - 9 * z) * Mathf.Cos(11 * z);
            // Localized diagonal wrinkles fan out from the two places the quilt was pulled.
            float ripple = w-.52f*(z+1.64f);
            wave += .032f*Mathf.Sin(17*ripple+.83f*Mathf.Sin(4*z))
                * Mathf.Exp(-4.3f*(z+1.1f)*(z+1.1f)-3*(w-.31f)*(w-.31f));
            wave += .022f*Mathf.Sin(26*(w+.43f*z)) * Mathf.Exp(-4*(w+.55f)*(w+.55f));
            // The entry edge is tucked and flatter around both seat anchors.
            // Apply to every layer so the woven throw never gets a separate offset.
            float edgeWeight = Mathf.SmoothStep(0f,1f,Mathf.InverseLerp(.23f,.66f,-w));
            float seat = edgeWeight * Mathf.SmoothStep(0f,1f,Mathf.InverseLerp(-2.06f,-1.60f,z));
            wave = wave*(1f-.68f*seat) - .012f*seat;
            float side = .012f * Mathf.Sin(23 * z + 4 * w) + .006f * Mathf.Cos(45 * z + w);
            float foot = .013f * Mathf.Cos(20 * w + z) - .007f * Mathf.Sin(38 * w - 2 * z);
            return new Vector3(
                QuiltCentre + Mathf.Sign(w) * (Mathf.Min(x, .733f) + (r + loft + side) * Mathf.Sin(a)),
                .707f + wave - drape + loft * Mathf.Cos(a) * Mathf.Cos(b),
                Mathf.Min(z, -.645f) + (r + loft + foot) * Mathf.Sin(b));
        }

        void QuiltBlanket()
        {
            // The bands share boundary vertices instead of overlaying coplanar strips.
            const string wool = "6887A8", linen = "E5E4D9", pine = "344964", coral = "C78560";
            Vector3 Weave(float u, float z)
            {
                float w = 2.22f * u - 1.11f;
                float slant = .051f * w + .016f * Mathf.Sin(6 * w);
                float roll = Mathf.Clamp01(1 - Mathf.Abs(z + 1.086f) * 21);
                return QuiltPoint(w, z + slant, .027f + roll * roll * .032f);
            }
            float start = -1.148f;
            void Band(float end, int rows, string color)
            {
                float from = start;
                Grid(68, rows, (u, v) => Weave(u, Mathf.Lerp(from, end, v)), color, Finish.Cloth, true);
                start = end;
            }
            Band(-1.098f, 4, wool);
            Band(-1.09f, 1, linen);
            Band(-1.045f, 3, wool);
            Band(-1.035f, 1, pine);
            Band(-1.015f, 1, linen);
            Band(-.997f, 1, coral);
            Band(-.977f, 1, linen);
            Band(-.963f, 1, pine);
            Band(-.725f, 8, wool);
            Band(-.712f, 1, linen);
            Band(-.7f, 1, wool);
            Band(-.687f, 1, linen);
            Band(-.635f, 3, pine);
            Band(-.451f, 11, wool);
            Band(-.373f, 4, pine);
            Band(-.36f, 1, linen);
            Band(-.31f, 2, coral);
            Band(-.289f, 1, linen);
            Band(-.237f, 3, wool);
            for (int i = 0; i < 39; i++)
            {
                Vector3 root = Weave((i + .5f) / 39, start);
                Vector3 tip = root + new Vector3(.008f * Mathf.Sin(i), -.057f - .005f * Mathf.Cos(i),
                    .004f * Mathf.Sin(3 * i));
                Taper(root, tip, .0045f, .008f, linen, Finish.Cloth, 6);
            }
        }

        void QuiltPillow(Vector3 center, Vector3 size, Vector3 tilt, string fabric, string piping)
        {
            var rotation = Quaternion.Euler(tilt);
            Vector3 Puff(float u, float v, int side)
            {
                float x = Mathf.Sin((u - .5f) * Mathf.PI);
                float y = Mathf.Sin((v - .5f) * Mathf.PI);
                float depth = Mathf.Pow(Mathf.Max(0, (1 - x * x) * (1 - y * y)), .47f);
                float pinch = .022f * Mathf.Cos(16 * x + y) * y * y + .017f * Mathf.Sin(14 * y) * x * x;
                var local = new Vector3(x * (.96f + .04f * y * y), y * (.94f + .06f * x * x),
                    side * depth * (1 + pinch) + .056f * Mathf.Sin(3 * x + 2 * y));
                return center + rotation * Vector3.Scale(local, size * .5f);
            }
            Grid(26, 19, (u, v) => Puff(u, v, 1), fabric, Finish.Cloth);
            Grid(26, 19, (u, v) => Puff(u, v, -1), fabric, Finish.Cloth, true);
            for (int i = 0; i < 12; i++)
            {
                float a = i / 12f, b = (i + 1) / 12f;
                for (int edge = 0; edge < 2; edge++)
                {
                    Rod(Puff(a, edge, 0), Puff(b, edge, 0), .004f, piping, Finish.Cloth, 6);
                    Rod(Puff(edge, a, 0), Puff(edge, b, 0), .004f, piping, Finish.Cloth, 6);
                }
            }
        }

        void QuiltKitten()
        {
            const string charcoal = "3B343B", cream = "FFF4DF", ink = "281F29", blush = "EA9489";
            var tilt = new Vector3(-8, -15, -4);
            var rot = Quaternion.Euler(tilt);
            var head = new Vector3(1.107f, .997f, -1.8f);
            Vector3 At(float x, float y, float z) => head + rot * new Vector3(x, y, z);
            void Plush(float x, float y, float z, float width, float height, float depth, string color)
            {
                Ellipsoid(At(x, y, z), new Vector3(width, height, depth), color, Finish.Cloth, tilt);
            }

            Plush(0, -.197f, -.066f, .303f, .299f, .261f, charcoal);
            Plush(0, -.236f, .011f, .211f, .215f, .16f, cream);
            Plush(0, -.151f, -.006f, .29f, .071f, .243f, "B74343");
            Plush(0, -.182f, .117f, .049f, .05f, .045f, "F6B353");
            Plush(0, 0, 0, .434f, .327f, .314f, charcoal);
            Plush(0, -.022f, .042f, .395f, .276f, .262f, cream);
            for (int sign = -1; sign <= 1; sign += 2)
            {
                int s = sign;
                Plush(s * .137f, -.241f, .072f, .107f, .103f, .125f, cream);
                Vector3 Ear(float u, float v, bool inner)
                {
                    float theta = u * 2 * Mathf.PI;
                    float t = inner ? .11f + .67f * v : v;
                    float taper = 1 - .985f * Mathf.Pow(t, 1.5f);
                    return At(s * (.128f + .039f * t) +
                        Mathf.Cos(theta) * taper * (inner ? .047f : .08f),
                        .075f + .136f * t,
                        (inner ? .022f : 0) + Mathf.Sin(theta) * taper * (inner ? .05f : .062f));
                }
                Grid(16, 7, (u, v) => Ear(u, v, false), charcoal, Finish.Cloth, true);
                Grid(14, 5, (u, v) => Ear(u, v, true), blush, Finish.Cloth, true);
                Plush(s * .08f, .001f, .159f, .034f, .043f, .022f, ink);
                Plush(s * .08f + .004f, .009f, .169f, .009f, .009f, .007f, "FFFFFF");
                Plush(s * .119f, -.036f, .143f, .052f, .021f, .018f, blush);
                for (int line = -1; line <= 1; line++)
                    Rod(At(s * .145f, -.032f + .015f * line, .128f),
                        At(s * .219f, -.027f + .032f * line, .078f), .003f, ink, Finish.Cloth, 6);
                Rod(At(0, -.04f, .174f), At(s * .014f, -.05f, .172f), .0026f, ink, Finish.Cloth, 6);
                Rod(At(s * .014f, -.05f, .172f), At(s * .024f, -.044f, .171f), .0026f, ink, Finish.Cloth, 6);
            }
            Plush(0, -.031f, .173f, .028f, .019f, .015f, "B66259");
        }
    }
}
