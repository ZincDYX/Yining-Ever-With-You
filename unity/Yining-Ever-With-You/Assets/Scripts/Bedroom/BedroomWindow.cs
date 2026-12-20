using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        void Window()
        {
            // 2.25 × 1.39 m opening, with a stepped reveal and two sliding lights.
            const string trim = "F7E9D1";
            const string oak = "C78957";
            for (int side = -1; side <= 1; side += 2)
            {
                Box(new Vector3(1.485f + side * 1.112f, 1.915f, -2.643f),
                    new Vector3(.098f, 1.445f, .19f), trim, .008f, Finish.Wood);
                Box(new Vector3(1.485f, 1.915f + side * .676f, -2.653f),
                    new Vector3(2.17f, .07f, .165f), trim, .006f, Finish.Wood);
                Box(new Vector3(1.485f, 1.915f + side * .626f, -2.686f),
                    new Vector3(2.16f, .032f, .065f), "C69773", .003f, Finish.Wood);
                Box(new Vector3(1.485f + side * .015f, 1.915f, -2.68f + side * .028f),
                    new Vector3(.041f, 1.25f, .056f), trim, .003f, Finish.Wood);
            }
            Box(new Vector3(1.485f, 1.226f, -2.563f), new Vector3(2.54f, .065f, .325f),
                oak, .012f, Finish.Wood);
            Box(new Vector3(1.485f, 1.18f, -2.576f), new Vector3(2.42f, .034f, .098f),
                "8A614C", .004f, Finish.Wood);
            Box(new Vector3(1.504f, 1.827f, -2.641f), new Vector3(.027f, .081f, .027f),
                "80594B", .005f, Finish.Metal);
            Box(new Vector3(1.485f, 1.838f, -2.618f), new Vector3(.067f, .016f, .024f),
                "D4A35A", .005f, Finish.Metal);

            Rod(new Vector3(.095f, 2.731f, -2.37f), new Vector3(2.875f, 2.731f, -2.37f),
                .016f, "906046", Finish.Wood);
            WindowCurtain(.158f, 1f);
            WindowCurtain(2.812f, -1f);
            WindowPot();
            WindowCampus();
        }

        void WindowCurtain(float x, float side)
        {
            const string brass = "D0A365";
            var bracket = new Vector3(x + side * .06f, 2.731f, -2.37f);
            Rod(bracket + Vector3.back * .26f, bracket, .012f, brass, Finish.Metal);
            Ellipsoid(new Vector3(x - side * .06f, 2.731f, -2.37f),
                new Vector3(.079f, .067f, .067f), brass, Finish.Metal, segments: 10);

            // Gravity opens the lower edge. The main folds gather into the tie at v=0.31.
            Vector3 Drape(float u, float v)
            {
                float fromTie = v - .31f;
                float spread = fromTie > 0 ? .38f : 1.28f;
                float width = .171f + spread * fromTie * fromTie * (fromTie > 0 ? 2f : 1.5f);
                float angle = 10f * Mathf.PI * u + .48f * Mathf.Sin(5f * v + 3f * u * side);
                float pleat = Mathf.Cos(angle) + .12f * Mathf.Sin(2f * angle);
                float px = x + side * (.028f * Mathf.Sin(v * 3f) + width * u);
                float hem = 1.19f + .021f * pleat + .032f * u;
                float py = Mathf.Lerp(hem, 2.704f - .014f * pleat, v);
                float pz = -2.349f + (.012f + width * .064f) * pleat +
                    .030f * Mathf.Sin(4.4f * v) - .034f * Mathf.Exp(-90f * fromTie * fromTie);
                return new Vector3(px, py, pz);
            }
            bool flip = side < 0;
            Grid(50, 25, Drape, "677998", Finish.Cloth, flip);
            Grid(50, 2, (u, v) => Drape(u, .017f + v * .012f) + Vector3.forward * .002f,
                "ACB9C2", Finish.Cloth, flip);
            Grid(2, 25, (u, v) => Drape(.969f + u * .025f, v) + Vector3.forward * .003f,
                "C3C6C9", Finish.Cloth, flip);
            for (int loop = 0; loop <= 5; loop++)
            {
                var p = Drape(loop / 5f, 1);
                Box(new Vector3(p.x, 2.713f, -2.357f), new Vector3(.039f, .082f, .061f),
                    "7E89A7", .011f, Finish.Cloth);
            }
            Grid(16, 3, (u, v) => new Vector3(x + side * (.013f + .197f * u),
                1.64f + .044f * v + .014f * u, -2.34f + .053f * Mathf.Sin(u * Mathf.PI)),
                "4B5876", Finish.Cloth, flip);
            var knot = new Vector3(x + side * .165f, 1.667f, -2.295f);
            var bead = knot + new Vector3(side * .025f, -.119f, .018f);
            Rod(knot, bead, .005f, brass, Finish.Cloth);
            Ellipsoid(bead, Vector3.one * .029f, brass, Finish.Metal, segments: 8);
            Taper(bead, bead + Vector3.down * .078f, .008f, .022f, "F1C880", Finish.Cloth, 10);
        }

        void WindowPot()
        {
            var basePoint = new Vector3(.794f, 1.26f, -2.516f);
            var top = basePoint + Vector3.up * .126f;
            Taper(basePoint, top, .058f, .077f, "F6E3C6");
            Rod(top - Vector3.up * .02f, top, .082f, "DC9C70", sides: 20);
            Rod(top, top + Vector3.up * .003f, .069f, "634E44");
            for (int i = 0; i < 13; i++)
            {
                var heading = Quaternion.Euler(0, i * 137.5f, 0);
                float reach = .143f - i * .007f;
                var tip = top + heading * new Vector3(reach, .062f + i * .014f, 0);
                Rod(top, tip, .0025f, "72854C", sides: 5);
                var leaf = heading * Quaternion.Euler(0, 0, -54f + i * 3f);
                Ellipsoid(tip, new Vector3(.048f, .109f, .029f), i % 3 == 0 ? "B4C375" : "758B56",
                    Finish.Plain, leaf.eulerAngles, 8);
            }
        }

        // Compose the campus at the entrance viewpoint, then place its parts at
        // different physical depths so head motion produces stereo parallax.
        static Vector3 WindowAt(float x, float y, float z)
        {
            float scale = (2.55f - z) / 5.17f;
            return new Vector3(x * scale, 1.60f + (y - 1.60f) * scale, z);
        }

        void WindowSky()
        {
            var sun = new Vector2(1.92f, 1.911f);
            const int cols = 47, rows = 33;
            int first = vertices.Count;
            for (int j = 0; j <= rows; j++)
            {
                float y = j == 0 ? -12f : j == rows ? 14f : 1.165f + (j - 1) * .0525f;
                Color sky = Color.Lerp(Pigment("E78377"), Pigment("FFCDA1"), Mathf.InverseLerp(1.41f, 1.86f, y));
                sky = Color.Lerp(sky, Pigment("D58789"), Mathf.InverseLerp(1.86f, 2.13f, y));
                sky = Color.Lerp(sky, Pigment("757FB2"), Mathf.InverseLerp(2.13f, 2.60f, y));
                sky = Color.Lerp(sky, Pigment("2E4784"), Mathf.InverseLerp(2.60f, 3.51f, y));
                for (int i = 0; i <= cols; i++)
                {
                    float x = i == 0 ? -13f : i == cols ? 14f : .14f + (i - 1) * .077f;
                    float r = (new Vector2(x, y) - sun).sqrMagnitude;
                    Color rim = Color.Lerp(sky, Pigment("FFE692"), Mathf.Exp(-5f * r) * .88f);
                    Color glow = Color.Lerp(rim, Pigment("FFFFDF"), Mathf.Exp(-54f * r));
                    Vertex(WindowAt(x, y, -19f), Vector3.forward, glow, Finish.Glow);
                    int index = first + j * (cols + 1) + i;
                    if (i < cols && j < rows)
                        Quad(index, index + 1, index + cols + 2, index + cols + 1);
                }
            }
            var disk = WindowAt(sun.x, sun.y, -18.5f);
            Rod(disk, disk + Vector3.forward * .004f, .369f, "FFFFEF", Finish.Glow, 48);
            WindowCloud(.73f, 2.247f, 1.17f, .128f);
            WindowCloud(1.35f, 2.136f, .66f, .047f);
            WindowCloud(2.45f, 2.325f, 1.18f, .14f);
            WindowCloud(2.40f, 1.953f, .87f, .046f);
            WindowCloud(1.17f, 1.987f, .54f, .036f);
            WindowCloud(1.66f, 2.401f, .37f, .021f);

            // Several ridges in fading layers behind the roofs.
            for (int layer = 0; layer < 2; layer++)
            {
                float z = -16f + layer * 1.4f;
                float Height(float x) => 1.784f - layer * .091f +
                    .055f * Mathf.Sin(x * 7f + layer * 2f) + .024f * Mathf.Sin(x * 20f) +
                    .017f * Mathf.Sin(x * 27f + layer) + .009f * Mathf.Sin(x * 63f + layer);
                for (int i = -40; i < 96; i++)
                {
                    float a = i * .061f, b = (i + 1) * .061f;
                    GradientQuad(WindowAt(a, .17f, z), WindowAt(b, .17f, z),
                        WindowAt(b, Height(b), z), WindowAt(a, Height(a), z),
                        "E8C4BA", layer == 0 ? "E3AAA4" : "BE98A1");
                }
            }
            for (int i = 0; i < 3; i++)
            {
                var center = WindowAt(1.22f + i * .09f, 2.119f + i * .04f - i * i * .019f, -13f);
                for (int side = -1; side <= 1; side += 2)
                {
                    var elbow = center + new Vector3(side * .029f, .021f + side * .009f, 0);
                    Taper(center, elbow, .007f, .005f, "99746D", Finish.Glow, 5);
                    Taper(elbow, elbow + new Vector3(.033f * side, -.001f, 0),
                        .005f, .0009f, "99746D", Finish.Glow, 5);
                }
            }
        }

        void WindowCloud(float x, float y, float span, float height)
        {
            const int segments = 52;
            Vector3 Point(float t, bool upper)
            {
                float d = Mathf.Sin(Mathf.PI * t);
                float top = .0003f + height * Mathf.Sqrt(Mathf.Clamp01(d)) * (.54f + .17f * Mathf.Sin(t * 13 + x) +
                    .18f * Mathf.Sin(t * 24 + y) + .06f * Mathf.Sin(t * 66));
                float baseY = y + .02f * span * t + .052f * height * Mathf.Sin(18 * t);
                return WindowAt(x + (t - .5f) * span, baseY + (upper ? top : 0), -17f);
            }
            for (int i = 0; i < segments; i++)
            {
                float a = i / (float)segments, b = (i + 1) / (float)segments;
                GradientQuad(Point(a, false), Point(b, false), Point(b, true), Point(a, true),
                    y > 2.1f ? "EFBEB9" : "FFC697", "FFF4CF");
            }
        }

        void WindowCampus()
        {
            WindowSky();
            var rng = new System.Random(260911);
            // Soft silhouettes and a handful of lit rooms in the distance.
            for (int i = -8; i < 22; i++)
            {
                float x = .179f * i;
                float h = 1.54f + (float)rng.NextDouble() * .139f;
                float z = -13f + (float)rng.NextDouble() * .52f;
                Box(WindowAt(x, h - .46f, z), new Vector3(.52f, 2.73f, .42f),
                    i % 2 == 0 ? "795E78" : "5D5972", finish: Finish.Glow);
                for(int row=0;row<4;row++)
                    for(int col=0;col<3;col++)
                        Box(WindowAt(x+(col-1)*.05f,h-.09f*row-.037f,z+.271f),new Vector3(.088f,.126f,.03f),
                            (i*7+col*3+row*5)%7==1?"FFD494":"424059",finish:Finish.Glow);
                if (i % 3 == 0)
                    Box(WindowAt(x - .032f, h, z), new Vector3(.17f, .15f, .21f),
                        "55475A", finish: Finish.Glow);
            }
            // Backlit power lines at a different depth from the apartment roofs.
            const float pole = .676f;
            Rod(WindowAt(pole, .9f,-7.4f),WindowAt(pole,2.19f,-7.4f),.041f,"403D52",Finish.Glow);
            for(int arm=0;arm<2;arm++)
            {
                float y = 2.13f-.154f*arm;
                Rod(WindowAt(pole-.164f,y,-7.4f),WindowAt(pole+.164f,y,-7.4f),.013f,"403D52",Finish.Glow);
                foreach(int side in new[]{-1,1})
                {
                    var start = WindowAt(pole+.131f*side,y+.033f,-7.4f);
                    Rod(start,start+Vector3.down*.064f,.022f,"514A5B",Finish.Glow);
                    Vector3 Wire(float u) => start+new Vector3(7*u,.54f*u*u-.51f*u+.085f*side*u,.72f*u);
                    for (int k=-10;k<15;k++)
                        Rod(Wire(k*.09f),Wire((k+1)*.09f),.004f,"39384B",Finish.Glow,6);
                }
            }
            WindowHall(1.073f, true);
            WindowHall(1.914f, false);
            GradientQuad(WindowAt(-9, -9, -9.5f), WindowAt(9, -9, -9.5f),
                WindowAt(9, 1.22f, -9.5f), WindowAt(-9, 1.22f, -9.5f), "464C55", "768276");
            for (int i = -7; i < 20; i++)
            {
                float x = i * .186f, y = 1.33f + .045f * Mathf.Sin(i * 1.8f);
                WindowCrown(rng, x, y, -8.75f + .2f * (i % 4), .173f, .126f, "4E6771", "718370");
            }
            WindowBough(rng, .464f, 1.79f, -6.9f, 1f);
            WindowBough(rng, 2.494f, 1.898f, -5.35f, -1f);
        }

        void WindowHall(float x, bool tower)
        {
            float z = tower ? -11.72f : -10.31f;
            float s = (2.55f - z) / 5.17f;
            float h = tower ? 1.69f : 1.576f;
            void Beam(float xOffset, float y, float w, float height, float depth, string paint)
            {
                var p = WindowAt(x + xOffset, h + y, z);
                p.z += depth * s * .5f;
                Box(p, new Vector3(w, height, depth) * s, paint, finish: Finish.Glow);
            }
            Beam(0, -.28f, .695f, .56f, .05f, tower ? "BC745D" : "AD7267");
            Beam(0, 0, .718f, .012f, .064f, "FFCB90");
            Beam(0, -.129f, .703f, .009f, .058f, "E5A473");
            for (int i = -6; i <= 6; i++)
            {
                for (int row = 0; row < 2; row++)
                {
                    float y = -.067f - .118f * row;
                    Beam(i * .052f, y, .028f, .064f, .055f,
                        (row + i) % 3 == 0 ? "FFDB93" : "685B6A");
                    Beam(i * .052f, y - .035f, .034f, .005f, .06f, "FFD49A");
                }
            }
            GradientQuad(WindowAt(x - .376f, h, z), WindowAt(x + .376f, h, z),
                WindowAt(x + .315f, h + .065f, z), WindowAt(x - .315f, h + .065f, z), "565271", "90758B");
            if (!tower) return;
            Beam(0, .021f, .146f, .223f, .1f, "D48C69");
            Beam(0, .123f, .174f, .013f, .113f, "FFE7B5");
            for (int i = -1; i <= 1; i++)
                Beam(.041f * i, .084f, .024f, .046f, .107f, "775965");
            var dome = WindowAt(x, h + .126f, z) + Vector3.forward * (.04f * s);
            Ellipsoid(dome, new Vector3(.151f, .132f, .104f) * s, "52687A", Finish.Glow);
            Taper(dome + Vector3.up * (.059f * s), dome + Vector3.up * (.099f * s),
                .008f * s, .001f, "5D616E", Finish.Glow, 6);
        }

        // Compact irregular fans let the foliage carry sunlit rims without a texture.
        void WindowCrown(System.Random rng, float x, float y, float z, float width, float height,
            string shade, string light)
        {
            int center = vertices.Count;
            Color low = Pigment(shade), high = Pigment(light);
            Vertex(WindowAt(x, y, z + .025f), Vector3.forward, Color.Lerp(low, high, .27f), Finish.Glow);
            const int samples = 29;
            for (int i = 0; i < samples; i++)
            {
                float a = i * Mathf.PI * 2 / samples;
                float r = .76f + (float)rng.NextDouble() * .24f;
                float dx = Mathf.Cos(a) * r, dy = Mathf.Sin(a) * r;
                var col = Color.Lerp(low, high, Mathf.Clamp01(.41f + dy * .65f + .1f * dx));
                Vertex(WindowAt(x + dx * width, y + dy * height, z), Vector3.forward, col, Finish.Glow);
                triangles.Add(center);
                triangles.Add(center + 1 + i);
                triangles.Add(center + 1 + (i + 1) % samples);
            }
        }

        void WindowBough(System.Random rng, float x, float y, float z, float direction)
        {
            float Next() => (float)rng.NextDouble();
            var trunk = WindowAt(x - direction * .1f, y - .81f, z);
            var fork = WindowAt(x, y - .236f, z);
            Taper(trunk, fork, .085f, .03f, "554650", Finish.Glow, 7);
            for (int i = 0; i < 7; i++)
            {
                float dx = (i - 2) * .11f;
                float bx = x + direction * dx;
                float by = y + Next() * .12f - Mathf.Abs(dx) * .81f;
                float bz = z + Next() * .15f;
                var tip = WindowAt(bx, by, bz);
                Taper(fork, tip, .027f, .006f, "65565D", Finish.Glow, 6);
                WindowCrown(rng, bx, by, bz + .03f, .22f, .182f, "3A5358", "7F8A58");
                for (int tuft = 0; tuft < 14; tuft++)
                {
                    float a = tuft * 2.4f;
                    float tx = bx + (.06f + Next() * .133f) * Mathf.Cos(a);
                    float ty = by + (.07f + Next() * .087f) * Mathf.Sin(a);
                    float tz = bz + .047f + tuft * .012f;
                    float r = .034f + Next() * .059f;
                    bool lit = ty > by;
                    WindowCrown(rng, tx, ty, tz, r, r * .77f,
                        lit ? "6B7E54" : "38535A", lit ? "FCE88D" : "9AAC61");
                    for (int leaf = 0; leaf < 6; leaf++)
                    {
                        float lx = tx + (Next() - .5f) * r * 1.95f;
                        float ly = ty + Next() * r * .90f;
                        float w = .004f + Next() * .013f;
                        var p = WindowAt(lx, ly, tz + .014f);
                        var u = WindowAt(lx + w, ly + .006f, tz + .014f) - p;
                        var v = new Vector3(-u.y, u.x, 0) * .56f;
                        GradientQuad(p - u, p - v, p + u, p + v,
                            lit ? "BFBC67" : "708550", lit ? "FFF195" : "A1B66A");
                    }
                }
            }
        }
    }
}
