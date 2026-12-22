using UnityEngine;
using UnityEngine.UI;

namespace Yining
{
    // Original vector artwork, drawn on the same canvas as the type.
    public sealed class PostcardArt : MaskableGraphic
    {
        public enum Motif { Skyline, Star, Voice, Book, Menu, Aim, Arrow, Shade, Cat }
        Motif motif;
        float amount;
        VertexHelper pen;

        public void Paint(Motif shape, Color tint, float progress = 0)
        {
            if (motif == shape && color == tint && Mathf.Approximately(amount, progress)) return;
            motif = shape;
            color = tint;
            amount = progress;
            SetVerticesDirty();
        }

        void Quad(Vector2 a, Vector2 b, Vector2 c, Vector2 d, Color low, Color high)
        {
            int i = pen.currentVertCount;
            pen.AddVert(a, low, Vector2.zero);
            pen.AddVert(b, high, Vector2.zero);
            pen.AddVert(c, high, Vector2.zero);
            pen.AddVert(d, low, Vector2.zero);
            pen.AddTriangle(i, i + 1, i + 2);
            pen.AddTriangle(i, i + 2, i + 3);
        }

        void Box(float x, float y, float w, float h, Color ink)
            => Quad(new(x,y), new(x,y+h), new(x+w,y+h), new(x+w,y), ink, ink);

        void Line(Vector2 a, Vector2 b, float w, Color ink)
        {
            Vector2 n = Vector2.Perpendicular(b - a).normalized * (w * .5f);
            Quad(a - n, a + n, b + n, b - n, ink, ink);
        }

        static Vector2 Polar(float a, float x, float y)
            => new(Mathf.Cos(a) * x, Mathf.Sin(a) * y);

        void Oval(float x, float y, float rx, float ry, Color ink)
        {
            Vector2 p = new(x, y);
            int i = pen.currentVertCount;
            pen.AddVert(p, ink, Vector2.zero);
            for (int j = 0; j <= 40; j++)
            {
                pen.AddVert(p + Polar(-j * Mathf.PI / 20, rx, ry), ink, Vector2.zero);
                if (j > 0) pen.AddTriangle(i, i + j, i + j + 1);
            }
        }

        void Spark(float x, float y, float r, Color ink)
        {
            Vector2 p = new(x, y);
            for (int i = 0; i < 4; i++)
            {
                Vector2 a = Polar(i * Mathf.PI / 2, r * .78f, r);
                Vector2 b = Vector2.Perpendicular(a) * .23f;
                Quad(p, p - b, p + a, p + b, ink, ink);
            }
        }

        void Kitten(float x, float y, float s, Color ink)
        {
            Oval(x, y + 10 * s, 10 * s, 14 * s, ink);
            Oval(x, y + 24 * s, 9 * s, 7.3f * s, ink);
            for (int sign = -1; sign <= 1; sign += 2)
            {
                Vector2 ear = new(x + 8 * sign * s, y + 26 * s);
                Quad(ear, ear + new Vector2(sign, 10) * s, ear + new Vector2(-6 * sign, 3) * s,
                    ear + new Vector2(-6 * sign, 0) * s, ink, ink);
            }
        }

