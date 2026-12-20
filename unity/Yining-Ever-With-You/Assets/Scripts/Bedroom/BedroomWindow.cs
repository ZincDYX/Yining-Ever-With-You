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
            WindBell();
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

        void WindBell()
        {
            // A brass bell with a long paper tail hangs in front of the left sash.
            Vector3 at = V(2.309f,2.36f,-2.29f);
            Rod(at,at+Vector3.up*.366f,.0023f,"714441",Finish.Cloth,6);
            Taper(at,at-Vector3.up*.094f,.023f,.064f,"B57946",Finish.Metal,20);
            Rod(at-Vector3.up*.09f,at-Vector3.up*.103f,.067f,"EFC187",Finish.Metal,20);
            Rod(at-Vector3.up*.09f,at+V(.009f,-.166f,.014f),.002f,"744748",Finish.Cloth,6);
            Ellipsoid(at+V(0,-.121f,0),V(.022f,.037f,.022f),"9E4946",Finish.Metal);
            Vector3 Paper(float u,float v) =>
                at+V(.01f+(u-.5f)*.064f+.047f*v*v,-.166f-.168f*v,
                    .014f+.021f*Mathf.Sin(4*v)+.024f*u*v);
            Grid(3,12,Paper,"C54739",Finish.Paper,true);
            Grid(3,12,Paper,"B33536",Finish.Paper);
            for(int k=0;k<4;k++)
            {
                Vector3 p = Paper(.5f,.173f+.148f*k);
                Rod(p,p+Vector3.forward*.002f,.008f,"F4D299",Finish.Paper,6);
            }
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

        // The skyline lies well behind the near wires, so motion parallax works in stereo.
        // Overscan beyond the center composition for close and oblique views.
        void WindowCampus()
        {
            Artwork(V(3.81f,3.735f,-19), Vector3.left*167.1f, Vector3.up*74.25f,
                    new(-3.5f,-3.5f), new(4.5f,4.5f), Finish.Campus);

            const float pole = .56f;
            Rod(WindowAt(pole, .6f,-7.4f),WindowAt(pole,2.192f,-7.4f),.042f,"433F4E",Finish.Glow);
            for(int arm=0;arm<2;arm++)
            {
                float y = 2.13f-.127f*arm;
                Rod(WindowAt(pole-.164f,y,-7.4f),WindowAt(pole+.164f,y,-7.4f),.011f,"534857",Finish.Glow);
                foreach(int side in new[]{-1,1})
                {
                    var start = WindowAt(pole+.131f*side,y+.033f,-7.4f);
                    Rod(start,start+Vector3.down*.064f,.021f,"514A5B",Finish.Glow);
                    Vector3 Wire(float u) => start+new Vector3(7*u,.54f*u*u-.51f*u+.085f*side*u,.72f*u);
                    for (int k=-10;k<15;k++)
                        Rod(Wire(k*.09f),Wire((k+1)*.09f),.0036f,"5F4858",Finish.Glow,6);
                }
            }
        }
    }
}
