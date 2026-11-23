using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace UnderwaterBaseline
{
    // Mechanical motion is independent of contact and experimental contact delay.
    [DefaultExecutionOrder(340)]
    public sealed class UnderwaterMotionAudio : MonoBehaviour
    {
        [Range(0,1)] public float armVolume=.11f, fingerVolume=.26f;
        public float ArmSpeed {get;private set;}
        public float FingerSpeed {get;private set;}
        public float ArmLevel {get;private set;}
        public float FingerLevel {get;private set;}
        public double DetectedAt {get;private set;}
        public double RequestedAt {get;private set;}
        public int ArmOnsets {get;private set;}
        public int FingerOnsets {get;private set;}
        public float ArmDspPeak {get;private set;}
        public float FingerDspPeak {get;private set;}
        public bool WaterPlaying=>sound && sound.ambience && sound.ambience.isPlaying;
        readonly List<Rig> rigs=new List<Rig>();
        readonly float[] meter=new float[256];
        AudioClip armClip,fingerClip;
        UnderwaterSoundscape sound;
        static bool hooked;
        sealed class Rig
        {
            public PicoArmPoseDriver arm;public Wa100UdexRealArticulationMapper hand;
            public AudioSource armSound,fingerSound;public Quaternion[] rotations;
            public float[] fingers;public bool ready,wasActive;public float a,f;
        }
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetHook(){SceneManager.sceneLoaded-=Loaded;hooked=false;}
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Bootstrap(){if(!hooked){SceneManager.sceneLoaded+=Loaded;hooked=true;}Install();}
        static void Loaded(Scene s,LoadSceneMode m){Install();}
        static void Install()
        {if(!FindObjectOfType<UnderwaterMotionAudio>() && FindObjectOfType<UnderwaterPresence>())new GameObject("Independent arm and finger servo acoustics").AddComponent<UnderwaterMotionAudio>();}
        void Start()
        {
            sound=FindObjectOfType<UnderwaterSoundscape>();armClip=MakeClip(false);fingerClip=MakeClip(true);
            foreach(var arm in FindObjectsOfType<PicoArmPoseDriver>())
            {
                var hand=arm.GetComponentInChildren<Wa100UdexRealArticulationMapper>();if(!hand || arm.Joints==null)continue;
                rigs.Add(new Rig{arm=arm,hand=hand,rotations=new Quaternion[arm.Joints.Length],fingers=new float[hand.JointMappings.Length],
                    armSound=Source("Arm geared servo - quiet",armClip),fingerSound=Source("Finger rigid actuator - prominent",fingerClip)});
            }
        }
        AudioSource Source(string label,AudioClip clip)
        {
            var go=new GameObject(label);go.transform.SetParent(transform);var a=go.AddComponent<AudioSource>();
            a.clip=clip;a.loop=true;a.playOnAwake=false;a.spatialBlend=1;a.minDistance=.9f;a.maxDistance=14;
            a.dopplerLevel=0;a.rolloffMode=AudioRolloffMode.Logarithmic;a.priority=48;a.volume=0;a.Play();return a;
        }
        static AudioClip MakeClip(bool fingers)
        {
            const int rate=24000;var data=new float[rate];var rng=new System.Random(fingers?519:379);float noise=0;
            for(int i=0;i<rate;i++)
            {
                float t=(float)i/rate;noise=Mathf.Lerp(noise,(float)rng.NextDouble()*2-1,.22f);
                float carrier=fingers?192:112;
                float gear=Mathf.Sin(2*Mathf.PI*carrier*t)*.40f+Mathf.Sin(2*Mathf.PI*carrier*2*t)*.15f+Mathf.Sin(2*Mathf.PI*carrier*5*t)*.07f;
                data[i]=gear*(.80f+.20f*Mathf.Cos(2*Mathf.PI*(fingers?32:16)*t))+noise*.18f;
            }
            // Integer-frequency carriers and a short noise crossfade avoid a seam click.
            for(int i=0;i<240;i++)data[i]=Mathf.Lerp(data[rate-240+i],data[i],(float)i/240);
            var clip=AudioClip.Create(fingers?"Rigid finger transmission":"Arm reduction gear",rate,1,rate,false);clip.SetData(data,0);return clip;
        }
        public static float MotionDrive(float degreesPerSecond)
        {return float.IsFinite(degreesPerSecond) && degreesPerSecond>.7f?.24f+.76f*(1-Mathf.Exp(-(degreesPerSecond-.7f)/32)):0;}
        public static float LoadDrive(float forceProxyN)
        {return float.IsFinite(forceProxyN)?1-Mathf.Exp(-Mathf.Clamp(forceProxyN,0,200)/4):0;}
        void LateUpdate()
        {
            ArmSpeed=FingerSpeed=ArmLevel=FingerLevel=ArmDspPeak=FingerDspPeak=0;
            float dt=Time.unscaledDeltaTime;bool mute=!sound || sound.muted;
            foreach(var r in rigs)
            {
                bool active=r.arm && r.arm.Motor && r.arm.SeabedArea==r.arm.Motor.InSeabed;
                float armSpeed=0,fingerSpeed=0;
                bool measure=r.ready && r.wasActive==active && dt>.0001f && dt<.2f;
                for(int i=0;i<r.rotations.Length;i++)if(r.arm.Joints[i])
                {var q=r.arm.Joints[i].localRotation;if(measure)armSpeed=Mathf.Max(armSpeed,Quaternion.Angle(q,r.rotations[i])/dt);r.rotations[i]=q;}
                for(int i=0;i<r.fingers.Length;i++)
                {var m=r.hand.JointMappings[i];if(m?.Joint==null || m.Joint.dofCount==0)continue;float a=Wa100JointPoseHold.ReadAngle(m);if(measure)fingerSpeed=Mathf.Max(fingerSpeed,Mathf.Abs(Mathf.DeltaAngle(a,r.fingers[i]))/dt);r.fingers[i]=a;}
                r.ready=true;r.wasActive=active;
                float aDrive=active&&!mute?MotionDrive(armSpeed):0,fDrive=active&&!mute?MotionDrive(fingerSpeed):0;
                if(aDrive>0 || fDrive>0)DetectedAt=Time.realtimeSinceStartupAsDouble;
                if(aDrive>0 && r.a==0)ArmOnsets++;if(fDrive>0 && r.f==0)FingerOnsets++;
                // Same-frame attack; only release is smoothed. No contact gate or scheduler.
                r.a=aDrive>0?aDrive:Mathf.MoveTowards(r.a,0,dt/ .06f);
                r.f=fDrive>0?fDrive:Mathf.MoveTowards(r.f,0,dt/ .06f);
                if(!active || mute)r.a=r.f=0;
                r.armSound.transform.position=r.arm.Joints[Mathf.Min(1,r.arm.Joints.Length-1)].position;
                r.fingerSound.transform.position=r.hand.transform.position;
                r.armSound.volume=r.a*armVolume;r.fingerSound.volume=r.f*fingerVolume;
                r.armSound.pitch=.80f+.38f*MotionDrive(armSpeed);r.fingerSound.pitch=.88f+.46f*MotionDrive(fingerSpeed);
                if(!r.armSound.isPlaying)r.armSound.Play();if(!r.fingerSound.isPlaying)r.fingerSound.Play();
                if(aDrive>0 || fDrive>0)RequestedAt=Time.realtimeSinceStartupAsDouble;
                if(active){ArmSpeed=armSpeed;FingerSpeed=fingerSpeed;ArmLevel=r.armSound.volume;FingerLevel=r.fingerSound.volume;ArmDspPeak=Peak(r.armSound);FingerDspPeak=Peak(r.fingerSound);}
            }
        }
        float Peak(AudioSource a){a.GetOutputData(meter,0);float p=0;foreach(float v in meter)p=Mathf.Max(p,Mathf.Abs(v));return p;}
        void OnDisable(){foreach(var r in rigs){r.a=r.f=0;r.ready=false;if(r.armSound){r.armSound.volume=0;r.armSound.Stop();}if(r.fingerSound){r.fingerSound.volume=0;r.fingerSound.Stop();}}}
        void OnDestroy(){if(armClip)Destroy(armClip);if(fingerClip)Destroy(fingerClip);}
    }
}
