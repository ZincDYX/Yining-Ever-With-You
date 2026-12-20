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
                var foot = V(1.11f*x,-.397f,1.11f*z);
                Taper(foot,V(x,-.03f,z),.019f,.031f,"846049",Finish.Wood);
                Rod(foot,foot+Vector3.up*.012f,.020f,"493C39");
            }
            var p=V(-.165f,.004f,-.146f);
            Box(p,V(.145f,.007f,.071f),"262839",.003f,Finish.Metal,V(0,-17,0));
            Box(p+V(0,.0042f,0),V(.136f,.002f,.062f),"393C4B",.001f,Finish.Metal,V(0,-17,0));
            // Two wrapped sweets on the tray.
            for (int j=0;j<2;j++)
            {
                var q=V(.028f+.064f*j,.016f,.152f+.018f*j);
                Ellipsoid(q,V(.04f,.027f,.04f),j==1?"DAA071":"B44F43",Finish.Plain,segments:12);
                foreach(int sign in new[]{-1,1})
                    Taper(q+V(0,0,.018f*sign),q+V(0,0,.032f*sign),.004f,.014f,"DAB480",Finish.Paper,6);
            }
        }

        void Porcelain(string glaze)
        {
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
            Taper(V(0,.004f,0),V(0,.017f,0),.083f,.096f,"F4DCB4",Finish.Plain,48);
            Taper(V(0,.017f,0),V(0,.018f,0),.096f,.09f,glaze,Finish.Plain,48);
            for(int j=0;j<5;j++)
            {
                float a=72*j;
                Vector3 pos=V(0,.086f,.0672f)+Quaternion.Euler(0,0,a)*V(0,.009f,0);
                Ellipsoid(pos,V(.008f,.014f,.003f),Milk,Finish.Plain,V(0,0,a),10);
            }
            Ellipsoid(V(0,.086f,.068f),V(.008f,.008f,.005f),"F4C775",Finish.Metal);
        }

        void Binding(bool red)
        {
            for(int i=0;i<8;i++)
                Box(V(0,.014f+i*.005f,.1517f),V(.202f,.0007f,.001f),"C6A781",0,Finish.Paper);
            for(int s=-1;s<=1;s+=2)
            {
                Box(V(s*.091f,.0665f,0),V(.0017f,.0007f,.284f),"EDD299",0,Finish.Metal);
                Box(V(0,.0665f,s*.141f),V(.182f,.0007f,.0017f),"EDD299",0,Finish.Metal);
            }
            Box(V(.049f,.022f,.169f),V(.016f,.001f,.04f),red?"D6A13D":"AD4140",0,Finish.Cloth);
            for (int j=0;j<4;j++)
                Box(V(0,.067f,.053f+j*.01f),V(j==0?.123f:.078f,.001f,j==0?.005f:.002f),Milk,0,Finish.Paper);
            for (int i=0;i<7;i++)
            {
                float a=i*2*Mathf.PI/7;
                var q=V(.035f*Mathf.Cos(a),.069f,-.035f+.035f*Mathf.Sin(a));
                Rod(q,q+Vector3.up*.001f,.005f,Milk,Finish.Paper,8);
            }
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