        void Skyline()
        {
            Color night = new Color32(51, 46, 82, 255), cloud = new Color32(255, 204, 175, 255);
            Color light = new Color32(255, 240, 199, 255), far = new Color32(160, 107, 133, 255);
            Quad(new(-232,-61), new(-232,61), new(232,61), new(232,-61),
                 new Color32(255,181,122,255), new Color32(102,89,151,255));
            Quad(new(-232,-61), new(-232,14), new(232,14), new(232,-61),
                 new Color32(255,199,127,255), new Color(1,.46f,.47f,0));
            Oval(62, 0, 32, 32, light);
            for (int i = 0; i < 18; i++)
            {
                float x = -212 + i * 23;
                float y = 4 + 24 * Mathf.Sin(i * 7.2f);
                Box(x, y, 9 + (i * 17) % 36, 1 + i % 2, new Color(1,.84f,.73f,.46f));
            }
            for (int i = 0; i < 36; i++)
            {
                float x = -232 + 13 * i;
                float h = 21 + i * 31 % 25;
                Box(x, -61, Mathf.Min(14, 232 - x), h, far);
                if (i % 3 == 0) Box(x+2, h-61, 5, 3, far);
            }
            for (int i = 0; i < 20; i++)
            {
                float x = -232 + 24 * i, h = 12 + (i * 17 + 1) % 21;
                Color mid = new Color32(94, 71, 110, 255);
                Box(x, -61, Mathf.Min(25,232-x), h, mid);
                if (i < 19)
                    for (int j = 0; j < 3; j++)
                        if ((i+j)%3 != 0) Box(x+4+6*j,h-68,3,3,cloud);
            }
            Box(-173,-57,4,104,night);
            Box(-187,33,32,2,night);
            for (int i = 0; i < 3; i++)
            {
                float x = -183 + i*12;
                Box(x,33,2,6,night);
                Line(new(-232,24+i*5), new(x,38), 1,night);
                Vector2 last = new(x, 38);
                for (int k = 1; k <= 24; k++)
                {
                    float t = k / 24f;
                    Vector2 next = new(Mathf.Lerp(x,232,t), 38 + t*19 - (89+i*17)*t*(1-t));
                    Line(last,next,.86f,night);
                    last = next;
                }
            }
            Box(-232,-61,464,10,night);
            Box(-232,-48,464,2,night);
            for (int i=0; i<12; i++) Box(-214 + i*39,-58,2,12,night);
            Kitten(126,-52,1.16f,night);
            Kitten(146,-53,.91f,night);
            for (int i=0; i<23; i++)
            {
                float x = 153 + i;
                Oval(x,-50 + Mathf.Sin(i*.25f)*2 + Mathf.Max(0,i-17),1.7f,1.7f,night);
            }
            Spark(-70,40,6,light);
            Spark(-82,33,2.4f,light);
            Spark(102,37,4,light);
            Spark(203,10,5,light);
        }

        protected override void OnPopulateMesh(VertexHelper vh)
        {
            vh.Clear();
            pen = vh;
            Color ink = color;
            Rect r = rectTransform.rect;
            switch (motif)
            {
                case Motif.Skyline: Skyline(); break;
                case Motif.Star: Spark(0,0,10,ink); break;
                case Motif.Cat: Kitten(0,-18,.92f,ink); break;
                case Motif.Voice:
                    for (int i = -2; i <= 2; i++)
                    {
                        float h = i == 0 ? 10 : Mathf.Abs(i) == 1 ? 6 : 3;
                        Box(i*4-1,-h,2,2*h,ink);
                    }
                    break;
                case Motif.Book:
                    for (int sign = -1; sign <= 1; sign += 2)
                    {
                        Line(new(0,6), new(sign*10,8), 1.6f, ink);
                        Line(new(0,-8), new(sign*10,-6), 1.6f, ink);
                        Box(sign*10-.8f,-7,1.6f,16,ink);
                    }
                    Box(-.8f,-8,1.6f,15,ink);
                    break;
                case Motif.Menu:
                    for (int i = -1; i <= 1; i++) Box(-9,i*6-1,18,2,ink);
                    break;
                case Motif.Arrow:
                    Line(new(-11,0),new(10,0),2,ink);
                    Line(new(2,8),new(10.5f,-.5f),2,ink);
                    Line(new(2,-8),new(10.5f,.5f),2,ink);
                    break;
                case Motif.Aim:
                    Oval(0,0,3.7f,3.7f,new Color(0,0,0,.55f));
                    Oval(0,0,2.5f,2.5f,ink);
                    if (amount <= 0) break;
                    for (int i=0; i<52; i++)
                    {
                        float a = Mathf.PI * (.5f - i/26f);
                        Line(Polar(a,12,12),Polar(a-.128f,12,12),2.7f,
                            i < 52*amount ? ink : new Color(0,0,0,.48f));
                    }
                    break;
                case Motif.Shade:
                    Quad(r.min,new(r.xMin,r.yMax),r.max,new(r.xMax,r.yMin),ink,new Color(ink.r,ink.g,ink.b,0));
                    break;
            }
        }
    }
}
