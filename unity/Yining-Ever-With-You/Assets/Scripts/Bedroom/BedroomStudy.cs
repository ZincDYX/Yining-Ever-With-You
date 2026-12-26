using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        const string StudyOak = "C99160", StudyBirch = "E6BB88", StudyEdge = "945F43";
        const string StudyInk = "383442", StudyEnamel = "F3E6D1", StudyBrass = "C19050";

        void Study()
        {
            StudyShelf();
            StudyBoard();
            StudyDesk();
            StudyChair();
            StudyLaptop();
            StudyTools();
            StudyLamp();
        }

        void StudyDesk()
        {
            Box(new(-1.375f, .746f, -2.18f), new(1.37f, .052f, .76f), StudyBirch, .016f, Finish.Wood);
            Box(new(-1.375f, .706f, -2.18f), new(1.302f, .032f, .714f), StudyEdge, .008f, Finish.Wood);
            Box(new(-1.375f, .618f, -2.483f), new(1.23f, .16f, .032f), StudyOak, 0, Finish.Wood);
            foreach (int s in new[] { -1, 1 })
            {
                Taper(new(-.763f, .013f, -2.18f + .304f * s), new(-.801f, .707f, -2.18f + .267f * s),
                      .026f, .041f, StudyOak, Finish.Wood);
                Rod(new(-.763f, 0, -2.18f + .304f * s), new(-.763f, .028f, -2.18f + .304f * s),
                    .027f, StudyBrass, Finish.Metal);
            }
            Box(new(-1.825f, .052f, -2.2f), new(.305f, .104f, .54f), StudyEdge, 0, Finish.Wood);
            Box(new(-1.825f, .364f, -2.2f), new(.37f, .65f, .605f), StudyOak, .012f, Finish.Wood);
            for (int i = 0; i < 3; i++)
            {
                float y = i == 0 ? .211f : .239f + .176f * i;
                Box(new(-1.825f, y, -1.89f), new(.355f, i == 0 ? .22f : .166f, .04f),
                    "F0D5AB", .008f, Finish.Wood);
                Rod(new(-1.825f, y, -1.875f), new(-1.825f, y, -1.85f), .019f, StudyBrass, Finish.Metal);
            }
        }

        void StudyChair()
        {
            // Pulled out 6 cm to meet the baked chair collider and seated camera.
            const float yaw = -6f;
            var q = Quaternion.Euler(0, yaw, 0);
            Vector3 At(float x, float y, float z) => new Vector3(-1.30f, 0, -1.64f) + q * new Vector3(x, y, z);

            foreach (int s in new[] { -1, 1 })
            {
                foreach (int t in new[] { -1, 1 })
                    Taper(At(s * .199f, 0, t * .199f), At(s * .153f, .43f, t * .157f),
                          .016f, .024f, StudyOak, Finish.Wood);
                Rod(At(s * .16f, .39f, .176f), At(s * .19f, .853f, .222f), .017f, StudyEdge, Finish.Wood);
            }
            Box(At(0, .414f, 0), new(.46f, .057f, .438f), StudyOak, .025f, Finish.Wood, new(0, yaw, 0));
            Box(At(0, .462f, 0), new(.467f, .092f, .432f), "89998C", .044f, Finish.Cloth, new(0, yaw, 0));

            // Bowed upholstered back, with a timber frame and a contrasting welt.
            Vector3 Back(float u, float v, float depth)
            {
                float x = 2 * u - 1;
                float edge = Mathf.Pow(x, 6);
                return At(.246f * x, .624f + v * (.282f - .053f * edge) + .023f * edge,
                          .247f - .082f * x * x + .025f * v + depth);
            }
            Grid(20, 4, (u, v) => Back(u, v, .014f), "98AD9C", Finish.Cloth);
            Grid(20, 4, (u, v) => Back(u, v, -.036f), "879D8F", Finish.Cloth, true);
            foreach (int edge in new[] { 0, 1 })
            {
                Grid(20, 2, (u, v) => Back(u, edge, -.036f + .05f * v), StudyOak, Finish.Wood, edge == 1);
                Grid(2, 4, (u, v) => Back(edge, v, -.036f + .05f * u), StudyOak, Finish.Wood, edge == 1);
                for (int i = 0; i < 16; i++)
                    Rod(Back(i / 16f, edge, .014f), Back((i + 1) / 16f, edge, .014f),
                        .006f, "CFD0B3", Finish.Cloth, 6);
            }

            // A track jacket folded over the chair. The sleeves fall on the outside
            // and the two panels separate on the seat side of the backrest.
            const string navy = "34415E", cuff = "212B44", stripe = "F3DAAF";
            Vector3 Cloth(float u, float t)
            {
                float x = 2*u-1;
                float arch = Mathf.Clamp01((t-.4f)/.2f);
                float fold = Mathf.Sin(Mathf.PI*arch);
                float drop = Mathf.Max(0,Mathf.Abs(t-.5f)-.1f)*2.5f;
                float width = .214f + .009f*Mathf.Sin(u*14+t*3) + drop*.016f;
                float side = x*width - .006f;
                float curve = side/.246f;
                float ripple = .005f*(Mathf.Sin(12*x+drop*3.2f)+.6f*Mathf.Cos(21*x-1.8f*drop));
                // Share the exact backrest curve. Both faces clear the welt,
                // and the front hem stops above the seat cushion (y=.508).
                float z = .248f-.082f*curve*curve+.078f*Mathf.Cos(arch*Mathf.PI)
                          + ripple + (t>.5f ? -.068f : .057f)*drop;
                float y = .934f + .045f*fold - .023f*Mathf.Pow(curve,6)
                          - drop*(t>.5f ? .359f : .493f) + ripple*drop;
                return At(side,y,z);
            }
            Grid(48,40,Cloth,navy,Finish.Cloth);
            Grid(48,40,Cloth,cuff,Finish.Cloth,true);
            foreach (int s in new[]{-1,1})
            {
                Vector3 Sleeve(float u, float t)
                {
                    float a = 2*Mathf.PI*u;
                    float r = (.093f-.041f*t+.006f*Mathf.Sin(t*32+a*1.9f))*(1-.11f*Mathf.Cos(a*5));
                    r *= Mathf.SmoothStep(.03f, 1, t/.075f);
                    // Bend over the end of the chair before hanging down outside it.
                    float shoulder = Mathf.SmoothStep(0, 1, Mathf.Clamp01(t/.18f));
                    float x = s*Mathf.Lerp(.148f, .264f+r+.009f*Mathf.Sin(t*6), shoulder);
                    float y = .963f-.043f*shoulder-.593f*Mathf.Max(0,t-.16f)/.84f;
                    return At(x+r*Mathf.Cos(a),y+.008f*Mathf.Sin(3*a+t*3),
                        .221f-.16f*t*t+.034f*Mathf.Sin(t*6)+.77f*r*Mathf.Sin(a));
                }
                Grid(24,28,(u,v)=>Sleeve(u,.915f*v),navy,Finish.Cloth);
                Grid(24,4,(u,v)=>Sleeve(u,.915f+.085f*v),cuff,Finish.Cloth);
                for(int k=0;k<2;k++)
                {
                    float start = (s>0?.019f:.445f)+k*.034f;
                    Grid(2,32,(u,v)=>Sleeve(start+.018f*u,v)+q*Vector3.right*s*.002f,
                        stripe,Finish.Cloth);
                }
            }
            Grid(48,3,(u,v)=>Cloth(u,v*.053f)+q*Vector3.forward*.002f,cuff,Finish.Cloth);
            for(int i=0;i<38;i++)
                Rod(Cloth(i/38f,.05f),Cloth((i+1)/38f,.05f),.0028f,stripe,Finish.Cloth,5);
        }

        void StudyLamp()
        {
            Vector3 center = new(-.855f, .772f, -2.29f);
            Rod(center, center + .027f * Vector3.up, .102f, "839789", Finish.Metal, 28);
            Rod(center + Vector3.up * .025f, center + Vector3.up * .033f, .083f, "B1B99D", Finish.Metal);
            Vector3 a = center + Vector3.up * .03f, b = new(-.765f, 1.018f, -2.32f);
            Vector3 c = new(-.814f, 1.447f, -2.213f), d = new(-1.088f, 1.303f, -2.238f);
            Vector3 previous = a;
            for (int i = 1; i <= 18; i++)
            {
                float t = i / 18f, s = 1f - t;
                Vector3 next = s * s * s * a + 3f * s * s * t * b + 3f * s * t * t * c + t * t * t * d;
                Rod(previous, next, .010f, StudyBrass, Finish.Metal, 8);
                previous = next;
            }
            Rod(d - Vector3.up * .038f, d + Vector3.up * .015f, .026f, StudyBrass, Finish.Metal);
            Vector3 rim = new(-1.089f, 1.172f, -2.238f);
            Taper(rim, d - .024f * Vector3.up, .127f, .051f, "879F91", Finish.Metal, 32);
            Rod(rim - Vector3.up * .006f, rim, .1275f, "FFDB91", Finish.Glow, 32);
            Ellipsoid(rim, new(.108f, .05f, .108f), "FFEAC3", Finish.Glow);
            Rod(center + new Vector3(.049f, .03f, .041f), center + new Vector3(.049f, .043f, .041f),
                .012f, StudyBrass, Finish.Metal);
        }

        void StudyLaptop()
        {
            Vector3 hinge = new(-1.417f, .795f, -2.38f);
            const float angle = 11;
            var lid = new Vector3(-14f, angle, 0);
            var flat = new Vector3(0, angle, 0);
            Vector3 Screen(float x, float y, float z) => hinge + Quaternion.Euler(lid) * new Vector3(x, y, z);
            Vector3 Base(float x, float y, float z) => hinge + Quaternion.Euler(flat) * new Vector3(x, y, z);

            Box(Base(0, -.013f, .132f), new(.398f, .020f, .265f), "AAA6AD", .009f, Finish.Metal, flat);
            Box(Base(0, -.002f, .10f), new(.354f, .004f, .133f), StudyInk, 0, Finish.Metal, flat);
            for (int row = 0; row < 6; row++)
            for (int k = 0; k < 16; k++)
            {
                if (row == 5 && k > 4 && k < 11) continue;
                bool space = row == 5 && k == 4;
                Box(Base(.0218f * (space ? -.5f : k - 7.5f), .0015f, .047f + row * .021f),
                    new(space ? .15f : .018f, .003f, .018f), "565663");
            }
            Box(Base(0, -.002f, .216f), new(.138f, .002f, .074f), "88868E", 0, Finish.Metal, flat);
            Box(Screen(0, .127f, -.006f), new(.398f, .264f, .013f), StudyInk, .006f, Finish.Metal, lid);
            Box(Screen(0, .129f, .0009f), new(.375f, .233f, .002f), "EB9886", 0, Finish.Glow, lid);
            Ellipsoid(Screen(0, .252f, .001f), new(.004f, .004f, .002f), "717897", Finish.Metal, lid, 8);

            // A tiny sunset illustration assembled in the plane of the display.
            void Layer(float depth, string color, System.Func<float, float> ridge)
            {
                Grid(48, 1, (u, v) => Screen(.374f * (u - .5f), Mathf.Lerp(.013f, ridge(u), v), depth),
                     color, Finish.Glow);
            }
            Layer(.0022f, "F9B396", u => .19f + .009f * Mathf.Sin(7f * u));
            Layer(.0024f, "FFD59C", u => .141f + .007f * Mathf.Cos(9f * u));
            Rod(Screen(.06f, .154f, .0025f), Screen(.06f, .154f, .0029f), .038f, "FFF3C4", Finish.Glow, 32);
            Layer(.0032f, "B788A0", u => .117f + .022f * Mathf.Sin(12f * u) + .004f * Mathf.Sin(95 * u));
            Layer(.0036f, "776993", u => .096f + .015f * Mathf.Cos(16f * u) + .007f * Mathf.Cos(32 * u));
            Layer(.004f, "64A3B4", u => .074f);
            for (int i = 0; i < 8; i++)
                Box(Screen(.06f + .009f * Mathf.Sin(13 * i), .071f - .006f * i, .0046f),
                    new(.042f - .0035f * i, .002f, .0005f), "FFD5AB", 0, Finish.Glow, lid);
            Layer(.005f, "403B65", u => .028f + .05f * Mathf.Pow(2f * u - 1f, 2) + .005f * Mathf.Sin(62 * u));

            // Matte pen display and pressure pen.
            Box(new(-1.38f, .78f, -1.957f), new(.34f, .016f, .213f), StudyInk, .007f, Finish.Plain, new(0, -5, 0));
            Box(new(-1.368f, .788f, -1.957f), new(.28f, .002f, .177f), "575464", 0, Finish.Plain, new(0, -5, 0));
            // A rough thumbnail page, leaving the last panel empty. No story reveal.
            var rot = Quaternion.Euler(0,-5,0);
            Vector3 Tablet(float x, float z, float lift = 0) =>
                V(-1.368f,.789f+lift,-1.957f) + rot*V(x,0,z);
            void Mark(float x, float z, float w, float h, string ink, float y) =>
                Box(Tablet(x,z,y),V(w,.0006f,h),ink,0,Finish.Paper,V(0,-5,0));
            Mark(.016f,0,.174f,.155f,"F4E3C9",.0004f);
            Mark(.016f,-.038f,.16f,.060f,"B5C8CA",.001f);
            Mark(.017f,-.033f,.004f,.05f,"71849B",.0016f);
            Mark(.016f,-.015f,.16f,.007f,"D68A68",.0018f);
            Mark(.058f,.033f,.076f,.066f,"D7AC95",.001f);
            Mark(-.026f,.033f,.073f,.066f,"9F8C7C",.001f);
            Mark(-.026f,.033f,.069f,.062f,"F4E3C9",.0017f);
            // Two small silhouettes under the window.
            foreach (float dx in new[] {-.021f,.048f})
            {
                Rod(Tablet(dx,-.037f,.0015f),Tablet(dx,-.037f,.0026f),.010f,StudyInk,Finish.Paper,10);
                Mark(dx,-.022f,.018f,.017f,StudyInk,.0025f);
            }
            // Leave the stylus in the tablet margin instead of covering the page.
            Vector3 tip = Tablet(-.109f,.067f,.007f), tail = Tablet(-.104f,-.069f,.007f);
            Rod(tip, tail, .007f, StudyEnamel);
            Taper(tip, Vector3.LerpUnclamped(tip, tail, -.067f), .007f, .001f, StudyBrass, Finish.Metal);
        }

        void StudyTools()
        {
            var cup = new Vector3(-1.979f, .772f, -2.432f);
            Taper(cup, cup + .116f * Vector3.up, .047f, .058f, "B67062", Finish.Plain, 24);
            Rod(cup + .114f * Vector3.up, cup + .117f * Vector3.up, .054f, "74453A");
            string[] paints = { "68435B", "679996", "E19B61", "D67468", StudyOak, StudyInk, "8FA5AC" };
            for (int i = 0; i < paints.Length; i++)
            {
                Vector3 delta = Quaternion.Euler(0, 51.43f * i, 0) * Vector3.right;
                Vector3 mid = cup + delta * .022f + Vector3.up * .08f;
                Vector3 top = cup + delta * (.059f + .004f * i) + Vector3.up * (.188f + .014f * (i * 3 % 5));
                Rod(mid, top, .0055f, paints[i], Finish.Wood, 6);
                Vector3 dir = (top - mid).normalized;
                if (i < 4)
                    Taper(top, top + .016f * dir, .0055f, .0006f, StudyBirch, Finish.Wood, 6);
                else
                {
                    Rod(top, top + .021f * dir, .006f, StudyBrass, Finish.Metal, 8);
                    Ellipsoid(top + .032f * dir, new(.016f, .032f, .016f), StudyInk,
                              Finish.Plain, Quaternion.FromToRotation(Vector3.up, dir).eulerAngles, 8);
                }
            }

            // Over-ear headphones on a little brass stand.
            // Clear the novel's footprint and its upward pickup sweep.
            var foot = new Vector3(-1.797f, .772f, -2.266f);
            Rod(foot, foot + .015f * Vector3.up, .092f, "8C7058", Finish.Wood, 20);
            Rod(foot, foot + .28f * Vector3.up, .009f, StudyBrass, Finish.Metal, 10);
            Box(foot + .278f * Vector3.up, new(.069f, .016f, .055f), StudyOak, .007f, Finish.Wood);
            Vector3 Band(float a) => foot + new Vector3(.099f * Mathf.Cos(a), .164f + .127f * Mathf.Sin(a), .008f);
            for (int i = 0; i < 20; i++)
                Rod(Band(i * Mathf.PI / 20), Band((i + 1) * Mathf.PI / 20), .011f,
                    i < 3 || i >= 17 ? StudyBrass : "AA7370", Finish.Plain, 8);
            foreach (int s in new[] { -1, 1 })
            {
                Vector3 ear = foot + new Vector3(.091f * s, .129f, .008f);
                Ellipsoid(ear, new(.062f, .116f, .107f), "C98983", Finish.Plain, new(0, 0, -9 * s), 12);
                Ellipsoid(ear - s * .022f * Vector3.right, new(.055f, .108f, .098f),
                          "F0D2BD", Finish.Cloth, new(0, 0, -9 * s), 12);
                Rod(ear, ear + s * .032f * Vector3.right, .027f, StudyBrass, Finish.Metal, 14);
            }
        }

        void StudyShelf()
        {
            const float x = -.142f;
            Box(new(x, 1.104f, -2.561f), new(.712f, 2.055f, .028f), "A87351", 0, Finish.Wood);
            Box(new(x, .05f, -2.39f), new(.659f, .1f, .315f), StudyEdge, 0, Finish.Wood);
            foreach (int side in new[] { -1, 1 })
                Box(new(x + side * .344f, 1.095f, -2.39f), new(.033f, 2.11f, .378f), StudyOak, .006f, Finish.Wood);

            for (int row = 0; row <= 6; row++)
            {
                float y = .092f + .337f * row;
                Box(new(x, y, -2.383f), new(.66f, .03f, .374f), StudyBirch, 0, Finish.Wood);
            }
            Box(new(x, 2.146f, -2.385f), new(.751f, .036f, .406f), StudyBirch, .007f, Finish.Wood);

            // Archive bins hold loose prints. Albums and numbered series occupy separate cubbies.
            foreach (int side in new[] { -1, 1 })
            {
                var center = new Vector3(x + side * .161f, .248f, -2.381f);
                Box(center, new(.305f, .278f, .317f), side > 0 ? "AAB299" : "D7BE9A", .009f, Finish.Cloth);
                Box(center + .122f * Vector3.up, new(.313f, .045f, .324f), "E9D4B2", .005f, Finish.Cloth);
                Box(center + new Vector3(0, .04f, .16f), new(.089f, .043f, .006f), StudyBrass, 0, Finish.Metal);
                Box(center + new Vector3(0, .04f, .164f), new(.078f, .031f, .004f), StudyEnamel, 0, Finish.Paper);
            }

            StudyBooks(x - 0.309f, .444f, 10, .041f, .269f, 0);
            StudyBooks(x + 0.131f, .444f, 5, .034f, .25f, 1);
            StudyBooks(x - 0.299f, .781f, 6, .033f, .238f, 2);
            StudyPile(x + 0.125f, .781f, 5);
            StudyBooks(x - 0.299f, 1.118f, 8, .035f, .25f, 3);
            StudyCat(x + 0.156f, 1.118f);
            StudyBooks(x - 0.313f, 1.455f, 9, .032f, .252f, 4);
            StudyBooks(x + .021f, 1.455f, 7, .038f, .217f, 0);
            StudyPile(x - 0.129f, 1.792f, 4);
            StudyBooks(x + 0.071f, 1.792f, 6, .036f, .263f, 1);
            StudyVine(new(x - 0.139f, 2.164f, -2.34f));
        }

        void StudyBooks(float x, float floor, int count, float w, float h, int series)
        {
            string[] covers = { "E8DFC8", "3E4C5A", "AD675E", "DDD3B7", "647B73" };
            string[] labels = { "B2504E", "E3B054", "F6CE9F", "467879", "EBDCB8" };
            string cover = covers[series], label = labels[series];
            for (int i = 0; i < count; i++)
            {
                float height = h + .005f * Mathf.Sin(i * 1.5f) - (i%5==3 ? .014f : 0f);
                string spine = (i+series)%7==4 ? "7D839B" : (i+series)%6==1 ? "C38A5C" : cover;
                float front = -2.243f + .012f * Mathf.Cos(i * 2.9f);
                float mid = x + (i + .5f) * w;
                Box(new(mid, floor + height * .5f, front - .089f),
                    new(w - .0015f, height, .178f), spine, 0, Finish.Paper);
                Box(new(mid, floor + height - .0003f, front - .087f),
                    new(w - .006f, .001f, .158f), "F6E7C9", 0, Finish.Paper);
                Box(new(mid, floor + .029f, front), new(w - .002f, .029f, .003f), label, 0, Finish.Paper);
                Box(new(mid, floor + height - .024f, front), new(.014f, .015f, .003f), label);
                Box(new(mid, floor + height * .59f, front), new(.007f, .064f + .003f * (i % 3), .002f),
                    series == 0 ? "655265" : label);
                Box(new(mid, floor + .029f, front + .002f), new(.006f, .011f, .0015f), cover);
            }
        }

        void StudyPile(float x, float floor, int count)
        {
            string[] bindings = { "BF7057", "5D796E", "E2AE64", "5D6C7E", "BD7D85" };
            for (int i = 0; i < count; i++)
            {
                var turn = new Vector3(0, i % 2 == 0 ? -4 : 6, 0);
                var pos = new Vector3(x + .009f * Mathf.Cos(i), floor + .017f + i * .034f, -2.359f);
                Box(pos, new(.28f, .033f, .185f), bindings[i], 0, Finish.Paper, turn);
                Box(pos + Quaternion.Euler(turn) * new Vector3(.005f, 0, .0925f),
                    new(.251f, .024f, .002f), "FDE8BE", 0, Finish.Paper, turn);
            }
        }

        void StudyCat(float x, float floor)
        {
            var foot = new Vector3(x, floor, -2.311f);
            Vector3 At(float u, float v, float d) => foot + new Vector3(u, v, d);
            Ellipsoid(At(0, .084f, 0), new(.16f, .168f, .148f), "393443");
            Ellipsoid(At(0, .082f, .032f), new(.118f, .144f, .106f), StudyEnamel);
            Ellipsoid(At(0, .174f, 0), new(.209f, .159f, .151f), "423B49");
            Rod(At(0, .101f, 0), At(0, .125f, 0), .077f, "C35343", Finish.Cloth);
            Ellipsoid(At(0, .108f, .081f), .032f * Vector3.one, StudyBrass, Finish.Metal, default, 10);
            foreach (int s in new[] { -1, 1 })
            {
                Taper(At(.056f * s, .205f, 0), At(.087f * s, .283f, -.014f), .044f, .003f, "423B49");
                Ellipsoid(At(.041f * s, .179f, .069f), new(.024f, .024f, .009f), "FCCD6B", Finish.Plain, default, 10);
                Ellipsoid(At(.041f * s, .179f, .073f), new(.009f, .018f, .006f), StudyInk, Finish.Plain, default, 8);
                Ellipsoid(At(.052f * s, .022f, .051f), new(.049f, .044f, .056f), StudyEnamel, Finish.Plain, default, 10);
            }
            // The visible repair is also described in the room catalogue.
            for (int i = 0; i < 2; i++)
                Rod(At(-.083f, .228f + i*.012f, .023f-i*.005f),
                    At(-.058f, .235f + i*.012f, .025f-i*.005f), .0027f, "FFCF4F", Finish.Cloth, 6);
            Ellipsoid(At(0, .159f, .076f), new(.013f, .008f, .007f), "DF9980", Finish.Plain, default, 8);
        }

        void StudyVine(Vector3 basePoint)
        {
            Taper(basePoint, basePoint + .142f * Vector3.up, .082f, .111f, "CF805A", Finish.Plain, 20);
            Rod(basePoint + .113f * Vector3.up, basePoint + .152f * Vector3.up, .122f, "DD9068");
            Rod(basePoint + .151f * Vector3.up, basePoint + .154f * Vector3.up, .105f, "5F4334");
            for (int i = 0; i < 13; i++)
            {
                float turn = 137.5f * i;
                Vector3 axis = Quaternion.Euler(0, turn, 0) * Vector3.forward;
                var start = basePoint + .151f * Vector3.up;
                var leaf = start + (.06f + .027f * (i % 4)) * axis + (.073f + .045f * (i % 3)) * Vector3.up;
                Rod(start, leaf, .004f, "688358", Finish.Plain, 6);
                Ellipsoid(leaf, new(.092f, .014f, .159f), i % 2 == 0 ? "86A45F" : "527654",
                          Finish.Plain, new(-29f, turn, 13), 10);
            }
            for (int vine = 0; vine < 2; vine++)
            {
                Vector3 node = basePoint + new Vector3(vine * .06f, .154f, .08f);
                for (int j = 0; j < 10 - vine * 4; j++)
                {
                    var next = basePoint + new Vector3(vine * .101f + .019f * Mathf.Sin(j), .138f - .051f * j, .196f);
                    Rod(node, next, .0027f, "546843", Finish.Plain, 6);
                    Ellipsoid(next, new(.054f, .086f, .02f), j % 2 == 0 ? "94B471" : "648854",
                              Finish.Plain, new(-22f, 0, j % 2 == 0 ? 32f : -36f), 8);
                    node = next;
                }
            }
        }

        void StudyBoard()
        {
            Box(new(-1.39f, 1.673f, -2.582f), new(1.196f, .756f, .04f), StudyOak, .009f, Finish.Wood);
            Box(new(-1.39f, 1.673f, -2.561f), new(1.151f, .711f, .012f), "B78058", 0, Finish.Cloth);
            StudyPhoto(-1.835f, 1.841f, 7, "9297AE", "4B6782", true);
            StudyPhoto(-1.61f, 1.81f, -6, "F1AE8B", "896585", false);
            StudyPhoto(-1.308f, 1.50f, 8, "A2CACC", "5C897D", false);

            // In-progress anniversary comic, beside her color tests.
            Vector3 page = new(-1.362f,1.842f,-2.539f);
            var rotation = Quaternion.Euler(0,0,-4);
            Box(page, new(.219f,.273f,.003f),"E2D3BC",0,Finish.Paper,rotation.eulerAngles);
            Print(Page.Comic,page+Vector3.forward*.002f,rotation*Vector3.left*.215f,
                  rotation*Vector3.up*.27f);
            Rod(page+new Vector3(-.006f,.12f,.003f),page+new Vector3(-.006f,.12f,.016f),
                .009f,"AD4439",Finish.Metal);

            // A pencilled postcard of a cat, held by two strips of washi tape.
            var turn = new Vector3(0, 0, 4);
            var paper = new Vector3(-1.002f, 1.747f, -2.544f);
            Vector3 Point(float u, float v, float w = .004f) =>
                paper + Quaternion.Euler(turn) * new Vector3(u, v, w);
            Box(paper, new(.283f, .377f, .003f), "FFF1D4", 0, Finish.Paper, turn);
            foreach (int s in new[] { -1, 1 })
            {
                Box(Point(.097f * s, .166f, .002f), new(.115f, .03f, .001f), "B5B998",
                    0, Finish.Paper, new(0, 0, -38 * s + 4));
                Vector3[] outline = {
                    Point(0, .073f), Point(.05f * s, .065f), Point(.098f * s, .112f),
                    Point(.09f * s, .024f), Point(.102f * s, -.017f),
                    Point(.08f * s, -.052f), Point(.043f * s, -.068f), Point(0, -.074f)
                };
                for (int i = 1; i < outline.Length; i++)
                    Rod(outline[i-1], outline[i], .0017f, "70564B", Finish.Paper, 6);
                Ellipsoid(Point(.046f * s, .009f), new(.015f, .026f, .002f), "664946", Finish.Paper, turn, 10);
                Ellipsoid(Point(.059f * s, -.022f), new(.036f, .015f, .002f), "F4B49F", Finish.Paper, turn, 10);
                for (int i = -1; i <= 1; i++)
                    Rod(Point(.067f * s, -.026f + .008f * i), Point(.117f * s, -.026f + .017f * i),
                        .0012f, "745249", Finish.Paper, 6);
                Rod(Point(0, -.018f), Point(.014f * s, -.033f), .0015f, "754D44", Finish.Paper, 6);
                Rod(Point(.014f * s, -.033f), Point(.024f * s, -.025f), .0015f, "754D44", Finish.Paper, 6);
            }
            Ellipsoid(Point(0, -.014f), new(.021f, .012f, .003f), "CA756E", Finish.Paper, turn, 10);
            for (int i = 0; i < 5; i++)
                Ellipsoid(Point((i - 2) * .039f, -.121f), new(.029f, .028f, .001f),
                    new[] { "D99377", "7F9D91", "D5A652", "776169", "BD6B56" }[i], Finish.Paper, turn, 9);

            StudyNote(-1.844f, 1.551f, -7, "F1B8A8");
            StudyNote(-1.619f, 1.507f, 4, "F5DA8F");
            StudyNote(-1.351f, 1.862f, -3, "B4CAB1");
            StudyNote(-.973f, 1.431f, 6, "F0D59C");
        }

        void StudyNote(float x, float y, float angle, string color)
        {
            var paper = new Vector3(x, y, -2.547f);
            var tilt = new Vector3(0, 0, angle);
            Box(paper, new(.16f, .151f, .002f), color, 0, Finish.Paper, tilt);
            for (int i = 0; i < 4; i++)
            {
                float width = i == 3 ? .066f : .1f + .009f * (i % 2);
                var line = new Vector3(.054f - width * .5f, .03f - .021f * i, .0016f);
                Box(paper + Quaternion.Euler(tilt) * line, new(width, .003f, .0008f),
                    "987568", 0, Finish.Paper, tilt);
            }
            Ellipsoid(paper + new Vector3(0, .058f, .006f), Vector3.one * .018f,
                      "AC584B", Finish.Plain, default, 8);
        }

        void StudyPhoto(float x, float y, float angle, string sky, string hill, bool night)
        {
            var paper = new Vector3(x, y, -2.545f);
            var tilt = new Vector3(0, 0, angle);
            var q = Quaternion.Euler(tilt);
            Vector3 Point(float u, float v, float d) => paper + q * new Vector3(u, v, d);
            Box(paper, new(.182f, .225f, .002f), "FFF7E0", 0, Finish.Paper, tilt);
            Box(Point(0, .013f, .002f), new(.159f, .157f, .001f), sky, 0, Finish.Paper, tilt);
            Rod(Point(.035f, .044f, .003f), Point(.035f, .044f, .004f), .022f,
                night ? "F9EAAC" : "FFE9AF", Finish.Paper, 20);
            Grid(15, 1, (u, v) => Point((u - .5f) * .158f,
                Mathf.Lerp(-.065f, .004f + .023f * Mathf.Sin(9 * u + angle), v), .005f), hill, Finish.Paper);
            Grid(12, 1, (u, v) => Point((u - .5f) * .158f,
                Mathf.Lerp(-.065f, -.026f + .016f * Mathf.Cos(6 * u), v), .006f), "394456", Finish.Paper);
            Box(Point(0, .107f, .002f), new(.073f, .021f, .001f), "EFCA88", 0,
                Finish.Paper, new(0, 0, angle + 11));
        }
    }
}
