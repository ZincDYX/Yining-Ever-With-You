using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        static Vector3 V(float x, float y, float z) => new(x,y,z);
        const string Maple = "C58C60", Milk = "F9EADC", Brass = "BE8B50";

        void Shell()
        {
            // The window is an opening. The exterior can be seen from both eyes at room scale.
            void Wall(float x0, float x1, float y0, float y1) =>
                Box(V((x0+x1)/2,(y0+y1)/2,-2.665f),V(x1-x0,y1-y0,.09f),"F6E8DA",0,Finish.Plaster);
            Wall(-3, .36f, 0, 2.95f);
            Wall(2.61f, 3, 0, 2.95f);
            Wall(.36f, 2.61f, 0, 1.22f);
            Wall(.36f, 2.61f, 2.61f, 2.95f);
            Box(V(0,1.475f,3.145f),V(6,2.95f,.09f),"EFD9CD",0,Finish.Plaster);
            Box(V(0,2.995f,.24f),V(6,.09f,5.72f),"FFF7E8",0,Finish.Plaster);

            foreach (int side in new[]{-1,1})
            {
                Box(V(side*3.045f,1.475f,.24f),V(.09f,2.95f,5.72f),side < 0 ? "F6EAE0" : "EACEC5",0,Finish.Plaster);
                foreach (float y in new[]{.051f,2.916f})
                {
                    Box(V(side*2.982f,y,.24f),V(.042f,.096f,5.72f), Milk,.007f,Finish.Wood);
                    Box(V(0,y,.24f+side*2.846f),V(5.94f,.096f,.041f), Milk,.006f,Finish.Wood);
                }
            }

            // Staggered floorboards. The supporting collider is a separate NavFloor.
            Box(V(0,-.017f,.24f), V(6,.034f,5.72f),"90664C",0,Finish.Wood);
            var rng = new System.Random(19);
            string[] oak = {"D8AB82","D9AC80","E0B78F","D4A67F","E6BC92","D5A781"};
            for (int i=0;i<32;i++)
            {
                float depth = 5.72f/32;
                float left = -3;
                for (int j=0;j<4 && left < 2.99f;j++)
                {
                    float right = Mathf.Min(3,left+(j==0 ? .77f+(i%3)*.67f : 2.09f));
                    Box(V(.5f*(left+right),.001f,-2.62f+depth*(i+.5f)),
                        V(right-left-.001f,.004f,depth-.0015f),oak[rng.Next(oak.Length)],0,Finish.Wood);
                    left = right;
                }
            }

            // Woven floor mat, broken stripe selvedge and knotted fringe.
            Box(V(0,.009f,.65f),V(2.89f,.012f,1.95f),"DBB090",.004f,Finish.Cloth);
            Box(V(0,.015f,.65f),V(2.8f,.002f,1.86f),"ECCFB4",0,Finish.Cloth);
            for (int s=-1;s<=1;s+=2)
            {
                for (int k=0;k<4;k++)
                {
                    string color = k==1 ? "A26157" : "F7E4CE";
                    Box(V(0,.0164f,.65f+s*(.78f+.033f*k)),V(2.63f,.001f,k==1 ? .032f:.016f),color,0,Finish.Cloth);
                    Box(V(s*(1.25f+.033f*k),.0165f,.65f),V(k==1 ? .032f:.016f,.001f,1.65f),color,0,Finish.Cloth);
                }
                for(int i=0;i<64;i++)
                {
                    float z = -.315f+.0304f*i;
                    Rod(V(s*1.439f,.011f,z), V(s*(1.49f+.012f*Mathf.Sin(i)),.005f,z+.005f),
                        .005f,"F2DAC1",Finish.Cloth,5);
                }
            }

            Rod(V(0,2.91f,.09f),V(0,2.95f,.09f),.29f,"C29872",Finish.Wood,48);
            Rod(V(0,2.85f,.09f),V(0,2.915f,.09f),.267f,"FFF3D9",Finish.Glow,48);

            // A clock in the gap between the bed and the easel.
            Vector3 clock = V(-.192f,2.13f,-2.577f);
            Rod(clock-Vector3.forward*.04f,clock+Vector3.forward*.012f,.178f,"A7724E",Finish.Wood,56);
            Rod(clock+Vector3.forward*.012f,clock+Vector3.forward*.015f,.16f,"FFF5DE",Finish.Paper,56);
            for(int i=0;i<12;i++)
            {
                float a = Mathf.PI*i/6;
                Vector3 d = V(Mathf.Sin(a),Mathf.Cos(a),0);
                Rod(clock+d*.131f+Vector3.forward*.017f,clock+d*.145f+Vector3.forward*.017f,.004f,"745044");
            }
            Vector3 pivot=clock+Vector3.forward*.021f;
            Rod(pivot,pivot+V(.031f,-.081f,0),.007f,"59362E");
            Rod(pivot,pivot+V(-.099f,.06f,0),.004f,"704439");
            Ellipsoid(pivot,V(.023f,.023f,.017f),Brass,Finish.Metal);

            // Line of clipped prints over the pillows.
            Vector3 last = default;
            for (int i=0; i<=44; i++)
            {
                float u = i/44f;
                Vector3 q = V(-.64f+3.45f*u,2.784f-.164f*4*u*(1-u),-2.379f);
                if (i>0) Rod(last,q,.003f,"805844",Finish.Plain,5);
                if (i%2==1)
                {
                    Rod(q,q-Vector3.up*.027f,.007f,Brass,Finish.Metal,7);
                    Ellipsoid(q-Vector3.up*.038f,V(.031f,.042f,.031f),"FFF3B3",Finish.Glow,default,10);
                }
                last=q;
            }
        }

        void Wardrobe()
        {
            // Entrance, panelled birch wardrobe and a tote on the wall behind the player.
            Box(V(-1.85f,1.085f,3.073f), V(1.036f,2.17f,.048f),"92654F",.005f,Finish.Wood);
            Box(V(-1.85f,1.065f,3.042f), V(.941f,2.13f,.045f),"C79269",.006f,Finish.Wood);
            foreach (var y in new[]{.54f,1.585f})
            {
                Box(V(-1.85f,y,3.013f),V(.764f,.88f,.018f),"A27255",.006f,Finish.Wood);
                Box(V(-1.85f,y,3.002f),V(.732f,.853f,.018f),"D3A87F",.006f,Finish.Wood);
            }
            Rod(V(-1.484f,1,3.02f),V(-1.484f,1,2.961f),.04f,Brass,Finish.Metal);
            Rod(V(-1.484f,1,2.951f),V(-1.617f,1,2.951f),.017f,"E4BA74",Finish.Metal);
            Box(V(-1.12f,1.1f,3.078f),V(.104f,.158f,.028f),Milk,.007f);
            Box(V(-1.12f,1.106f,3.059f),V(.075f,.1f,.013f),"E9D9C7",.005f);
            Box(V(1.907f,1.186f,2.806f),V(1.896f,2.372f,.567f),"AA7552",.025f,Finish.Wood);
            for (int i=0;i<4;i++)
            {
                float x=1.208f+i*.465f;
                Box(V(x,1.397f,2.51f),V(.455f,1.896f,.058f),i%2==0?"E4C2A1":"E6C8A9",.013f,Finish.Wood);
                Rod(V(x+(i%2==0?.177f:-.177f),.979f,2.448f),
                    V(x+(i%2==0?.177f:-.177f),1.177f,2.448f),.012f,Brass,Finish.Metal);
                for (int j=0;j<2;j++)
                    Rod(V(x+(i%2==0?.177f:-.177f),.99f+.174f*j,2.46f),
                        V(x+(i%2==0?.177f:-.177f),.99f+.174f*j,2.49f),.009f,Brass,Finish.Metal);
            }
            for (int i=0;i<2;i++)
            for (int j=0;j<2;j++)
            {
                Vector3 p=V(1.44f+i*.935f,.141f+j*.203f,2.51f);
                Box(p,V(.92f,.191f,.056f),"D8AC84",.012f,Finish.Wood);
                Rod(p+V(-.085f,0,-.047f),p+V(.085f,0,-.047f),.012f,Brass,Finish.Metal);
            }
            Box(V(-.31f,1.754f,3.059f), V(1.1f,.094f,.048f),"B27950",.01f,Finish.Wood);
            for(int i=0;i<4;i++)
            {
                float x = -.741f+.281f*i;
                Rod(V(x,1.75f,3.05f),V(x,1.773f,2.956f),.016f,Brass,Finish.Metal);
                Ellipsoid(V(x,1.773f,2.952f),V(.042f,.042f,.03f),Brass,Finish.Metal);
            }
            for (int i=-1;i<=1;i+=2)
                Rod(V(-.46f,1.786f,2.94f),V(-.46f+i*.095f,1.44f,2.945f),.014f,"D6B388",Finish.Cloth);
            Box(V(-.46f,1.254f,2.945f),V(.428f,.443f,.131f),"F5E3C0",.053f,Finish.Cloth,V(0,0,4));
            Rod(V(-.46f,1.273f,2.88f),V(-.46f,1.273f,2.873f),.084f,"BE6655",Finish.Cloth,31);
            Ellipsoid(V(-.46f,1.25f,2.867f),V(.135f,.045f,.017f),"FBDB99");
        }

        void Keepsakes()
        {
            // Two records above a low music cabinet. All art is original geometry.
            var dark="594448";
            Box(V(-2.786f,.352f,.155f),V(.418f,.633f,1.48f),"B07A5D",.018f,Finish.Wood);
            Box(V(-2.754f,.686f,.155f),V(.458f,.046f,1.54f),"DEAF80",.012f,Finish.Wood);
            for (int i=0;i<3;i++)
            {
                Vector3 p=V(-2.567f,.369f,-.315f+.473f*i);
                Box(p,V(.039f,.495f,.451f),"E1BE92",.009f,Finish.Wood);
                Rod(p+V(.018f,.145f,0),p+V(.054f,.145f,0),.022f,Brass,Finish.Metal);
            }
            Vector3 deck=V(-2.773f,.761f,.133f);
            Box(deck,V(.393f,.105f,.533f),"8A5B48",.013f,Finish.Wood);
            for (int i=0;i<4;i++)
            {
                float y = .054f+.004f*i;
                Rod(deck+V(0,y,-.038f),deck+V(0,y+.004f,-.038f),.159f-i*.015f,i%2==0?"382F39":"51474E",Finish.Metal,32);
            }
            Rod(deck+V(0,.07f,-.038f),deck+V(0,.074f,-.038f),.048f,"C65051",Finish.Paper,24);
            Rod(deck+V(-.157f,.093f,.185f),deck+V(.09f,.093f,.118f),.009f,Brass,Finish.Metal);
            foreach (int side in new[]{-1,1})
            {
                Vector3 p=deck+V(-.018f,.144f,.517f*side);
                Box(p,V(.226f,.388f,.264f),"815749",.015f,Finish.Wood);
                foreach(float y in new[]{-.064f,.108f})
                {
                    Vector3 q=p+V(.113f,y,0);
                    Rod(q,q+V(.015f,0,0),y<0?.093f:.043f,dark,Finish.Plain,26);
                    Ellipsoid(q+V(.019f,0,0),y<0?V(.039f,.095f,.095f):V(.024f,.045f,.045f),y<0?"796976":Brass);
                }
                Vector3 art=V(-2.974f,1.637f,.13f+side*.374f);
                Box(art,V(.044f,.882f,.652f),"885340",.009f,Finish.Wood);
                Box(art+V(.025f,0,0),V(.01f,.841f,.614f),"FFF1DC",0,Finish.Paper);
                Box(art+V(.034f,0,0),V(.01f,.73f,.503f),side>0?"E69177":"507979",0,Finish.Paper);
                Rod(art+V(.041f,.118f,0),art+V(.043f,.118f,0),.161f,"FFE1A2",Finish.Paper,48);
                for(int j=0;j<6;j++)
                {
                    var q=art+V(.044f+j*.002f,-.005f-j*.059f,0);
                    Box(q,V(.002f,.041f,.5f),j%2==0?"44435E":"837695",0,Finish.Paper);
                }
            }

            // Potted rubber tree in a ribbed terracotta planter.
            Vector3 pot=V(2.617f,.005f,-.428f);
            Taper(pot,pot+V(0,.423f,0),.144f,.225f,"CB775C",Finish.Plain,28);
            Rod(pot+V(0,.39f,0),pot+V(0,.44f,0),.24f,"E19771",Finish.Plain,28);
            Rod(pot+V(0,.439f,0),pot+V(0,.445f,0),.215f,"624634",Finish.Plain,28);
            for(int j=0;j<4;j++)
            {
                Vector3 end=V(.19f*Mathf.Cos(1.6f*j),1.63f-.21f*j,.18f*Mathf.Sin(1.6f*j));
                Rod(pot+V(0,.411f,0),pot+end,.013f,"725645",Finish.Wood,8);
                for (int i=0;i<7;i++)
                {
                    float a=i*2.4f+j*.7f;
                    Vector3 origin=pot+Vector3.Lerp(V(0,.411f,0),end,.44f+.09f*i);
                    Vector3 forward=V(Mathf.Cos(a),.468f,Mathf.Sin(a));
                    Vector3 lateral=Vector3.Cross(Vector3.up,forward);
                    Grid(8,4,(u,v)=>origin+forward*(.34f*u)+lateral*((v-.5f)*.154f*Mathf.Sin(Mathf.PI*u))
                        +V(0,.071f*Mathf.Sin(Mathf.PI*u)-.03f*Mathf.Abs(2*v-1)*Mathf.Sin(Mathf.PI*u),0),
                        i%2==0?"4F7855":"739161");
                    Rod(origin,origin+forward*.245f+V(0,.06f,0),.003f,"A4B77B",Finish.Plain,5);
                }
            }
        }
    }
}
