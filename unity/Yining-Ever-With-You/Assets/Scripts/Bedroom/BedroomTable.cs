using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        void OakTable()
        {
            // Compact oval floor table. Every leg meets the top inside its apron.
            Vector3 Ring(float u, float lift, float scale) =>
                V(.478f * Mathf.Cos(u*Mathf.PI*2)*scale,lift,.314f*Mathf.Sin(u*Mathf.PI*2)*scale);
            Grid(80, 3, (u,v)=>Ring(u,0,v*.982f),"B78857",Finish.Wood);
            Grid(80, 6, (u,v)=>Ring(u,-.019f+.019f*Mathf.Cos(Mathf.PI*v),
                .982f+.018f*Mathf.Sin(Mathf.PI*v)),"936344",Finish.Wood);
            Grid(80, 2, (u,v)=>Ring(u,-.038f,v*.982f),"865437",Finish.Wood,true);
            foreach (float x in new[]{-.292f,.292f})
            foreach (float z in new[]{-.151f,.151f})
            {
                var foot = V(1.11f*x,-.399f,1.11f*z);
                Taper(foot,V(x,-.03f,z),.019f,.031f,"846049",Finish.Wood);
                Rod(foot,foot+Vector3.up*.012f,.020f,"493C39");
            }
            var p=V(-.165f,.004f,-.146f);
            Box(p,V(.145f,.007f,.071f),"262839",.003f,Finish.Metal,V(0,-17,0));
            Box(p+V(0,.0042f,0),V(.136f,.002f,.062f),"393C4B",.001f,Finish.Metal,V(0,-17,0));
            // One wrapped sweet on the table, clear of the blue saucer.
            var q=V(.012f,.0135f,.157f);
            Ellipsoid(q,V(.04f,.027f,.04f),"B44F43",Finish.Plain,segments:12);
            foreach(int sign in new[]{-1,1})
                Taper(q+V(0,0,.018f*sign),q+V(0,0,.032f*sign),.004f,.012f,"DAB480",Finish.Paper,6);
        }

        void Porcelain(string glaze, string infusion, bool orangePeel = false)
        {
            // A turned lip around a recessed surface. The local coordinates travel with the cup.
            Vector3 Rim(float u, float y, float r) =>
                V(r*Mathf.Cos(2*Mathf.PI*u),y,r*Mathf.Sin(2*Mathf.PI*u));
            Grid(48, 10, (u,v) => Rim(u,.146f+.009f*Mathf.Sin(v*Mathf.PI),
                .063f-.0046f*Mathf.Cos(v*Mathf.PI)), "FFF3D7");
            int start = vertices.Count;
            Grid(48, 3, (u,v) => Rim(u,.148f+.0015f*v*v*v,.0593f*v), infusion, Finish.Liquid);
            for (int i = start; i < vertices.Count; i++)
                surface[i] = V((int)Finish.Liquid, vertices[i].x/.0593f, vertices[i].z/.0593f);

            // A curl of peel belongs to the black tea mesh, never to the table.
            if (orangePeel)
            {
                Vector3 Peel(float t, float edge)
                {
                    float a=.28f+3.9f*t;
                    float radius=.028f+.004f*edge+.007f*t;
                    return V(.006f+radius*Mathf.Cos(a), .150f+.0015f*Mathf.Sin(a*3f)+.002f*edge,
                             -.003f+radius*Mathf.Sin(a));
                }
                Grid(18,2,Peel,"E47B23",Finish.Plain);
                Grid(18,1,(u,v)=>Peel(u,.72f+.28f*v)+Vector3.up*.0004f,"FFDA86",Finish.Plain);
            }

            // Handles, gold rim, hand painted blossom and turned foot ring.
            for (int i=0;i<16;i++)
            {
                Vector3 Loop(int k)
                {
                    float a = Mathf.PI*(k/16f-.5f);
                    return V(.063f+.036f*Mathf.Cos(a),.086f+.037f*Mathf.Sin(a),0);
                }
                Rod(Loop(i),Loop(i+1),.0072f,glaze,Finish.Plain,10);
            }
            Taper(V(0,.016f,0),V(0,.03f,0),.062f,.068f,"FFF1D4",Finish.Plain,40);
            Rod(V(0,.128f,0),V(0,.13f,0),.0682f,"DABE85",Finish.Metal,48);
            // Only the foot belongs to the cup. The saucer stays on the oak table.
            Taper(V(0,.012f,0),V(0,.017f,0),.049f,.055f,"F4DCB4",Finish.Plain,48);
            for(int j=0;j<5;j++)
            {
                float a=72*j;
                Vector3 pos=V(0,.086f,.0672f)+Quaternion.Euler(0,0,a)*V(0,.009f,0);
                Ellipsoid(pos,V(.008f,.014f,.003f),Milk,Finish.Plain,V(0,0,a),10);
            }
            Ellipsoid(V(0,.086f,.068f),V(.008f,.008f,.005f),"F4C775",Finish.Metal);
        }

        void Binding(bool red, bool catTab = false)
        {
            for(int i=0;i<8;i++)
                Box(V(0,.014f+i*.005f,.1517f),V(.202f,.0007f,.001f),"C6A781",0,Finish.Paper);
            for(int s=-1;s<=1;s+=2)
            {
                Box(V(s*.091f,.0665f,0),V(.0017f,.0007f,.284f),"EDD299",0,Finish.Metal);
                Box(V(0,.0665f,s*.141f),V(.182f,.0007f,.0017f),"EDD299",0,Finish.Metal);
            }
            Box(V(.049f,.022f,.169f),V(.016f,.001f,.04f),red?"D6A13D":"AD4140",0,Finish.Cloth);
            if (catTab)
            {
                // A little paper cat clipped to the album ribbon.
                const string ink="4C4851";
                var tag=V(.049f,.023f,.181f);
                Ellipsoid(tag,V(.028f,.002f,.023f),ink,Finish.Paper,segments:12);
                foreach(int sign in new[]{-1,1})
                {
                    Box(tag+V(.009f*sign,0,-.009f),V(.009f,.0016f,.009f),ink,0,Finish.Paper,V(0,45,0));
                    Ellipsoid(tag+V(.005f*sign,.0011f,0),V(.003f,.001f,.003f),"FFDC8A",Finish.Paper,segments:8);
                }
            }
            Print(red ? Page.Novel : Page.Album, V(0,.071f,0), Vector3.left*.181f,Vector3.back*.28f);
        }

        void Lampshade()
        {
            for(int i=0;i<52;i++)
            {
                float a=2*Mathf.PI*i/52;
                var d=V(Mathf.Cos(a),0,Mathf.Sin(a));
                Rod(d*.143f+Vector3.up*.304f,d*.143f+Vector3.up*.506f,.0023f,"FAD4A3",Finish.Cloth,5);
            }
            Rod(V(0,.506f,0),V(0,.512f,0),.144f,"E1AD6F",Finish.Metal,52);
            Taper(V(0,.038f,0),V(0,.086f,0),.047f,.024f,"E2BB7B",Finish.Metal,24);
            Rod(V(-.046f,.291f,.025f),V(-.046f,.203f,.025f),.0019f,Brass,Finish.Metal);
            Ellipsoid(V(-.046f,.195f,.025f),V(.013f,.02f,.013f),Brass,Finish.Metal);
        }
    }
}
