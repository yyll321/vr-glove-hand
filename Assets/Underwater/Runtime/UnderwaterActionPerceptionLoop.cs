using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.XR;

namespace UnderwaterBaseline
{
    [Serializable]public struct ActionContactObservation
    {
        public string source;
        public double producedAt;
        public float dt,forceN,powerW,depthM,areaM2,displacedM3;
        public Vector3 point;
        public bool contact,seabed;
    }
    [Serializable]public struct ActionFeedbackFrame
    {
        public long sequence;
        public double producedAt;
        public string source,stage;
        public bool contact,seabed,hardwareAllowed;
        public Vector3 point,wrist;
        public float dt,forceProxyN,forceRateNPerS,powerProxyW,workProxyJ,depthM,areaM2,drive,amplitude,pulseRateHz;
    }
    // Stateful physical proxy, not a force sensor or a model of human agency.
    public sealed class ActionFeedbackModel
    {
        float filteredForce,work;
        bool primed;
        public void Reset(){filteredForce=work=0;primed=false;}
        public void ResetGradient(){filteredForce=0;primed=false;}
        public ActionFeedbackFrame Evaluate(ActionContactObservation input,long sequence,float powerReferenceW=.25f,float gradientReferenceNPerS=20)
        {
            float dt=Mathf.Clamp(input.dt,.001f,.2f);
            float force=input.contact?FiniteClamp(input.forceN,0,200):0;
            float old=filteredForce;
            filteredForce=Mathf.Lerp(filteredForce,force,1-Mathf.Exp(-dt/.055f));
            float rate=primed?(filteredForce-old)/dt:0;primed=true;
            float power=input.contact?FiniteClamp(input.powerW,0,300):0;work+=power*dt;
            float drive=input.contact?1-Mathf.Exp(-power/FiniteClamp(powerReferenceW,.01f,10)-Mathf.Abs(rate)/FiniteClamp(gradientReferenceNPerS,1,500)):0;
            float amplitude=input.contact?.22f*(1-Mathf.Exp(-FiniteClamp(input.depthM,0,.15f)/.025f*FiniteClamp(input.areaM2,0,1)/.0015f)):0;
            return new ActionFeedbackFrame{sequence=sequence,producedAt=input.producedAt,source=input.source,contact=input.contact,seabed=input.seabed,
                point=input.point,dt=dt,forceProxyN=filteredForce,forceRateNPerS=rate,powerProxyW=power,workProxyJ=work,
                depthM=FiniteClamp(input.depthM,0,.15f),areaM2=FiniteClamp(input.areaM2,0,1),drive=Mathf.Clamp01(drive),amplitude=amplitude,pulseRateHz=12*Mathf.Clamp01(drive)};
        }
        static float FiniteClamp(float v,float lo,float hi)=>float.IsFinite(v)?Mathf.Clamp(v,lo,hi):0;
    }
    public enum ActionFeedbackChannel { Visual,Audio,Haptic }
    public struct ActionFeedbackDelivery
    {
        public ActionFeedbackFrame frame;public ActionFeedbackChannel channel;public double dueAt;public float gain;
    }
    // Ordered bounded queue. Requested experimental delay is excluded from the
    // scheduling-error watchdog; it must not be silently corrected away.
    public sealed class ActionFeedbackScheduler
    {
        readonly List<ActionFeedbackDelivery> pending=new List<ActionFeedbackDelivery>();
        public int Count=>pending.Count;
        public void Clear(){pending.Clear();}
        public bool Enqueue(ActionFeedbackFrame frame,ActionFeedbackChannel channel,double delay,float gain)
        {
            if(pending.Count>=256 || double.IsNaN(frame.producedAt) || double.IsInfinity(frame.producedAt))return false;
            pending.Add(new ActionFeedbackDelivery{frame=frame,channel=channel,dueAt=frame.producedAt+Math.Max(0,Math.Min(.5,delay)),gain=Mathf.Clamp(gain,0,2)});return true;
        }
        public int Pump(double now,double tolerance,Action<ActionFeedbackDelivery,double> deliver,Action<ActionFeedbackDelivery,double> missed)
        {
            int count=0;
            for(int i=0;i<pending.Count;)
            {
                var item=pending[i];if(item.dueAt>now){i++;continue;}
                pending.RemoveAt(i);count++;
                if(now-item.dueAt>tolerance)missed(item,now);else deliver(item,now);
            }
            return count;
        }
    }
    [Serializable]public struct RovBodyCue
    {
        public double producedAt;public Vector3 accelerationLocal;public string direction,capability;
        public float strength,proposedPitchDegrees,proposedRollDegrees;
    }

