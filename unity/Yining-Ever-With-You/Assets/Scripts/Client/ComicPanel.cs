using UnityEngine;
using UnityEngine.UI;

namespace Yining
{
    // Original three-page two-ink zine. Geometry remains sharp on the XR canvas.
    public sealed class ComicPanel : MaskableGraphic
    {
        int page;
        string edition;
        readonly Color32 Ink = new(38, 50, 74, 255), Red = new(195, 77, 57, 255),
            Paper = new(255, 249, 225, 255), Fog = new(187, 196, 193, 255);
        VertexHelper pen;

        public void Draw(int number, string print)
        {
            page = number;
            edition = print;
            SetVerticesDirty();
        }

        void Quad(Vector2 a, Vector2 b, Vector2 c, Vector2 d, Color32 color)
        {
            int i = pen.currentVertCount;
            foreach (var v in new[] { a, b, c, d }) pen.AddVert(v, color, Vector2.zero);
            pen.AddTriangle(i, i + 1, i + 2);
            pen.AddTriangle(i, i + 2, i + 3);
        }

        void Fill(float x, float y, float w, float h, Color32 color)
            => Quad(new(x,y), new(x,y+h), new(x+w,y+h), new(x+w,y), color);

        void Line(float x, float y, float u, float v, float width, Color32 color)
        {
            Vector2 a = new(x,y), b = new(u,v);
            Vector2 o = new Vector2(y-v,u-x).normalized * (width * .5f);
            Quad(a-o,a+o,b+o,b-o,color);
        }

        void Oval(float x, float y, float w, float h, Color32 color)
        {
            for (int i=0; i<20; ++i)
            {
                float a=i*Mathf.PI/10, b=(i+1)*Mathf.PI/10;
                Vector2 p=new(x,y);
                Quad(p, new(x+w*Mathf.Cos(b),y+h*Mathf.Sin(b)),
                    new(x+w*Mathf.Cos(a),y+h*Mathf.Sin(a)), p, color);
            }
        }

        void Cat(float x, float y)
        {
            Line(x,y,x+27,y-4,5,Ink);
            Line(x+26,y-4,x+34,y+2,5,Ink);
            Oval(x,y+9,16,16,Ink);
            Oval(x-3,y+29,17,13,Ink);
            for (int j=-1;j<=1;j+=2)
            {
                float t=x-3+11*j;
                Quad(new(t-6,y+34),new(t+4*j,y+49),new(t+6,y+34),new(t,y+27),Ink);
                Oval(x-3+j*7,y+30,3,2,Paper);
            }
            Fill(x-13,y+16,22,4,Red);
        }

        protected override void OnPopulateMesh(VertexHelper vh)
        {
            pen = vh;
            pen.Clear();
            Fill(-206,-102,412,204,Ink);
            Fill(-203,-99,406,198,Paper);
            if (page == 2)
            {
                if (edition == "revise")
                {
                    for (int i=0;i<6;i++)
                    {
                        float x=-135+i*43, y=-62+i*21+16*(i%2);
                        Oval(x,y,7,5,Ink);
                        for (int j=-1;j<=1;j++) Oval(x+j*6,y+10-Mathf.Abs(j)*2,2,3,Ink);
                    }
                }
                if (edition == "keep") Oval(181,-79,6,6,Red);
                return;
            }
            bool end = page == 3;
            Fill(-202,-51,404,148,end ? Fog : Paper);
            Oval(end ? -85 : 84,42,34,34,Red);
            for (int i=0;i<20;i++)
            {
                int h=9+i*17%37;
                Fill(-201+i*20,-47,19,h,Ink);
                for (int j=0;j<h-5;j+=9) Fill(-197+i*20,-44+j,5,3,Paper);
            }
            Fill(-202,-61,404,15,Paper);
            Fill(-202,-64,404,3,Ink);
            for (int i=-190;i<191;i+=55) Line(i,-79,i+22,-79,2,Fog);
            Fill(-159,-61,6,123,Ink);
            Oval(-156,57,24,24,Ink);
            Oval(-156,57,20,20,Paper);
            Fill(-173,54,34,6,Red);
            Fill(-167,0,24,28,Paper);
            for (int i=1;i<6;i++) Fill(-164,i*4,17,1,Ink);
            if (!end)
            {
                Fill(-101,-39,119,57,Red);
                Fill(-100,-34,116,6,Paper);
                for (int j=0;j<5;j++) Fill(-95+j*23,-15,17,25,Ink);
                for (int j=0;j<2;j++) Oval(-82+j*79,-39,10,10,Ink);
                for (int j=0;j<6;j++) Line(21+j*6,7-j*6,78+j*6,7-j*6,1,Ink);
            }
            else
            {
                Fill(-49,-34,173,7,Ink);
                Fill(-40,-66,5,36,Ink);
                Fill(104,-66,5,36,Ink);
                Oval(20,40,23,26,Ink);
                Quad(new(-9,3),new(0,44),new(40,44),new(48,2),Ink);
                Quad(new(-8,-31),new(3,16),new(36,16),new(49,-31),Red);
                Line(-4,-28,-29,-39,12,Ink);
                Line(-30,-37,-25,-65,8,Ink);
                Fill(-42,-70,22,7,Ink);
                Line(33,12,76,0,7,Red);
                Line(72,0,92,7,6,Red);
            }
            Cat(end ? 79 : 138, end ? -22 : -52);
        }
    }
}
