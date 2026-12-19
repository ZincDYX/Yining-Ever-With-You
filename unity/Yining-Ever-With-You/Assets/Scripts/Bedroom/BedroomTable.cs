using UnityEngine;

namespace Yining
{
    internal sealed partial class BedroomGeometry
    {
        void OakTable()
        {
            Box(V(0,-.035f,0),V(1.91f,.068f,.65f),"C2885B",.031f,Finish.Wood);
            Box(V(0,-.093f,0),V(1.735f,.08f,.492f),"935A40",.013f,Finish.Wood);
            foreach (float x in new[]{-.82f,.82f})
            foreach (float z in new[]{-.22f,.22f})
            {
                var a = V(x,-.835f,z);
                Taper(a,a+V(0,.76f,0),.029f,.047f,"9F6441",Finish.Wood);
                Taper(a,a+V(0,.067f,0),.031f,.032f,Brass,Finish.Metal);
            }
            Box(V(-.013f,.002f,0),V(1.772f,.007f,.434f),"E6C39E",.003f,Finish.Cloth);
            for (int side=-1;side<=1;side+=2)
            {
                for (int i=0;i<3;i++)
                   Box(V(-.013f,.0056f,side*(.189f+i*.009f)),V(1.763f,.0005f,i==1?.005f:.002f),
                       i==1?"B46F53":"FFF1DC",0,Finish.Cloth);
                for(int j=0;j<38;j++)
                {
                    var p=V(side*.885f-.013f,.003f,-.208f+j*.011f);
                    Rod(p,p+V(side*.023f,0,.001f),.0026f,Milk,Finish.Cloth,6);
                }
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