    [DefaultExecutionOrder(330)]
    public sealed class UnderwaterActionPerceptionLoop:MonoBehaviour
    {
        public static UnderwaterActionPerceptionLoop Instance {get;private set;}
        public static bool OwnsFeedback=>Instance && Instance.isActiveAndEnabled && Instance.loopEnabled;
        public bool loopEnabled=true;
        [Tooltip("Optional PICO vibration, not glove force feedback. Off for the main visual/audio condition.")]
        public bool hapticEnabled,bodyVibrationEnabled;
        public bool graspVisualCompliance=true;
        [Range(0,500)]public float audioDelayMs,hapticDelayMs;
        [Range(0,2)]public float audioGain=1,hapticGain=1;
        public bool protectUnplannedLateness=true;
        [Range(40,250)]public float latenessToleranceMs=120;
        public float graspStiffnessProxyN=35;
        [Range(.01f,10)]public float powerReferenceW=.25f;
        [Range(1,500)]public float gradientReferenceNPerS=20;
        public ActionFeedbackFrame Current {get;private set;}
        public RovBodyCue BodyCue {get;private set;}
        public string Status {get;private set;}="Ready; simulated contact model";
        public int IssuedVisual {get;private set;}
        public int IssuedAudio {get;private set;}
        public int HapticRequests {get;private set;}
        public int HapticAccepted {get;private set;}
        public int TimingRepairs {get;private set;}
        public int PendingCount=>scheduler.Count;
        public string RecordingDirectory {get;private set;}
        public bool Recording=>samples!=null;
        public event Action<RovBodyCue> BodyCueReady;
        public event Action<ActionFeedbackDelivery,double> Issued;
        readonly ActionFeedbackModel model=new ActionFeedbackModel();
        readonly ActionFeedbackScheduler scheduler=new ActionFeedbackScheduler();
        readonly Dictionary<UnderwaterGraspTask,UnderwaterGraspBench> benches=new Dictionary<UnderwaterGraspTask,UnderwaterGraspBench>();
        readonly List<Action<ActionContactObservation>> handlers=new List<Action<ActionContactObservation>>();
        UnderwaterDeformableSand[] sands;
        UnderwaterGraspTask[] tasks;
        UnderwaterRovMovement[] rovs;
        UnderwaterNaturalPresence natural;
        UnderwaterMotionAudio mechanical;
        UnderwaterHeadTracking head;
        UnderwaterGraspTask active;
        UnderwaterGraspVisualCompliance compliance;
        ActionContactObservation sandObservation;
        bool freshSand,wasEnabled,kinematicsReady,graspReady,repairPending,inputWasReady,ownedHapticsIssued;
        long sequence;
        double nextSample,nextHaptic,nextBodyPulse,lastBodyTime,lastGraspTime,lastProduced;
        Vector3 previousRovVelocity,filteredAcceleration,previousRovPosition;
        float previousCommand;
        UnderwaterGraspTarget effortTarget;
        float captureCommand;
        ActionContactObservation collisionObservation;
        double collisionUntil;
        string configuration;
        StreamWriter samples,deliveries,events;
        readonly CultureInfo ci=CultureInfo.InvariantCulture;
        static bool hooked;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetHook(){SceneManager.sceneLoaded-=Loaded;hooked=false;Instance=null;}
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Bootstrap(){if(!hooked){SceneManager.sceneLoaded+=Loaded;hooked=true;}Install();}
        static void Loaded(Scene scene,LoadSceneMode mode){Install();}
        static void Install()
        {
            if(FindObjectOfType<UnderwaterActionPerceptionLoop>() || !FindObjectOfType<UnderwaterGraspTask>() || !FindObjectOfType<UnderwaterPresence>())return;
            new GameObject("Part 1 - shared action perception loop").AddComponent<UnderwaterActionPerceptionLoop>();
        }
        void Awake(){Instance=this;}
        void Start()
        {
            natural=FindObjectOfType<UnderwaterNaturalPresence>();head=FindObjectOfType<UnderwaterHeadTracking>();
            mechanical=FindObjectOfType<UnderwaterMotionAudio>();
            tasks=FindObjectsOfType<UnderwaterGraspTask>();rovs=FindObjectsOfType<UnderwaterRovMovement>();sands=FindObjectsOfType<UnderwaterDeformableSand>();
            foreach(var task in tasks)benches[task]=task.GetComponentInChildren<UnderwaterGraspBench>();
            foreach(var sand in sands)
            {
                var local=sand;
                Action<ActionContactObservation> handler=o=>{if(active && local.bench && local.bench.task==active){sandObservation=o;freshSand=true;}};
                handlers.Add(handler);sand.InteractionSampled+=handler;
            }
            compliance=gameObject.AddComponent<UnderwaterGraspVisualCompliance>();configuration=ConfigKey();wasEnabled=loopEnabled;
        }
        public void SetLoopEnabled(bool value)
        {
            if(loopEnabled==value)return;loopEnabled=value;ResetFeedback("loop_enabled="+value);wasEnabled=value;
        }
        public void ResetFeedback(string reason)
        {
            scheduler.Clear();model.Reset();freshSand=false;graspReady=false;kinematicsReady=false;inputWasReady=false;lastProduced=0;effortTarget=null;collisionUntil=0;
            nextHaptic=nextBodyPulse=0;Current=default;
            if(natural){natural.StopLoopAudio();natural.ClearSilt();}
            if(compliance)compliance.Restore();StopOwnedHaptics();LogEvent("feedback_reset",reason);
        }
        string ConfigKey()=>string.Join("|",loopEnabled,hapticEnabled,bodyVibrationEnabled,graspVisualCompliance,Mathf.Clamp(audioDelayMs,0,500).ToString(ci),Mathf.Clamp(hapticDelayMs,0,500).ToString(ci),Mathf.Clamp(audioGain,0,2).ToString(ci),Mathf.Clamp(hapticGain,0,2).ToString(ci),protectUnplannedLateness,latenessToleranceMs.ToString(ci),Mathf.Clamp(graspStiffnessProxyN,0,200).ToString(ci),powerReferenceW,gradientReferenceNPerS);
        public LoopCondition Condition=>new LoopCondition{installed=true,enabled=loopEnabled,hapticEnabled=hapticEnabled,bodyVibrationEnabled=bodyVibrationEnabled,
            audioDelayMs=Mathf.Clamp(audioDelayMs,0,500),hapticDelayMs=Mathf.Clamp(hapticDelayMs,0,500),audioGain=Mathf.Clamp(audioGain,0,2),hapticGain=Mathf.Clamp(hapticGain,0,2),
            graspCompliance=graspVisualCompliance,latenessToleranceMs=Mathf.Clamp(latenessToleranceMs,40,250),protectLateness=protectUnplannedLateness,graspStiffnessProxyN=Mathf.Clamp(graspStiffnessProxyN,0,200),modelVersion="Part1_v3_visual_mount_motionaudio",
            contactAudioCalibrationGain=natural?natural.contactAudioCalibrationGain:1,
            mechanicalArmGain=mechanical?mechanical.armVolume:0,mechanicalFingerGain=mechanical?mechanical.fingerVolume:0,loadReferenceN=4,
            powerReferenceW=Mathf.Clamp(powerReferenceW,.01f,10),gradientReferenceNPerS=Mathf.Clamp(gradientReferenceNPerS,1,500),visualParticlesPerSecond=84,
            forceSource="simulated_sand_resistance_or_virtual_grasp_effort_or_solver_impulse; not measured robot force",bodyCapability="export_only_tilt; optional_controller_vibration; no_directional_force",clock="Unity realtime CPU request timestamps; not physical onset"};
        public string ConfigurationJson()=>JsonUtility.ToJson(Condition,true);
        [Serializable]public class LoopCondition
        {
            public bool installed,enabled,hapticEnabled,bodyVibrationEnabled,graspCompliance,protectLateness;
            public float audioDelayMs,hapticDelayMs,audioGain,hapticGain,latenessToleranceMs,graspStiffnessProxyN,powerReferenceW,gradientReferenceNPerS,visualParticlesPerSecond,contactAudioCalibrationGain,mechanicalArmGain,mechanicalFingerGain,loadReferenceN;
            public string forceSource,bodyCapability,clock,modelVersion;
        }
        void LateUpdate()
        {
            string key=ConfigKey();if(key!=configuration){ResetFeedback("condition_changed");configuration=key;LogEvent("condition",ConfigurationJson());}
            if(wasEnabled!=loopEnabled){ResetFeedback("ownership_changed");wasEnabled=loopEnabled;}
            if(!loopEnabled)return;
            UnderwaterGraspTask next=null;
            foreach(var task in tasks)if(task && task.isActiveAndEnabled && task.arm && task.arm.Motor && task.arm.Motor.InSeabed==task.arm.SeabedArea){next=task;break;}
            if(next!=active){ResetFeedback("active_region_changed");active=next;}
            double now=Time.realtimeSinceStartupAsDouble;
            if(!active){Status="No active task";return;}
            bool ready=HardwareReady("hand_sand_model");
            if(inputWasReady && !ready)ResetFeedback("tracking_or_glove_lost; pending consequences cancelled");
            inputWasReady=ready;
            UpdateBody(now);
            if(now>=nextSample)
            {
                nextSample=now+1/30.0;
                bool held=active.Held;
                if(freshSand && sandObservation.contact && !held)
                {Publish(sandObservation,"sand",HardwareReady(sandObservation.source));freshSand=false;}
                else if(held || (active.EnvelopeReady && active.Candidate))PublishGrasp(now);
                else if(PublishGuardEffort(now)){}
                else if(now<collisionUntil){var o=collisionObservation;o.producedAt=now;Publish(o,"collision",HardwareReady(o.source));}
                else if(freshSand){Publish(sandObservation,"sand",HardwareReady(sandObservation.source));freshSand=false;}
                else if(lastProduced==0 || now-lastProduced>.12)
                    Publish(new ActionContactObservation{source="idle",producedAt=now,dt=1/30f,seabed=active.arm.SeabedArea,point=active.PalmPoint},"idle",false);
            }
            if(hapticEnabled && Current.contact && !HardwareReady("hand_sand_model"))
            {var right=InputDevices.GetDeviceAtXRNode(XRNode.RightHand);if(right.isValid)right.StopHaptics();}
            scheduler.Pump(now,protectUnplannedLateness?Mathf.Clamp(latenessToleranceMs,40,250)/1000.0:double.MaxValue,Deliver,Missed);
            if(repairPending)
            {
                repairPending=false;TimingRepairs++;ResetFeedback("unplanned_scheduler_lateness; requested delay retained");
                Status="Dropped late CPU requests; resuming from fresh contact sample";
            }
        }
        bool HardwareReady(string source)=>source!="scripted_geometry" && active && active.GloveFresh && active.arm.ControllerTracked && head && head.PoseValid;
        bool PublishGuardEffort(double now)
        {
            var hold=active.glove?active.glove.GetComponent<Wa100JointPoseHold>():null;
            if(!hold || !hold.FreshCommand || !active.GloveFresh || hold.BlockedClosingEffort<=.001f)return false;
            float force=Mathf.Clamp(hold.BlockedClosingEffort*Mathf.Clamp(graspStiffnessProxyN,0,200),0,50);
            Publish(new ActionContactObservation{source="virtual_guarded_closure_effort",producedAt=now,dt=1/30f,contact=true,forceN=force,
                point=hold.BlockingPoint,seabed=active.arm.SeabedArea},"collision",HardwareReady("virtual_guarded_closure_effort"));
            return true;
        }
        void PublishGrasp(double now)
        {
            var hold=active.glove?active.glove.GetComponent<Wa100JointPoseHold>():null;
            bool fresh=active.GloveFresh && hold && hold.FreshCommand;
            float command=hold?hold.CommandClosure:0;
            if(effortTarget!=active.Held){effortTarget=active.Held;captureCommand=command;}
            float dt=graspReady?(float)(now-lastGraspTime):1/30f;
            float speed=graspReady?Mathf.Abs(command-previousCommand)/Mathf.Max(.001f,dt)*.04f:0;
            float compression=fresh?Mathf.Max(0,command-hold.AcceptedClosure):0;
            if(fresh && effortTarget)compression=Mathf.Max(compression,Mathf.Max(0,command-captureCommand));
            float force=Mathf.Clamp(compression*Mathf.Clamp(graspStiffnessProxyN,0,200),0,50);
            previousCommand=command;lastGraspTime=now;graspReady=true;
            Publish(new ActionContactObservation{source="virtual_grasp_effort",producedAt=now,dt=dt,contact=fresh,
                forceN=force,powerW=force*speed,depthM=compression*.03f,areaM2=.0015f,
                point=active.Held?active.Held.Shape.bounds.center:active.PalmPoint,seabed=active.arm.SeabedArea},"grasp",HardwareReady("virtual_grasp_effort"));
        }
        public void ReportCollision(Wa100ContactHaptics owner,Collision collision)
        {
            if(!loopEnabled || !owner || !owner.task || owner.task!=active || collision.contactCount==0 || !owner.IsExternal(collision.collider))return;
            double now=Time.realtimeSinceStartupAsDouble;
            float force=Mathf.Clamp(collision.impulse.magnitude/Mathf.Max(.001f,Time.fixedDeltaTime),0,50);
            if(!float.IsFinite(force) || force<.005f)return;
            // Several links may report the same contact. Use the strongest fresh
            // sample rather than summing duplicate solver impulses across links.
            if(now<collisionUntil && now-collisionObservation.producedAt<Time.fixedDeltaTime*.5 && force<collisionObservation.forceN)return;
            collisionObservation=new ActionContactObservation{source="solver_contact_impulse",producedAt=now,dt=Time.fixedDeltaTime,contact=true,seabed=active.arm.SeabedArea,
                forceN=force,powerW=force*Mathf.Min(2,collision.relativeVelocity.magnitude),point=collision.GetContact(0).point,areaM2=.001f};
            collisionUntil=now+.075;
        }
        void Publish(ActionContactObservation observation,string stage,bool hardware)
        {
            if(observation.source=="hand_sand_model" && !hardware)
            {observation.contact=false;observation.forceN=observation.powerW=observation.depthM=observation.areaM2=0;observation.source="hand_input_unavailable";}
            if(!double.IsFinite(observation.producedAt) || !Finite(observation.point))return;
            if(lastProduced>0)observation.dt=(float)Math.Max(.001,Math.Min(.2,observation.producedAt-lastProduced));
            if(observation.producedAt<lastProduced)return;
            lastProduced=observation.producedAt;
            if(Current.stage!=stage || Current.source!=observation.source)model.ResetGradient();
            if(stage!="grasp")graspReady=false;
            var frame=model.Evaluate(observation,++sequence,powerReferenceW,gradientReferenceNPerS);frame.stage=stage;frame.hardwareAllowed=hardware;frame.wrist=active?active.PalmPoint:observation.point;Current=frame;
            bool queued=scheduler.Enqueue(frame,ActionFeedbackChannel.Visual,0,1)&
                scheduler.Enqueue(frame,ActionFeedbackChannel.Audio,Mathf.Clamp(audioDelayMs,0,500)/1000.0,Mathf.Clamp(audioGain,0,2))&
                scheduler.Enqueue(frame,ActionFeedbackChannel.Haptic,Mathf.Clamp(hapticDelayMs,0,500)/1000.0,Mathf.Clamp(hapticGain,0,2));
            if(!queued){repairPending=true;LogEvent("queue_overflow","bounded at 256; resync requested");}
            if(samples!=null)Write(samples,JsonUtility.ToJson(frame));
            Status=$"{stage} | simulated R {frame.forceProxyN:F2} N | work {frame.workProxyJ:F3} J | shared #{frame.sequence}";
        }
        public void ReportImpact(UnderwaterGraspTarget target,Vector3 point,float speed)
        {
            if(!loopEnabled || !target || !active || target.seabed!=active.arm.SeabedArea)return;
            // A free-object impact remains a separately labelled environmental
            // consequence; it does not masquerade as the user's grasp force.
            LogEvent("environment_impact","target="+target.targetId+"; not an action-force observation");
        }
        void Deliver(ActionFeedbackDelivery item,double now)
        {
            if(repairPending)return;
            var f=item.frame;string result;
            if(item.channel==ActionFeedbackChannel.Visual)
            {
                if(natural && f.stage=="sand")natural.RenderSharedVisual(f.point,f.drive,f.dt);
                if(compliance)
                {
                    if(graspVisualCompliance && active && active.Held && f.stage=="grasp")compliance.Apply(active.Held,Mathf.Clamp01(f.forceProxyN/20));
                    else compliance.Restore();
                }
                IssuedVisual++;result="visual_request; geometry/shader onset unmeasured";
            }
            else if(item.channel==ActionFeedbackChannel.Audio)
            {if(natural)natural.RenderSharedAudio(f.point,Mathf.Clamp01(f.drive*item.gain),f.contact?Mathf.Clamp01(UnderwaterMotionAudio.LoadDrive(f.forceProxyN)*item.gain):0);IssuedAudio++;result="contact_transient_and_load_audio_request; speaker onset unmeasured";}
            else
            {
                result="vibration_disabled_or_tracking_unavailable";
                if(hapticEnabled && f.hardwareAllowed && HardwareReady(f.source) && f.drive>.015f && f.pulseRateHz>.1f && now>=nextHaptic)
                {
                    nextHaptic=now+1/Math.Max(.1,f.pulseRateHz);HapticRequests++;
                    bool accepted=Wa100ContactHaptics.SendRight(Mathf.Clamp(f.amplitude*item.gain,0,.25f),.035f,out result);
                    if(accepted){HapticAccepted++;ownedHapticsIssued=true;}
                }
            }
            Issued?.Invoke(item,now);
            if(deliveries!=null)Write(deliveries,JsonUtility.ToJson(new DeliveryLog{sequence=f.sequence,sourceAt=f.producedAt,dueAt=item.dueAt,issuedAt=now,
                channel=item.channel.ToString(),gain=item.gain,drive=f.drive,requestedDelayMs=(float)((item.dueAt-f.producedAt)*1000),
                cpuLatenessMs=(float)((now-item.dueAt)*1000),appliedAudioDrive=natural?natural.SharedAudioDrive:0,appliedLoadDrive=natural?natural.SharedLoadDrive:0,audioDspPeak=natural?natural.SharedAudioPeak:0,result=result}));
        }
        [Serializable]class DeliveryLog{public long sequence;public double sourceAt,dueAt,issuedAt;public string channel,result;public float gain,drive,requestedDelayMs,cpuLatenessMs,appliedAudioDrive,appliedLoadDrive,audioDspPeak;}
        void Missed(ActionFeedbackDelivery delivery,double now)
        {
            repairPending=true;LogEvent("cpu_timing_mismatch",$"sample={delivery.frame.sequence}; channel={delivery.channel}; overdue_ms={(now-delivery.dueAt)*1000:F2}");
        }
        public static RovBodyCue MapBodyCue(Vector3 acceleration,Quaternion axes,double now)
        {
            Vector3 local=Quaternion.Inverse(axes)*Vector3.ClampMagnitude(acceleration,2);
            string direction=local.magnitude<.03f?"steady":Mathf.Abs(local.y)>Mathf.Max(Mathf.Abs(local.x),Mathf.Abs(local.z))?(local.y>0?"up":"down"):
                Mathf.Abs(local.x)>Mathf.Abs(local.z)?(local.x>0?"right":"left"):(local.z>0?"forward":"backward");
            return new RovBodyCue{producedAt=now,accelerationLocal=local,direction=direction,strength=Mathf.Clamp01(local.magnitude/1.5f),
                proposedPitchDegrees=Mathf.Clamp(-Mathf.Atan2(local.z,9.81f)*Mathf.Rad2Deg,-2,2),
                proposedRollDegrees=Mathf.Clamp(Mathf.Atan2(local.x,9.81f)*Mathf.Rad2Deg,-2,2),
                capability="tilt_command_export_only; PICO vibration is sensory substitution, not proprioceptive force"};
        }
        void UpdateBody(double now)
        {
            if(now-lastBodyTime<1/30.0)return;
            UnderwaterRovMovement rov=null;foreach(var candidate in rovs)if(candidate && candidate.seabed==active.arm.SeabedArea){rov=candidate;break;}
            if(!rov)return;
            float dt=(float)(now-lastBodyTime);lastBodyTime=now;Vector3 velocity=rov.Velocity;
            var body=rov.GetComponent<Rigidbody>();if(body && !body.isKinematic)velocity=body.velocity;
            Vector3 position=rov.transform.position;
            bool discontinuity=!kinematicsReady || dt>.2f || !Finite(velocity) || Vector3.Distance(position,previousRovPosition)>.25f;
            if(discontinuity)filteredAcceleration=Vector3.zero;
            else filteredAcceleration=Vector3.Lerp(filteredAcceleration,Vector3.ClampMagnitude(body && !body.isKinematic?(velocity-previousRovVelocity)/Mathf.Max(.001f,dt):rov.CueAcceleration,2),1-Mathf.Exp(-dt/.12f));
            previousRovVelocity=velocity;previousRovPosition=position;kinematicsReady=true;
            BodyCue=MapBodyCue(filteredAcceleration,rov.transform.rotation*rov.bodyAxesCorrection,now);BodyCueReady?.Invoke(BodyCue);
            if(Recording)LogEvent("body_cue",JsonUtility.ToJson(BodyCue));
            if(!bodyVibrationEnabled || !head || !head.PoseValid || BodyCue.strength<.03f || now<nextBodyPulse)return;
            if(BodyCue.direction=="up" || BodyCue.direction=="down")return;
            nextBodyPulse=now+.3;
            // Contact owns the right actuator. Full 3D direction is exported;
            // two ordinary controller motors cannot deliver a directional force.
            foreach(var node in new[]{XRNode.LeftHand,XRNode.RightHand})
            {
                if((BodyCue.direction=="left" && node!=XRNode.LeftHand) || (BodyCue.direction=="right" && node!=XRNode.RightHand) || (node==XRNode.RightHand && Current.contact))continue;
                var device=InputDevices.GetDeviceAtXRNode(node);
                if(!device.isValid || !device.TryGetFeatureValue(CommonUsages.isTracked,out bool tracked) || !tracked)continue;
                bool accepted=device.TryGetHapticCapabilities(out var caps) && caps.supportsImpulse && device.SendHapticImpulse(0,.12f*BodyCue.strength,BodyCue.direction=="backward"?.07f:.03f);
                if(accepted)ownedHapticsIssued=true;
                LogEvent("body_vibration_request",BodyCue.direction+"; node="+node+"; accepted="+accepted+"; scalar temporal code only");
            }
        }
        void StopOwnedHaptics()
        {
            if(!hapticEnabled && !bodyVibrationEnabled && !ownedHapticsIssued)return;
            foreach(var node in new[]{XRNode.LeftHand,XRNode.RightHand}){var device=InputDevices.GetDeviceAtXRNode(node);if(device.isValid)device.StopHaptics();}
            ownedHapticsIssued=false;
        }
        static bool Finite(Vector3 p)=>float.IsFinite(p.x)&&float.IsFinite(p.y)&&float.IsFinite(p.z);
        public void BeginRecording(string participant,string condition,string parentTrial=null)
        {
            if(Recording || !loopEnabled)return;
            string root=Application.isEditor?Path.GetFullPath("Logs/ActionPerception"):Path.Combine(Application.persistentDataPath,"ActionPerception");
            RecordingDirectory=string.IsNullOrEmpty(parentTrial)?Path.Combine(root,DateTime.UtcNow.ToString("yyyyMMddTHHmmssfffZ")+"-"+Guid.NewGuid().ToString("N").Substring(0,6)):Path.Combine(parentTrial,"action-loop");Directory.CreateDirectory(RecordingDirectory);
            try
            {
                samples=new StreamWriter(Path.Combine(RecordingDirectory,"shared-samples.jsonl")){AutoFlush=true};
                deliveries=new StreamWriter(Path.Combine(RecordingDirectory,"channel-deliveries.jsonl")){AutoFlush=true};
                events=new StreamWriter(Path.Combine(RecordingDirectory,"events.jsonl")){AutoFlush=true};
                File.WriteAllText(Path.Combine(RecordingDirectory,"conditions.json"),ConfigurationJson());
                LogEvent("begin","participant="+participant+"; condition="+condition);ResetFeedback("recording_started");
            }
            catch(Exception e)when(e is IOException || e is UnauthorizedAccessException){EndRecording();Debug.LogError("Loop recording failed: "+e.Message);}
        }
        public void ReportPerceivedMismatch(string observation){LogEvent("wearer_reported_mismatch",observation);}
        public void EndRecording()
        {
            if(!Recording)return;LogEvent("end","CPU request timing only; hardware sensation and agency not inferred");
            CloseWriters();
        }
        void CloseWriters()
        {
            samples?.Dispose();deliveries?.Dispose();events?.Dispose();samples=deliveries=events=null;
        }
        void Write(StreamWriter writer,string row)
        {
            try{writer?.WriteLine(row);}catch(IOException e){CloseWriters();Debug.LogError("Loop log I/O: "+e.Message);}
        }
        void LogEvent(string kind,string detail)
        {
            if(events!=null)Write(events,JsonUtility.ToJson(new EventLog{utc=DateTime.UtcNow.ToString("O"),cpuTime=Time.realtimeSinceStartupAsDouble,kind=kind,detail=detail}));
        }
        [Serializable]class EventLog{public string utc,kind,detail;public double cpuTime;}
        void OnDisable(){ResetFeedback("component_disabled");EndRecording();}
        void OnDestroy()
        {
            EndRecording();if(sands!=null)for(int i=0;i<sands.Length;i++)if(sands[i])sands[i].InteractionSampled-=handlers[i];
            if(Instance==this)Instance=null;
        }
    }
}
