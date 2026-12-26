Shader "Yining/Bedroom"
{
    Properties
    {
        _WindowWarmth("Late afternoon bounce", Range(0,1.5)) = 1.0
        _Campus("Evening skyline", 2D) = "white" {}
        _Prints("Printed matter", 2D) = "white" {}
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

            TEXTURE2D(_Campus); SAMPLER(sampler_Campus);
            TEXTURE2D(_Prints); SAMPLER(sampler_Prints);

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                half4 color : COLOR;
                float3 uv : TEXCOORD0;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 positionWS : TEXCOORD0;
                half3 normalWS : TEXCOORD1;
                half4 tint : TEXCOORD2;
                float2 artwork : TEXCOORD3;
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
                o.artwork = input.uv.yz;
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

            // Continue the sky outside the photograph instead of stretching
            // a single texel row when the player looks up from the sill.
            half3 Campus(float2 uv)
            {
                float2 photo = float2(abs(frac(uv.x*.5+.5)*2-1), saturate(uv.y));
                half3 image = SAMPLE_TEXTURE2D(_Campus, sampler_Campus, photo).rgb * 1.17;
                float2 p = uv * float2(6,9);
                half cloud = .6*Noise(p) + .27*Noise(p*2.2) + .13*Noise(p*5.1);
                half3 sky = lerp(half3(.062,.155,.54),half3(.026,.068,.29),
                                 smoothstep(.82,1.86,uv.y));
                sky += half3(.45,.21,.14) * smoothstep(.54,.83,cloud)
                       * (1-smoothstep(.86,1.58,uv.y));
                half3 leaves = lerp(half3(.012,.018,.029),half3(.055,.069,.061),Noise(p*8));
                image = lerp(leaves,image,smoothstep(.0,.095,uv.y));
                return lerp(image,sky,smoothstep(.79,.995,uv.y));
            }

            // The window opening and the muntin divide the warm late-afternoon light.
            float4 _YiningFeetXZ;
            float4 _YiningTeasXZ, _YiningWaterAlbumXZ;
            float _WindowWarmth;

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
                if (finish == 8)
                {
                    return half4(Campus(i.artwork),1);
                }
                if (finish == 7) c = SAMPLE_TEXTURE2D(_Prints, sampler_Prints, i.artwork).rgb;
                if (finish == 4) return half4(c,1);
                float2 uv = abs(n.y) > .63 ? p.xz : (abs(n.x) > .65 ? p.zy : p.xy);
                float lod = saturate(1.0 - 145.0*length(fwidth(uv)));
                if (finish == 1)
                {
                    float2 grain = float2(uv.x * 3.9, uv.y * 80);
                    // Two scales of grain, broad areas of stain and occasional whorls.
                    grain.x += Noise(uv*2.4);
                    float wood = Noise(uv*float2(1.2,10));
                    c = lerp(c*half3(.78,.68,.69),c*half3(1.11,1.1,1.04),wood);
                    grain.y += Noise(uv*3.0)*2.3 + .85*sin(uv.x*3.5);
                    c *= .86 + .23 * Noise(grain) + .09 * (Noise(4*grain)-.5)*lod + .068 * Noise(grain * .27);
                }
                if (finish == 2)
                {
                    float fibre = (Noise(uv*140) - .5) * lod;
                    c *= .96 + .12*(Noise(uv*8)-.5) + .14*fibre + .035*(sin(uv.x*1550.0) + sin(uv.y*1350.0))*lod*lod;
                }
                if (finish == 6)
                    c *= .93 + .072*Noise(uv*3.5) + .042*Noise(uv*96.0);

                Light key = GetMainLight(TransformWorldToShadowCoord(p));
                half ao = 1;
                #if defined(_SCREEN_SPACE_OCCLUSION)
                    ao = GetScreenSpaceAmbientOcclusion(GetNormalizedScreenSpaceUV(i.positionCS)).indirectAmbientOcclusion;
                #endif
                half3 sky = lerp(half3(.094,.082,.145),half3(.266,.32,.538),saturate(.5+.5*n.y));
                half angle = dot(n,key.direction);
                half band = .085 * smoothstep(-.16,-.09,angle) + .21 * smoothstep(.43,.51,angle);
                half3 light = sky + band*key.color*key.shadowAttenuation;
                half sunset = saturate(dot(n,normalize(half3(.32,.55,-1)))) * WindowLight(p);
                light += half3(2.89,1.52,.685) * sunset;
                light += half3(.29,.132,.09)*saturate((p.x+.9)*.43)*saturate((1.65-p.z)*.36);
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
                if (finish == 9)
                {
                    // Inner wall shadow, a bright meniscus and the split reflection of the window.
                    float2 t = i.artwork;
                    float r = length(t);
                    float2 reflection = t + .23*v.xz;
                    float strip = abs(reflection.y + .31*reflection.x + .26);
                    float sheen = (1-smoothstep(.10,.15,strip)) * smoothstep(.05,.1,abs(reflection.x));
                    float lip = smoothstep(.86,.96,r) * saturate(.4 + t.x - t.y);
                    shaded = c * (.38 + .57*smoothstep(-.6,.7,t.y) + .24*r);
                    shaded *= 1-.54*smoothstep(.79,1,r);
                    shaded += half3(1,.82,.59) * (.55*lip + sheen*(1-smoothstep(.55,.85,r))*.38);
                }
                // Window bounce on the reveal and the folded cotton, with a cool falloff
                // up toward the ceiling. Thin vertical streaks are the curtain's shadow.
                float dusk = saturate((p.z+2.16)*.23);
                float distanceToPane = length((p.xy-float2(.26,1.77))*float2(.76,1));
                float spill = exp2(-2*abs(p.z+2.16) - 1.4*distanceToPane);
                // Warm reflected light remains local; the blue twilight stays visible in the room.
                shaded += (c+.045)*half3(1.045,.52,.248)*spill*_WindowWarmth;
                shaded *= lerp(half3(1,.98,.97),half3(.58,.68,.89),dusk*.68);
                if (finish == 6)
                {
                    float corner = min(1.961-abs(p.x),min(2.361-p.z,p.z+2.161));
                    float side = abs(n.x)>.8 ? min(2.36-p.z,p.z+2.16) : 1.96-abs(p.x);
                    float seam = min(side, min(2.67-p.y,p.y));
                    if (abs(n.y)>.8) seam=corner;
                    shaded *= .54+.46*smoothstep(-.03,.39,seam);
                    shaded *= 1-.23*smoothstep(1.27,2.63,p.y);
                }
                // Soft contact falloff where the floor meets the joinery and the walls.
                float edge = min(1.96-abs(p.x), min(2.36-p.z,p.z+2.16));
                float shadow = .75 + .25 * smoothstep(0,.24, max(p.y,edge));
                if (p.y < .12)
                {
                    float contact = Contact(p.xz,float2(1.28,-1.09),float2(.597,1.06));
                    contact *= Contact(p.xz,float2(-1.55,-.57),float2(.38,.69));
                    contact *= Contact(p.xz,float2(.345,-1.79),float2(.232,.247));
                    // Centre and 11-degree rotation follow the tea table in YiningDemo.
                    float2 r = p.xz-float2(.27,.535);
                    float2 q = float2(dot(r,float2(.981627,.190809)),dot(r,float2(-.190809,.981627)));
                    contact *= smoothstep(.45,1.30,length(q/float2(.478,.314)));
                    contact *= .48+.52*Contact(p.xz,float2(-1.0,-.63),float2(.198,.20));
                    contact *= Contact(p.xz,float2(-1.75,-1.788),float2(.176,.34));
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
                // Localized contact for small furnishings that vanish in low-resolution shadows.
                if (p.y>.411 && p.y<.415 && n.y>.92 && finish==1 &&
                    _YiningTeasXZ.w!=0)
                {
                    float d = min(distance(p.xz,_YiningTeasXZ.xy),distance(p.xz,_YiningTeasXZ.zw));
                    d = min(d,distance(p.xz,_YiningWaterAlbumXZ.xy));
                    shadow *= .48+.52*smoothstep(.043,.093,d);
                    float2 albumEdge = abs(p.xz-_YiningWaterAlbumXZ.zw)-float2(.09,.133);
                    shadow *= .62+.38*smoothstep(-.012,.032,max(albumEdge.x,albumEdge.y));
                }
                if(p.y>.44 && p.y<.68 && p.z<-.4 && p.x>.65)
                {
                    float shade = distance(p.xz,float2(1.26,-1.563));
                    shadow *= .52+.48*smoothstep(.04,.38,shade);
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
