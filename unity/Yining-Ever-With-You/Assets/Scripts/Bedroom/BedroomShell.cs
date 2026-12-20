using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        static Vector3 V(float x, float y, float z) => new(x,y,z);
        const string Maple = "C58C60", Milk = "F9EADC", Brass = "BE8B50";

        void Shell()
        {
            // 3.92 by 4.52 m, seen across the room from the entrance.
            void Wall(float a, float d, float bottom, float top) =>
                Box(V((a+d)*.5f,(bottom+top)*.5f,-2.205f),V(d-a,top-bottom,.09f),"DFE1DF",0,Finish.Plaster);
            Wall(-1.96f,-.628f,0,2.67f);
            Wall(1.15f,1.96f,0,2.67f);
            Wall(-.628f,1.15f,0,1.08f);
            Wall(-.628f,1.15f,2.47f,2.67f);
            Box(V(0,1.335f,2.405f),V(3.92f,2.67f,.09f),"C8C9C1",0,Finish.Plaster);
            Box(V(0,2.715f,.10f),V(3.92f,.09f,4.52f),"E1DED8",0,Finish.Plaster);
            foreach (int s in new[]{-1,1})
            {
                Box(V(s*2.005f,1.335f,.1f),V(.09f,2.67f,4.52f),s>0?"BCCAD2":"D6D6D2",0,Finish.Plaster);
                foreach (float y in new[]{.047f,2.647f})
                {
                    string edge = y > 1 ? "CFCBC3" : "7A6150";
                    Box(V(s*1.949f,y,.1f),V(.021f,.083f,4.52f),edge,.003f,Finish.Wood);
                    Box(V(0,y,.10f+s*2.25f),V(3.894f,.083f,.022f),edge,.003f,Finish.Wood);
                }
            }
            Box(V(0,-.02f,.10f),V(3.92f,.04f,4.52f),"493B36",0,Finish.Wood);
            var rng = new System.Random(28);
            string[] colors = {"A88164","AE8766","B38B68","A68168","BA9271","B08969"};
            for (int i=0;i<28;i++)
            {
                float depth = 4.52f/28;
                float left = -1.96f;
                for(int j=0;j<4 && left<1.959f;j++)
                {
                    float right = Mathf.Min(1.96f,left+(j==0?.45f+(i%3)*.56f:1.68f));
                    Box(V((left+right)/2,.001f,-2.16f+depth*(i+.5f)),V(right-left,.005f,depth),
                        colors[rng.Next(colors.Length)],0,Finish.Wood);
                    left=right;
                }
            }
            // The wool mat does not extend into the door swing or under the desk.
            Vector3 mat = V(.045f,.009f,.535f);
            Box(mat,V(1.88f,.012f,1.435f),"727D83",.004f,Finish.Cloth,V(0,-4,0));
            Vector3 OnMat(float x,float y,float z) => mat + Quaternion.Euler(0,-4,0) * V(x,y,z);
            for(int side=-1;side<=1;side+=2)
            {
                for(int i=0;i<5;i++)
                {
                    float size=i==2?.025f:.004f;
                    string color=i==2?"3F515B":"B7B3A9";
                    Box(OnMat(0,.0065f,side*(.565f+i*.027f)),V(1.872f,.001f,size),color,0,Finish.Cloth,V(0,-4,0));
                }
                for(int j=0;j<90;j++)
                    Rod(OnMat(side*.936f,.006f,-.70f+j*.0156f),OnMat(side*(.964f+.009f*Mathf.Sin(j)),.001f,-.695f+j*.0156f),.0029f,
                        "BAAC98",Finish.Cloth,5);
            }
            // Duvet-height nightstand. Its lamp remains a separate, usable RoomItem.
            Box(V(.345f,.327f,-1.797f),V(.457f,.593f,.466f),"7E5947",.008f,Finish.Wood);
            Box(V(.345f,.641f,-1.792f),V(.482f,.035f,.493f),"AC8160",.008f,Finish.Wood);
            for(int j=0;j<2;j++)
            {
                var p=V(.345f,.183f+.29f*j,-1.555f);
                Box(p,V(.421f,.269f,.024f),"B08460",.006f,Finish.Wood);
                Rod(p+V(-.042f,.069f,.032f),p+V(.042f,.069f,.032f),.007f,"504842",Finish.Metal,8);
            }
            // Power, charger cable and paperback stack.
            foreach (float x in new[]{-.14f,1.536f})
            {
                Box(V(x,.36f,-2.148f),V(.186f,.092f,.02f),"EEE9DD",.005f);
                foreach (int k in new[]{-1,1})
                for(int pin=-1;pin<=1;pin+=2)
                    Box(V(x+.042f*k+.011f*pin,.364f,-2.137f),V(.005f,.016f,.002f),"585868");
            }
            Box(V(-.085f,.35f,-2.111f),V(.048f,.043f,.056f),"414152",.006f);
            Cord(V(-.082f,.34f,-2.09f),V(.02f,-.15f,-2.03f),V(.34f,.26f,-2.10f),V(.356f,.695f,-1.927f));
            for(int i=0;i<2;i++)
            {
                var p=V(.204f,.672f+.027f*i,-1.694f);
                Box(p,V(.131f,.026f,.17f),i==0?"49536F":"B65B4D",.003f,Finish.Paper,V(0,9,0));
                Box(p+V(-.004f,0,.002f),V(.123f,.020f,.17f),"ECDCC6",0,Finish.Paper,V(0,9,0));
            }

            // Compact wall AC, rail, drain pipe and vent louvers.
            Box(V(1.836f,2.264f,-1.22f),V(.232f,.31f,.914f),"D6D7D3",.036f);
            Box(V(1.715f,2.29f,-1.22f),V(.044f,.21f,.887f),"ECECE2",.018f);
            Box(V(1.73f,2.151f,-1.22f),V(.034f,.047f,.772f),"555D65",.005f);
            for(int j=0;j<3;j++)
                Box(V(1.702f,2.129f+.018f*j,-1.22f),V(.034f,.004f,.769f),"B9BFBE",0,Finish.Metal,V(0,0,19));
            Box(V(1.69f,2.21f,-1.483f),V(.004f,.006f,.02f),"99CFB6",0,Finish.Glow);
            Rod(V(1.93f,2.22f,-1.636f),V(1.93f,2.22f,-2.16f),.027f,"D0CFC7");
            Rod(V(0,2.617f,.09f),V(0,2.67f,.09f),.31f,"908979",Finish.Metal,48);
            Rod(V(0,2.57f,.09f),V(0,2.618f,.09f),.29f,"F6EAD8",Finish.Plain,48);
            SmallThings();
            Bass();
            RooftopPrint();
        }

        void Cord(Vector3 a, Vector3 b, Vector3 c, Vector3 d, float radius=.004f)
        {
            Vector3 last = a;
            for (int j=1;j<=22;j++)
            {
                float t=j/22f, s=1-t;
                var p=s*s*s*a+3*s*s*t*b+3*s*t*t*c+t*t*t*d;
                Rod(last,p,radius,"2D2B37",Finish.Plain,6);
                last=p;
            }
        }

        void SmallThings()
        {
            // Slippers point different ways, one partially tucked under the edge of the bed.
            for(int i=0;i<2;i++)
            {
                var p=V(.477f-.138f*i,.029f,-.675f+.082f*i);
                var rot=V(0,13-19*i,0);
                Ellipsoid(p,V(.11f,.031f,.26f),"4B4045",Finish.Cloth,rot);
                Ellipsoid(p+V(0,.022f,-.033f),V(.111f,.069f,.17f),"BAA292",Finish.Cloth,rot);
                Ellipsoid(p+V(0,.022f,.011f),V(.093f,.042f,.096f),"716675",Finish.Cloth,rot);
            }
            // A cushion pulled aside for the visitor.
            Box(V(.742f,.058f,1.109f),V(.474f,.078f,.479f),"485467",.035f,Finish.Cloth,V(0,14,0));
            Ellipsoid(V(.742f,.089f,1.109f),V(.475f,.077f,.47f),"637387",Finish.Cloth,V(0,14,0),30);
            // Light switches and little thermostat on the entrance side.
            Box(V(-1.947f,1.26f,1.856f),V(.031f,.173f,.115f),Milk,.006f);
            for (int i=0;i<3;i++) Box(V(-1.93f,1.21f+.05f*i,1.856f),V(.019f,.04f,.089f),"CFD1C8",.004f);
            // Rolling suitcase tucked under the desk.
            Box(V(-1.688f,.271f,-.567f),V(.278f,.52f,.358f),"465264",.045f,Finish.Metal);
            for (int j=0;j<7;j++)
                Box(V(-1.547f,.26f,-.685f+.041f*j),V(.012f,.386f,.016f),"36415A",.005f,Finish.Metal);
        }

        // A two-ink rooftop gig print and the leftover ticket, taped to the bed wall.
        void RooftopPrint()
        {
            // Coordinates on the paper, left to right as seen from the bed.
            Vector3 OnWall(float u, float h, float layer) => V(1.95f-.001f*layer,1.49f+h,-.994f-u);
            void Ink(float x,float y,float w,float h,float layer,string tint) =>
                Box(OnWall(x,y,layer),V(.0006f,h,w),tint,0,Finish.Paper);
            const string indigo="222744", vermilion="DD5344", paper="F0D9B2";
            Ink(0,0,.736f,.88f,0,paper);
            Ink(0,.031f,.673f,.74f,1,indigo);
            Ink(0,.11f,.635f,.533f,2,vermilion);
            Rod(OnWall(-.089f,.134f,2.5f),OnWall(-.089f,.134f,3),.177f,paper,Finish.Paper,54);
            for(int j=0;j<15;j++)
            {
                float x = -.294f+j*.042f;
                float height = .104f + Mathf.Abs(.133f*Mathf.Sin(5.6f*j));
                Ink(x,-.165f+height/2,.043f,height,4,indigo);
                for(int k=0;k<4;k++)
                    if ((j+2*k)%5<2) Ink(x,-.14f+k*.021f,.014f,.008f,5,paper);
            }
            Ink(.196f,.104f,.012f,.34f,6,indigo);
            for(int j=0;j<2;j++)
            {
                Ink(.196f,.221f-.067f*j,.156f,.009f,7,indigo);
                for(int k=0;k<2;k++)
                {
                    Vector3 Wire(float v) => OnWall(.26f-.571f*v,.225f-.067f*j-.024f*k-.258f*v*(1-v),8);
                    for(int n=0;n<14;n++) Rod(Wire(n/14f),Wire((n+1)/14f),.0024f,indigo,Finish.Paper,6);
                }
            }
            for(int j=0;j<44;j++)
            {
                float h=.016f+.082f*Mathf.Abs(Mathf.Sin(j*.328f)*Mathf.Cos(j*1.47f));
                Ink(-.291f+j*.0135f,-.244f,.008f,h,6,j<25?paper:vermilion);
            }
            Ink(-.226f,-.386f,.20f,.016f,5,indigo);
            for(int k=0;k<12;k++) Ink(.136f+.016f*k,-.388f,k%3==0?.011f:.005f,.038f,5,indigo);
            foreach(int side in new[]{-1,1})
                Box(OnWall(.301f*side,.406f,10),V(.002f,.041f,.144f),"CCB88F",0,Finish.Paper,V(-26*side,0,0));
            Ink(-.47f,-.162f,.15f,.312f,1,"F5D8B3");
            Ink(-.47f,-.095f,.128f,.123f,2,"516286");
            Ink(-.47f,-.207f,.111f,.025f,2,indigo);
            for(int k=0;k<9;k++) Ink(-.522f+.013f*k,-.27f,.007f,.041f,2,vermilion);
            Box(OnWall(-.47f,-.016f,5),V(.002f,.038f,.08f),"B59F76",0,Finish.Paper,V(-11,0,0));
        }

        // An original offset-waist instrument, resting on a stand beside the window.
        void Bass()
        {
            var origin = V(-.711f,.676f,-1.739f);
            var rotation = Quaternion.Euler(-8,15,-8);
            Vector3 At(float x,float y,float z) => origin+rotation*V(x,y,z);
            const string body="862739", chrome="A6A7AB", pickguard="EBDBBE", neck="493237";
            var profile = new Vector2[]
            {
                new(0,-.57f), new(.086f,-.56f), new(.151f,-.515f), new(.168f,-.441f),
                new(.152f,-.373f), new(.113f,-.293f), new(.126f,-.238f),new(.131f,-.163f),
                new(.098f,-.135f),new(.078f,-.182f),new(.025f,-.22f),new(-.071f,-.193f),
                new(-.096f,-.081f),new(-.138f,-.10f),new(-.161f,-.181f),new(-.136f,-.242f),
                new(-.121f,-.292f),new(-.168f,-.376f),new(-.184f,-.464f),new(-.164f,-.528f),
                new(-.108f,-.565f)
            };
            Vector3 Rim(float u)
            {
                float t=u*profile.Length;
                int k=Mathf.FloorToInt(t);
                Vector2 P(int n)=>profile[(n+profile.Length)%profile.Length];
                float h=t-k;
                Vector2 p=.5f*(2*P(k)+(P(k+1)-P(k-1))*h+
                    (2*P(k-1)-5*P(k)+4*P(k+1)-P(k+2))*h*h+
                    (-P(k-1)+3*P(k)-3*P(k+1)+P(k+2))*h*h*h);
                return At(p.x,p.y,0);
            }
            var normal=rotation*Vector3.forward;
            Grid(105,4,(u,v)=>Vector3.Lerp(At(0,-.34f,0),Rim(u),v)+normal*.027f,body,Finish.Metal,true);
            Grid(105,1,(u,v)=>Rim(u)+normal*(v-.5f)*.054f,body,Finish.Metal);
            Grid(105,2,(u,v)=>Vector3.Lerp(At(0,-.34f,0),Rim(u),v)-normal*.027f,body);
            Box(At(0,.084f,.009f),V(.059f,.735f,.037f),"B87C47",.009f,Finish.Wood,rotation.eulerAngles);
            Box(At(0,.09f,.029f),V(.057f,.715f,.008f),neck,.002f,Finish.Wood,rotation.eulerAngles);
            Box(At(-.009f,.486f,.013f),V(.072f,.149f,.034f),"C98253",.013f,Finish.Wood,rotation.eulerAngles);
            Ellipsoid(At(.024f,-.315f,.029f),V(.153f,.225f,.015f),pickguard,Finish.Plain,rotation.eulerAngles,24);
            for (int i=0;i<21;i++)
            {
                float y=.425f-.89f*(1-Mathf.Pow(2f,-i/12f));
                Rod(At(-.028f,y,.034f),At(.028f,y,.034f),.0017f,chrome,Finish.Metal,6);
                if(i==3 || i==5 || i==7 || i==9 || i==12 || i==15 || i==17 || i==19)
                    Ellipsoid(At(0,y+.011f,.035f),V(.006f,.006f,.002f),Milk,segments:8);
            }
            foreach(float y in new[]{-.285f,-.351f,-.44f})
                Box(At(0,y,.041f),V(.088f,.021f,.012f),y<-.40f?chrome:"212332",.003f,Finish.Metal,rotation.eulerAngles);
            for(int i=0;i<4;i++)
            {
                float x=(i-1.5f)*.011f;
                Rod(At(x,-.448f,.052f),At(x,.431f,.039f),.00093f,chrome,Finish.Metal,6);
                Rod(At(-.038f,.438f+i*.033f,.016f),At(-.065f,.438f+i*.033f,.016f),.0036f,chrome,Finish.Metal,6);
                Ellipsoid(At(-.068f,.438f+i*.033f,.016f),V(.018f,.025f,.011f),chrome,Finish.Metal,rotation.eulerAngles,8);
            }
            for(int i=0;i<3;i++) Rod(At(.075f+.016f*i,-.47f+.029f*i,.032f),
                At(.075f+.016f*i,-.47f+.029f*i,.043f),.013f,"D8BB7F",Finish.Metal);
            foreach(int s in new[]{-1,1})
            {
                Rod(V(-.711f,.39f,-1.87f),V(-.711f+.185f*s,.018f,-1.61f),.013f,"292931");
                Rod(V(-.711f,.39f,-1.87f),V(-.711f+.075f*s,.018f,-1.958f),.013f,"292931");
                Rod(At(.105f*s,-.57f,-.065f),At(.105f*s,-.57f,.085f),.015f,"272636");
            }
            Box(V(-1.128f,.176f,-1.912f),V(.353f,.33f,.217f),"343039",.018f,Finish.Plain);
            Box(V(-1.128f,.162f,-1.803f),V(.31f,.236f,.009f),"5A5452",0,Finish.Cloth);
            for(int j=0;j<26;j++)
                Box(V(-1.128f,.053f+j*.0086f,-1.797f),V(.303f,.002f,.002f),"37313B");
            for(int j=0;j<6;j++)
                Rod(V(-1.242f+.035f*j,.307f,-1.811f),V(-1.242f+.035f*j,.307f,-1.792f),.008f,Milk,Finish.Metal);
            Cord(V(-1.128f,.13f,-1.909f),V(-.54f,-.036f,-1.6f),V(-.411f,.061f,-1.8f),V(-.18f,.37f,-2.144f));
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
            Vector3 pot=V(.595f,.005f,-.11f);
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
