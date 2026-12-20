Shader "Yining/Bedroom"
{
    Properties
    {
        [HideInInspector] _BaseMap("Base Map", 2D) = "white" {}
        [HideInInspector] _BaseColor("Base Color", Color) = (1,1,1,1)
        [HideInInspector] _Cull("Cull", Float) = 2
        [HideInInspector] _Cutoff("Cutoff", Range(0,1)) = 0.5
    }
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" "RenderType"="Opaque" "Queue"="Geometry" }
        Pass
        {
            Name "Bedroom"
            Tags { "LightMode"="UniversalForwardOnly" }
            HLSLPROGRAM
            #pragma target 3.5
            #pragma vertex Vertex
            #pragma fragment Fragment
            #pragma multi_compile_instancing
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE _MAIN_LIGHT_SHADOWS_SCREEN
            #pragma multi_compile_fragment _ _SHADOWS_SOFT
            #pragma multi_compile_fragment _ _SCREEN_SPACE_OCCLUSION
            #pragma multi_compile _ _ADDITIONAL_LIGHTS
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.core/ShaderLibrary/Color.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                half4 color : COLOR;
                float2 uv : TEXCOORD0;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 positionWS : TEXCOORD0;
                half3 normalWS : TEXCOORD1;
                half4 tint : TEXCOORD2;
                UNITY_VERTEX_OUTPUT_STEREO
            };
            Varyings Vertex(Attributes input)
            {
                Varyings o;
                UNITY_SETUP_INSTANCE_ID(input);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.positionWS = TransformObjectToWorld(input.positionOS.xyz);
                o.positionCS = TransformWorldToHClip(o.positionWS);
                o.normalWS = TransformObjectToWorldNormal(input.normalOS);
                o.tint = half4(SRGBToLinear(input.color.rgb), input.uv.x);
                return o;
            }

            float Hash(float2 p)
            {
                float3 v = frac(p.xyx * float3(.1031, .1030, .0973));
                v += dot(v, v.yzx + 33.33);
                return frac((v.x + v.y) * v.z);
            }
            float Noise(float2 p)
            {
                float2 a = floor(p), f = frac(p);
                f = f*f*(3-2*f);
                return lerp(lerp(Hash(a), Hash(a+float2(1,0)), f.x),
                            lerp(Hash(a+float2(0,1)), Hash(a+1), f.x), f.y);
            }

            // The window opening and the muntin divide the warm late-afternoon light.
            float4 _YiningFeetXZ;

            half WindowLight(float3 p)
            {
                float2 uv = p.xy + float2(.32,.55)*(p.z + 2.16);
                float2 bd = min(uv - float2(-.575,1.136),float2(1.09,2.426) - uv);
                float penumbra = .018 + .016 * max(0,p.z+2.16);
                float mullion = smoothstep(.018,.027+penumbra,abs(uv.x-.261));
                return smoothstep(-penumbra,penumbra,min(bd.x,bd.y)) * (.13+.87*mullion);
            }

            float Contact(float2 p, float2 center, float2 halfSize)
            {
                float2 d = abs(p-center)-halfSize;
                return smoothstep(-.06,.21,max(d.x,d.y));
            }

            half4 Fragment(Varyings i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                float3 p = i.positionWS;
                half3 n = normalize(i.normalWS);
                half finish = round(i.tint.w);
                half3 c = i.tint.rgb;
                if (finish == 4) return half4(c,1);
                float2 uv = abs(n.y) > .63 ? p.xz : (abs(n.x) > .65 ? p.zy : p.xy);
                float lod = saturate(1.0 - 145.0*length(fwidth(uv)));
                if (finish == 1)
                {
                    float2 grain = float2(uv.x * 2.8, uv.y * 65);
                    grain.y += Noise(uv*3.0)*2.3 + .85*sin(uv.x*3.5);
                    c *= .86 + .23 * Noise(grain) + .09 * (Noise(4*grain)-.5)*lod + .068 * Noise(grain * .27);
                }
                if (finish == 2)
                {
                    float fibre = Noise(uv*140) - .5;
                    c *= 1 + .075*fibre + .045*(sin(uv.x*1550.0) + sin(uv.y*1350.0))*lod;
                }
                if (finish == 6)
                    c *= .974 + .033*Noise(uv*6.0) + .025*Noise(uv*96.0);

                Light key = GetMainLight(TransformWorldToShadowCoord(p));
                half ao = 1;
                #if defined(_SCREEN_SPACE_OCCLUSION)
                    ao = GetScreenSpaceAmbientOcclusion(GetNormalizedScreenSpaceUV(i.positionCS)).indirectAmbientOcclusion;
                #endif
                half3 sky = lerp(half3(.135,.132,.21),half3(.31,.385,.595),saturate(.5+.5*n.y));
                half angle = dot(n,key.direction);
                half band = .085 * smoothstep(-.16,-.09,angle) + .21 * smoothstep(.43,.51,angle);
                half3 light = sky + band*key.color*key.shadowAttenuation;
                half sunset = saturate(dot(n,normalize(half3(.32,.55,-1)))) * WindowLight(p);
                light += half3(2.36,1.315,.63) * sunset;
                light += half3(.37,.152,.081)*saturate((p.x+.9)*.43)*saturate((1.65-p.z)*.36);
                #if defined(_ADDITIONAL_LIGHTS)
                    uint lights = GetAdditionalLightsCount();
                    for (uint idx=0; idx<lights; idx++)
                    {
                        Light l = GetAdditionalLight(idx, p);
                        light += l.color * min(l.distanceAttenuation, 6.0) * saturate(dot(n,l.direction));
                    }
                #endif
                float3 v = SafeNormalize(GetWorldSpaceViewDir(p));
                float3 h = SafeNormalize(key.direction+v);
                float gloss = (finish == 5) ? .44 : (finish == 0 ? .066 : .014);
                // Low-angle light catches the edges of fabric and furniture.
                float edgeLight = (1-smoothstep(.02,.28,saturate(dot(v,n)))) * saturate(n.y+.12);
                light += half3(.51,.285,.162) * edgeLight;
                half3 shaded = c * light + gloss * pow(saturate(dot(n,h)),32) * key.color;
                // Soft contact falloff where the floor meets the joinery and the walls.
                float edge = min(1.96-abs(p.x), min(2.36-p.z,p.z+2.16));
                float shadow = .75 + .25 * smoothstep(0,.24, max(p.y,edge));
                if (p.y < .12)
                {
                    float contact = Contact(p.xz,float2(1.28,-1.09),float2(.597,1.06));
                    contact *= Contact(p.xz,float2(-1.55,-.57),float2(.38,.69));
                    contact *= Contact(p.xz,float2(.345,-1.79),float2(.232,.247));
                    contact *= smoothstep(.45,1.23,length((p.xz-float2(.135,.4))*float2(2,3)));
                    shadow *= lerp(.44,1,saturate(contact + p.y*5.0));
                    if (dot(_YiningFeetXZ,_YiningFeetXZ) > 0)
                    {
                        float2 a = p.xz-_YiningFeetXZ.xy, b = p.xz-_YiningFeetXZ.zw;
                        float2 middle = .5*(a+b);
                        float feet = min(dot(a,a),dot(b,b));
                        float body = dot(middle,middle);
                        shadow *= .47+.28*smoothstep(0,.018,feet)+.25*smoothstep(.01,.16,body);
                    }
                }
                return half4(shaded * shadow * ao, 1);
            }
            ENDHLSL
        }
        UsePass "Universal Render Pipeline/Lit/ShadowCaster"
        UsePass "Universal Render Pipeline/Lit/DepthOnly"
        UsePass "Universal Render Pipeline/Lit/DepthNormals"
    }
}
