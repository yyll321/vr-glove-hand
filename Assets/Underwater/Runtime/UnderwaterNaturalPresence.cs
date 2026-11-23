using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace UnderwaterBaseline
{
    // Event-coherent visual/audio augmentation. No camera offsets or input remapping.
    [DefaultExecutionOrder(310)]
    public sealed class UnderwaterNaturalPresence : MonoBehaviour
    {
        public bool enhanced=true;
        public bool contactAudio=true, focusLighting=true;
        public float siltGain=1;
        public int SandEvents {get;private set;}
        public int ImpactEvents {get;private set;}
        public int EmittedSilt {get;private set;}
        public int AudioEvents {get;private set;}
        public int LiveSilt=>silt?silt.particleCount:0;
        public float TotalDisplacedVolume {get;private set;}
        public bool FocusActive=>focus && focus.enabled;
        public UnderwaterGraspTask ActiveTask {get;private set;}
        UnderwaterPresence presence;
        UnderwaterInteraction interaction;
        UnderwaterMotor motor;
        UnderwaterGraspTask[] tasks;
        UnderwaterDeformableSand[] sands;
        readonly List<Action<Vector3,float>> handlers=new List<Action<Vector3,float>>();
        readonly List<UnderwaterNaturalImpact> relays=new List<UnderwaterNaturalImpact>();
        readonly ParticleSystem.Particle[] particles=new ParticleSystem.Particle[384];
        readonly AudioSource[] sources=new AudioSource[4];
        ParticleSystem silt;Material material;Light focus;AudioClip scrape,impact,loopLowClip,loopGrainClip;
        AudioSource loopLow,loopGrain,loopLoad;
        float sharedGrainBudget;
        public float SharedAudioDrive {get;private set;}
        public float SharedLoadDrive {get;private set;}
        [Range(.1f,2)]public float contactAudioCalibrationGain=1;
        public bool AudioCalibrating=>Time.realtimeSinceStartupAsDouble<audioCalibrationUntil;
        public float SharedAudioPeak {get;private set;}
        double audioCalibrationUntil;
        double audioCalibrationStarts;
        Vector3 audioCalibrationPosition;
        readonly float[] audioMeter=new float[256];
        float nextAudio,nextParticleUpdate;
        int audioIndex;
        UnityEngine.Random.State randomState;
        static bool hooked;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetHook(){SceneManager.sceneLoaded-=Loaded;hooked=false;}
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Bootstrap()
        {
            if(!hooked){SceneManager.sceneLoaded+=Loaded;hooked=true;}
            Install();
        }
        static void Loaded(Scene scene,LoadSceneMode mode){Install();}
        static void Install()
        {
            if(FindObjectOfType<UnderwaterNaturalPresence>() || !FindObjectOfType<UnderwaterPresence>() || !FindObjectOfType<UnderwaterGraspTask>())return;
            new GameObject("Natural underwater contact - sand, silt and work light").AddComponent<UnderwaterNaturalPresence>();
        }
        void Start()
        {
            presence=FindObjectOfType<UnderwaterPresence>();interaction=FindObjectOfType<UnderwaterInteraction>();motor=FindObjectOfType<UnderwaterMotor>();
            tasks=FindObjectsOfType<UnderwaterGraspTask>();sands=FindObjectsOfType<UnderwaterDeformableSand>();
            foreach(var sand in sands)
            {
                var local=sand;
                Action<Vector3,float> handler=(point,volume)=>SandDisplaced(local,point,volume);
                handlers.Add(handler);sand.Displaced+=handler;
            }
            foreach(var target in FindObjectsOfType<UnderwaterGraspTarget>())
            {
                var relay=target.gameObject.AddComponent<UnderwaterNaturalImpact>();relay.owner=this;relays.Add(relay);
            }
            CreateSilt();CreateAudio();
            var lamp=new GameObject("Wrist work lamp - natural task illumination");lamp.transform.SetParent(transform);
            focus=lamp.AddComponent<Light>();focus.type=LightType.Spot;focus.color=new Color(.83f,.91f,1);
            focus.intensity=2.8f;focus.range=2.1f;focus.spotAngle=68;focus.innerSpotAngle=36;
            focus.shadows=LightShadows.Soft;focus.shadowBias=.025f;focus.shadowNormalBias=.015f;focus.enabled=false;
        }
        public void SetEnhanced(bool value)
        {
            enhanced=value;
            if(!value){StopLoopAudio();if(silt)silt.Clear();foreach(var source in sources)if(source)source.Stop();if(focus)focus.enabled=false;}
        }
        public void ClearSilt(){if(silt)silt.Clear();}
        bool InActiveArea(bool seabed)=>motor && motor.InSeabed==seabed;
        void SandDisplaced(UnderwaterDeformableSand sand,Vector3 point,float volume)
        {
            if(!enhanced || !sand.bench || !sand.bench.task || !InActiveArea(sand.bench.task.arm.SeabedArea))return;
            SandEvents++;TotalDisplacedVolume+=volume;
            if(UnderwaterActionPerceptionLoop.OwnsFeedback)return;
            float amount=(1-Mathf.Exp(-volume/.00008f))*siltGain;
            Emit(point,amount,false);
            PlayContact(point,amount,false);
        }
        public void ReportImpact(UnderwaterGraspTarget target,Vector3 point,float speed)
        {
            if(!enhanced || !target || target.Held || target.Delivered || !InActiveArea(target.seabed) || !float.IsFinite(speed) || speed<.14f)return;
            ImpactEvents++;
            if(UnderwaterActionPerceptionLoop.OwnsFeedback)
                UnderwaterActionPerceptionLoop.Instance.ReportImpact(target,point,speed);
            // Bounded energy proxy; material response remains an engineering setting.
            float energy=.5f*target.Body.mass*speed*speed;
            float amount=Mathf.Clamp(.12f+Mathf.Sqrt(energy)*.6f,.12f,.85f)*siltGain;
            Emit(point,amount,true);PlayContact(point,amount,true);
        }
        void Emit(Vector3 point,float amount,bool collision,int forcedCount=-1)
        {
            if(!silt || amount<.001f)return;
            // Restore Unity's random generator: this effect must not alter task randomization.
            randomState=UnityEngine.Random.state;UnityEngine.Random.InitState(7919+SandEvents*31+ImpactEvents*103);
            int count=forcedCount>=0?Mathf.Clamp(forcedCount,0,12):Mathf.Clamp(Mathf.CeilToInt(amount*(collision?40:20)),1,40);
            for(int i=0;i<count;i++)
            {
                Vector2 scatter=UnityEngine.Random.insideUnitCircle*(collision?.065f:.028f);
                Vector3 p=point+new Vector3(scatter.x,.012f+UnityEngine.Random.value*.025f,scatter.y);
                Vector3 flow=presence?presence.CurrentAt(p,Time.time):Vector3.zero;
                silt.Emit(new ParticleSystem.EmitParams{
                    position=p,velocity=flow*.45f+new Vector3(scatter.x*.6f,UnityEngine.Random.Range(.035f,.095f),scatter.y*.6f),
                    startSize=UnityEngine.Random.Range(.035f,.085f)*(1+amount*.4f),
                    startLifetime=UnityEngine.Random.Range(2.6f,4.3f),rotation=UnityEngine.Random.Range(0,360),
                    startColor=new Color(.50f,.43f,.29f,Mathf.Lerp(.18f,.42f,Mathf.Clamp01(amount)))},1);
            }
            EmittedSilt+=count;UnityEngine.Random.state=randomState;
            // Feed the existing optical model at the SAME point, instead of a global fog overlay.
            if(interaction)interaction.Disturb(point,Mathf.Clamp(amount*.035f,.001f,.025f),InActiveArea(true));
        }
        void CreateSilt()
        {
            var go=new GameObject("Advected fine silt - bounded world particles");go.transform.SetParent(transform);
            silt=go.AddComponent<ParticleSystem>();silt.Stop(true,ParticleSystemStopBehavior.StopEmittingAndClear);
            var main=silt.main;main.loop=false;main.playOnAwake=false;main.simulationSpace=ParticleSystemSimulationSpace.World;
            main.maxParticles=384;main.gravityModifier=0;main.startSpeed=0;main.cullingMode=ParticleSystemCullingMode.AlwaysSimulate;
            var emission=silt.emission;emission.enabled=false;var shape=silt.shape;shape.enabled=false;
            var size=silt.sizeOverLifetime;size.enabled=true;size.size=new ParticleSystem.MinMaxCurve(1,new AnimationCurve(new Keyframe(0,.45f),new Keyframe(.45f,1.5f),new Keyframe(1,2.2f)));
            var color=silt.colorOverLifetime;color.enabled=true;var gradient=new Gradient();
            gradient.SetKeys(new[]{new GradientColorKey(Color.white,0),new GradientColorKey(Color.white,1)},
                new[]{new GradientAlphaKey(0,0),new GradientAlphaKey(1,.1f),new GradientAlphaKey(.55f,.55f),new GradientAlphaKey(0,1)});color.color=gradient;
            var renderer=go.GetComponent<ParticleSystemRenderer>();renderer.renderMode=ParticleSystemRenderMode.Billboard;
            renderer.shadowCastingMode=UnityEngine.Rendering.ShadowCastingMode.Off;renderer.receiveShadows=false;
            var source=Resources.Load<Material>("UnderwaterNaturalSilt");
            if(source)material=new Material(source);
            else {var shader=Shader.Find("Underwater/Natural Suspended Silt");if(shader)material=new Material(shader);}
            if(material)renderer.sharedMaterial=material;else{renderer.enabled=false;Debug.LogError("Natural silt material missing; run the report demo resource preparation.");}
            silt.Play();
        }
        void CreateAudio()
        {
            scrape=MakeClip(false);impact=MakeClip(true);
            loopLowClip=MakeLoopClip(true);loopGrainClip=MakeLoopClip(false);
            loopLow=CreateLoopSource("Continuous contact low band",loopLowClip);
            loopGrain=CreateLoopSource("Continuous contact grain band",loopGrainClip);
            loopLoad=CreateLoopSource("Contact load - sustained actuator effort",loopLowClip);
            // Keep DSP voices running silently so contact onset changes parameters,
            // rather than waiting to start a new playback voice.
            loopLow.Play();loopGrain.Play();loopLoad.Play();
            for(int i=0;i<sources.Length;i++)
            {
                var go=new GameObject("Sand contact acoustic source "+i);go.transform.SetParent(transform);
                var audio=go.AddComponent<AudioSource>();sources[i]=audio;audio.playOnAwake=false;audio.spatialBlend=1;
                audio.rolloffMode=AudioRolloffMode.Logarithmic;audio.minDistance=.25f;audio.maxDistance=3;
                audio.dopplerLevel=0;audio.volume=.15f;audio.priority=64;
                var filter=go.AddComponent<AudioLowPassFilter>();filter.cutoffFrequency=1150;filter.lowpassResonanceQ=1;
            }
        }
        AudioSource CreateLoopSource(string name,AudioClip clip)
        {
            var go=new GameObject(name);go.transform.SetParent(transform);var source=go.AddComponent<AudioSource>();
            source.playOnAwake=false;source.loop=true;source.clip=clip;source.spatialBlend=1;source.volume=0;
            source.minDistance=.8f;source.maxDistance=12;source.rolloffMode=AudioRolloffMode.Logarithmic;source.dopplerLevel=0;
            var filter=go.AddComponent<AudioLowPassFilter>();filter.cutoffFrequency=900;filter.lowpassResonanceQ=1;return source;
        }
        static AudioClip MakeLoopClip(bool lowBand)
        {
            const int rate=24000;var data=new float[rate];var random=new System.Random(1703);float state=0;
            for(int i=0;i<data.Length;i++)
            {
                float t=(float)i/rate;state=Mathf.Lerp(state,(float)random.NextDouble()*2-1,.16f);
                data[i]=lowBand?Mathf.Sin(t*Mathf.PI*2*144)*.5f+Mathf.Sin(t*Mathf.PI*2*240)*.18f:state*1.8f;
            }
            if(!lowBand)for(int i=0;i<300;i++)data[i]=Mathf.Lerp(data[rate-300+i],data[i],(float)i/300);
            var clip=AudioClip.Create(lowBand?"Contact low frequency bed":"Continuous filtered grain friction",rate,1,rate,false);clip.SetData(data,0);return clip;
        }
        public void RenderSharedVisual(Vector3 point,float drive,float dt)
        {
            if(!enhanced || !float.IsFinite(drive))return;
            sharedGrainBudget+=Mathf.Clamp01(drive)*Mathf.Clamp(dt,0,.2f)*84*Mathf.Clamp(siltGain,0,2);
            int count=Mathf.Clamp(Mathf.FloorToInt(sharedGrainBudget),0,12);sharedGrainBudget-=count;
            if(count>0)Emit(point,Mathf.Clamp01(drive),false,count);
        }
        public void RenderSharedAudio(Vector3 point,float drive,float loadDrive=0)
        {
            if(AudioCalibrating && Time.realtimeSinceStartupAsDouble>=audioCalibrationStarts){point=audioCalibrationPosition;drive=.65f;}
            bool muted=FindObjectOfType<UnderwaterSoundscape>()?.muted??false;
            SharedAudioDrive=enhanced && contactAudio && !muted?Mathf.Clamp01(drive):0;
            SharedLoadDrive=enhanced && contactAudio && !muted?Mathf.Clamp01(loadDrive):0;
            if(!loopLow || !loopGrain)return;
            loopLow.transform.position=loopGrain.transform.position=point;
            loopLow.volume=Mathf.Clamp01(SharedAudioDrive*.22f*contactAudioCalibrationGain);
            loopGrain.volume=Mathf.Clamp01(SharedAudioDrive*.30f*contactAudioCalibrationGain);
            if(loopLoad){loopLoad.transform.position=point;loopLoad.volume=Mathf.Clamp01(SharedLoadDrive*.25f*contactAudioCalibrationGain);loopLoad.pitch=.72f+.18f*SharedLoadDrive;if(!loopLoad.isPlaying)loopLoad.Play();}
            if(SharedAudioDrive>0){if(!loopLow.isPlaying)loopLow.Play();if(!loopGrain.isPlaying)loopGrain.Play();}
        }
        public void PreviewContactAudio(Vector3 position,Vector3 forward)
        {audioCalibrationPosition=position+forward.normalized*.8f;audioCalibrationStarts=Time.realtimeSinceStartupAsDouble+8;audioCalibrationUntil=audioCalibrationStarts+3;}
        public void StopLoopAudio()
        {
            SharedAudioDrive=SharedLoadDrive=0;sharedGrainBudget=0;
            if(loopLow){loopLow.volume=0;loopLow.Stop();}if(loopGrain){loopGrain.volume=0;loopGrain.Stop();}
            if(loopLoad){loopLoad.volume=0;loopLoad.Stop();}
        }
        static AudioClip MakeClip(bool isImpact)
        {
            const int rate=24000;int count=(int)(rate*(isImpact?.20f:.14f));var data=new float[count];
            var random=new System.Random(isImpact?134:791);float low=0;
            for(int i=0;i<count;i++)
            {
                float t=(float)i/rate;low=Mathf.Lerp(low,(float)random.NextDouble()*2-1,.13f);
                float envelope=Mathf.Sin(Mathf.PI*(float)i/(count-1))*Mathf.Exp(-t*(isImpact?17:7));
                data[i]=(low*.65f+(isImpact?Mathf.Sin(t*2*Mathf.PI*135)*.22f:0))*envelope;
            }
            var clip=AudioClip.Create(isImpact?"Damped wet sand impact":"Filtered granular scrape",count,1,rate,false);clip.SetData(data,0);return clip;
        }
        void PlayContact(Vector3 point,float amount,bool isImpact)
        {
            if(!contactAudio || (FindObjectOfType<UnderwaterSoundscape>()?.muted??false) || (!isImpact && Time.unscaledTime<nextAudio))return;
            nextAudio=Time.unscaledTime+.15f;var source=sources[audioIndex++%sources.Length];if(!source)return;
            source.transform.position=point;source.clip=isImpact?impact:scrape;source.volume=Mathf.Lerp(.06f,.22f,Mathf.Clamp01(amount));source.Play();AudioEvents++;
        }
        void LateUpdate()
        {
            if(AudioCalibrating && Time.realtimeSinceStartupAsDouble>=audioCalibrationStarts)RenderSharedAudio(audioCalibrationPosition,.65f);
            SharedAudioPeak=0;
            if(loopGrain && loopGrain.isPlaying){loopGrain.GetOutputData(audioMeter,0);foreach(float value in audioMeter)SharedAudioPeak=Mathf.Max(SharedAudioPeak,Mathf.Abs(value));}
            if(loopLoad && loopLoad.isPlaying){loopLoad.GetOutputData(audioMeter,0);foreach(float value in audioMeter)SharedAudioPeak=Mathf.Max(SharedAudioPeak,Mathf.Abs(value));}
            ActiveTask=null;foreach(var task in tasks)if(task && task.arm && InActiveArea(task.arm.SeabedArea)){ActiveTask=task;break;}
            if(focus)
            {
                focus.enabled=enhanced && focusLighting && ActiveTask && (interaction==null || interaction.lightsEnabled);
                if(focus.enabled)
                {
                    Vector3 palm=ActiveTask.PalmPoint;
                    Vector3 origin=palm+Vector3.up*.22f+ActiveTask.arm.Wrist.up*.07f;
                    // A small wrist-mounted task light follows the tool, never the observer's head.
                    focus.transform.position=origin;
                    var bench=ActiveTask.GetComponentInChildren<UnderwaterGraspBench>();
                    Vector3 aim=ActiveTask.Held?ActiveTask.Held.transform.position:bench?bench.sand.bounds.center: palm+Vector3.down*.25f;
                    focus.transform.rotation=Quaternion.LookRotation((aim-origin).normalized,Vector3.forward);
                    focus.shadows=presence && presence.environment && presence.environment.quality==0?LightShadows.None:LightShadows.Soft;
                }
            }
            if(!enhanced || !silt || Time.unscaledTime<nextParticleUpdate)return;
            if((!UnderwaterActionPerceptionLoop.OwnsFeedback || !contactAudio || (FindObjectOfType<UnderwaterSoundscape>()?.muted??false)) && (SharedAudioDrive>0 || SharedLoadDrive>0))StopLoopAudio();
            float dt=.05f;nextParticleUpdate=Time.unscaledTime+dt;
            int count=silt.GetParticles(particles);
            for(int i=0;i<count;i++)
            {
                var p=particles[i];Vector3 flow=presence?presence.CurrentAt(p.position,Time.time):Vector3.zero;
                float age=p.startLifetime-p.remainingLifetime;
                Vector3 desired=flow*.65f+Vector3.up*(.055f*Mathf.Exp(-age*2)-.013f);
                p.velocity=Vector3.Lerp(p.velocity,desired,1-Mathf.Exp(-dt*3));particles[i]=p;
            }
            silt.SetParticles(particles,count);
        }
        void OnDestroy()
        {
            if(sands!=null)for(int i=0;i<sands.Length;i++)if(sands[i])sands[i].Displaced-=handlers[i];
            foreach(var relay in relays)if(relay)Destroy(relay);
            if(material)Destroy(material);if(scrape)Destroy(scrape);if(impact)Destroy(impact);
            if(loopLowClip)Destroy(loopLowClip);if(loopGrainClip)Destroy(loopGrainClip);
        }
    }

    public sealed class UnderwaterNaturalImpact:MonoBehaviour
    {
        public UnderwaterNaturalPresence owner;
        public string LastSurface;
        public float LastNormalY,LastSpeed;
        float nextImpact;
        void OnCollisionEnter(Collision collision)
        {
            if(!owner || Time.unscaledTime<nextImpact || collision.contactCount==0)return;
            LastSurface=collision.collider.name;LastNormalY=collision.GetContact(0).normal.y;LastSpeed=collision.relativeVelocity.magnitude;
            if(collision.collider.GetComponentInParent<PicoArmPoseDriver>() || collision.collider.GetComponentInParent<UnderwaterGraspTarget>())return;
            var contact=collision.GetContact(0);if(contact.normal.y<.35f)return;
            nextImpact=Time.unscaledTime+.18f;owner.ReportImpact(GetComponent<UnderwaterGraspTarget>(),contact.point,collision.relativeVelocity.magnitude);
        }
    }
}
