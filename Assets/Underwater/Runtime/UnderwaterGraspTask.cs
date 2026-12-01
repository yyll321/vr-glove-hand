using System;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
namespace UnderwaterBaseline
{
    [DefaultExecutionOrder(280)]
    public sealed class UnderwaterGraspTask : MonoBehaviour
    {
        public PicoArmPoseDriver arm;public Wa100UdexRealArticulationMapper glove;
        public UnderwaterGraspTarget[] targets;public Transform deliveryZone;
        [Tooltip("Visual only. Hidden marker still defines the optional delivery/counting zone.")]
        public bool showDeliveryMarker;
        public float closeThreshold=.32f,openThreshold=.16f,stableSeconds=.22f;
        [Header("Release from glove opening intent")]
        public float releaseOpeningDelta=.12f,releaseDwellSeconds=.06f;
        public float nearDistance=.065f;
        UnderwaterGraspTarget attached, simulatedHold;
        public UnderwaterGraspTarget Held => attached ? attached : simulatedHold;
        public UnderwaterGraspTarget Candidate {get;private set;}
        public string Status {get;private set;}="Open hand; approach a target";
        public float Closure {get;private set;}
        public bool LiftVerified {get;private set;}
        public int DeliveredCount=>targets.Count(t=>t && t.Delivered);
        public Vector3 PalmPoint=>arm.Contact.Hand.transform.TransformPoint(palmLocal);
        public Vector3 palmLocal;
        public Transform Thumb;public Transform[] Fingers;
        float stable;bool armed;UnderwaterGraspTarget stableCandidate;
        float peakHeldCommand,openingSeconds;
        bool desktopClosed,desktopAssist;readonly Collider[] overlaps=new Collider[32];
        public bool GloveFresh {get;private set;}
        public float ThumbGap {get;private set;}
        public float FingerGap {get;private set;}
        public float PinchGap {get;private set;}
        public bool requireEnvelope;
        public float envelopeContactGap=.018f;
        public bool EnvelopeReady {get;private set;}
        public Vector3 ThumbContactPoint {get;private set;}
        public Vector3 FingerContactPoint {get;private set;}
        void Start(){RefreshDeliveryMarker();}
        public void RefreshDeliveryMarker()
        {
            if(deliveryZone)foreach(var renderer in deliveryZone.GetComponentsInChildren<Renderer>(true))renderer.enabled=showDeliveryMarker;
        }
        void LateUpdate()
        {
            if(!arm || !arm.Motor || arm.Motor.InSeabed!=arm.SeabedArea)
            {
                if(attached)Release("region changed");
                simulatedHold=null;
                return;
            }
            GloveFresh=glove && (glove.MatchHandDriverAngles?glove.HasFreshFrame:glove.Network && DateTime.TryParse(glove.Network.LastPacketUtc,out var packet) && (DateTime.UtcNow-packet.ToUniversalTime()).TotalSeconds<1);
            var key=Keyboard.current;
            if(GloveFresh)desktopAssist=false;
            else if(key!=null && key.f5Key.wasPressedThisFrame){desktopAssist=true;desktopClosed=!desktopClosed;}
            Closure=GloveFresh?ReadClosure():desktopAssist?(desktopClosed?1:0):0;
            // A stale glove must not create or maintain a grasp.
            var hold=glove?glove.GetComponent<Wa100JointPoseHold>():null;
            float releaseCommand=GloveFresh && hold && hold.FreshCommand?hold.CommandClosure:Closure;
            Process(Closure,Time.unscaledDeltaTime,GloveFresh||desktopAssist,desktopAssist,releaseCommand);
        }
        public float ReadClosure()
        {
            var hold=glove.GetComponent<Wa100JointPoseHold>();
            // Commanded closing intent remains meaningful when physical contact
            // stops the actual joint. Geometry still decides whether it encloses.
            if(hold && hold.enabled && hold.FreshCommand)return hold.RequestedClosure;
            float sum=0;int count=0;
            foreach(var m in glove.JointMappings)if(m!=null && m.Enabled && m.CountsForClosure && m.Joint && m.UpperLimitDegrees>m.LowerLimitDegrees)
            {
                // WA100 thumb joints can close toward a negative limit; zero is
                // the open calibration. Lower-limit normalization misread an open
                // negative thumb as fully closed and prevented the initial arming.
                float closed=Mathf.Abs(m.LowerLimitDegrees)>Mathf.Abs(m.UpperLimitDegrees)?m.LowerLimitDegrees:m.UpperLimitDegrees;
                if(Mathf.Abs(closed)>.001f){sum+=Mathf.Clamp01(m.CurrentTarget/closed);count++;}
            }
            return count>0?sum/count:0;
        }
        float Gap(UnderwaterGraspTarget target,Transform link)
        {
            if(!link)return float.PositiveInfinity;float gap=float.PositiveInfinity;
            foreach(var c in link.GetComponentsInChildren<Collider>())if(c.enabled && !c.isTrigger &&
                c.gameObject.activeInHierarchy)
            {
                Vector3 digitPoint=c.ClosestPoint(target.Shape.bounds.center);
                gap=Mathf.Min(gap,Vector3.Distance(digitPoint,target.Shape.ClosestPoint(digitPoint)));
            }
            return gap;
        }
        public void Process(float closure,float dt,bool fresh,bool desktopAssist=false,float releaseCommand=-1)
        {
            Closure=closure;
            if (attached && attached.Mode != UnderwaterGraspTarget.DriveMode.Attach) Release("object drive changed");
            if(attached && !fresh){Release("glove data stale");return;}
            if(attached && fresh)
            {
                float command=releaseCommand>=0?releaseCommand:closure;
                peakHeldCommand=Mathf.Max(peakHeldCommand,command);
                bool opening=command<=openThreshold || peakHeldCommand-command>=releaseOpeningDelta;
                openingSeconds=opening?openingSeconds+Mathf.Max(0,dt):0;
                if(openingSeconds>=releaseDwellSeconds){Release("hand opened");armed=false;return;}
            }
            if(fresh && closure<=openThreshold){armed=true;stable=0;if(attached)Release("hand opened");}
            if(attached)
            {
                if(attached.transform.position.y-attached.InitialPosition.y>=attached.liftedHeight)LiftVerified=true;
                Status=LiftVerified?"HOLD / lifted: open glove to drop naturally":"HOLD: lift at least 0.12 m; open glove to release";return;
            }
            if (ReadSimulatedHold()) return;
            Candidate=null;float nearest=.4f;
            foreach(var target in targets)if(target && target.Mode == UnderwaterGraspTarget.DriveMode.Attach &&
                !target.Held && !target.Delivered && Time.unscaledTime-target.ReleasedAt>.4f)
            {
                float d=Vector3.Distance(PalmPoint,target.Shape.ClosestPoint(PalmPoint));
                if(d<nearest){nearest=d;Candidate=target;}
            }
            if(!Candidate){stable=0;Status="SEARCH: open hand, approach starfish / squid";return;}
            ThumbGap=Gap(Candidate,Thumb);FingerGap=Fingers.Length>0?Fingers.Min(f=>Gap(Candidate,f)):float.PositiveInfinity;
            // The grasped item sits between the digits, often beyond the palm
            // centre on this long WA100 model. Both real digit surface gaps must
            // still pass; do not enlarge colliders or add remote suction.
            Vector3 pinch=Thumb && Fingers.Length>0?(Thumb.position+Fingers[0].position)*.5f:PalmPoint;
            PinchGap=Vector3.Distance(pinch,Candidate.Shape.ClosestPoint(pinch));
            bool opposing=desktopAssist || ThumbGap<nearDistance && FingerGap<nearDistance;
            EnvelopeReady=EnvelopeContacts(Candidate);
            if(requireEnvelope && !desktopAssist)opposing=EnvelopeReady;
            bool withinReach=nearest<nearDistance || nearest<.32f && PinchGap<nearDistance;
            if(requireEnvelope && !desktopAssist)withinReach=nearest<.4f && EnvelopeReady;
            bool close=withinReach && closure>=closeThreshold && fresh && armed && opposing;
            if(stableCandidate!=Candidate){stable=0;stableCandidate=Candidate;}
            stable=close?stable+dt:0;
            Status=!armed?"OPEN hand before grasp":"APPROACH "+Candidate.targetId+" | thumb/finger "+ThumbGap.ToString("F2")+"/"+FingerGap.ToString("F2")+" m | "+(opposing?"opposed lower-side contacts ready":"insert below / align opposing digits");
            if(stable>=stableSeconds)TryAttach(Candidate);
        }
        bool ReadSimulatedHold()
        {
            var previous = simulatedHold;
            simulatedHold = targets.FirstOrDefault(t => t && t.Mode == UnderwaterGraspTarget.DriveMode.MuJoCo && t.Held);
            if (simulatedHold != previous) LiftVerified = false;
            if (!simulatedHold) return false;
            Candidate = null;
            stable = 0;
            if (simulatedHold.transform.position.y - simulatedHold.InitialPosition.y >= simulatedHold.liftedHeight)
                LiftVerified = true;
            Status = LiftVerified ? "MuJoCo contact / lifted" : "MuJoCo contact: " + simulatedHold.targetId;
            return true;
        }
        bool EnvelopeContacts(UnderwaterGraspTarget target)
        {
            if(!Thumb || Fingers==null)return false;
            var shape=target.Shape;var centre=shape.bounds.center;
            foreach(var a in Thumb.GetComponentsInChildren<Collider>())if(a.enabled && !a.isTrigger)
            foreach(var finger in Fingers)if(finger)
            foreach(var b in finger.GetComponentsInChildren<Collider>())if(b.enabled && !b.isTrigger)
            {
                Vector3 pa=a.ClosestPoint(centre),pb=b.ClosestPoint(centre);
                float ga=Vector3.Distance(pa,shape.ClosestPoint(pa)),gb=Vector3.Distance(pb,shape.ClosestPoint(pb));
                Vector3 da=Vector3.ProjectOnPlane(pa-centre,Vector3.up),db=Vector3.ProjectOnPlane(pb-centre,Vector3.up);
                // Both digit surfaces must approach the lower half from opposed
                // sides. Two points on the object's top cannot create a grasp.
                if(ga<=envelopeContactGap && gb<=envelopeContactGap && da.magnitude>.008f && db.magnitude>.008f &&
                   Vector3.Dot(da.normalized,db.normalized)<-.15f && Mathf.Min(pa.y,pb.y)<centre.y &&
                   Mathf.Max(pa.y,pb.y)<centre.y+shape.bounds.size.y*.35f)
                {ThumbContactPoint=pa;FingerContactPoint=pb;return true;}
            }
            return false;
        }
        void TryAttach(UnderwaterGraspTarget target)
        {
            attached=target;simulatedHold=null;LiftVerified=false;armed=false;target.Attach(arm.Wrist);
            peakHeldCommand=Closure;openingSeconds=0;
            target.IgnoreRobotContacts(arm.GetComponentsInChildren<Collider>());
            if(arm.WholeArmContact)arm.WholeArmContact.Rebuild();arm.Contact.Pulse();Log("attach",target,false);
        }
        public void Release(string reason)
        {
            if(!attached)return;var target=attached;bool success=reason=="hand opened" && LiftVerified && deliveryZone && Vector3.Distance(target.transform.position,deliveryZone.position)<.4f;
            target.Release();attached=null;if(success)target.MarkDelivered();
            stable=openingSeconds=0;stableCandidate=null;
            if(arm.WholeArmContact)arm.WholeArmContact.Rebuild();Log("release: "+reason,target,success);
            Status=success?"DELIVERED: "+target.targetId:"RELEASED: "+reason;
        }
        [Serializable] class Entry{public string time,action,target;public bool delivered;public Vector3 position;public float closure;}
        void Log(string action,UnderwaterGraspTarget target,bool delivered)
        {
            string dir=Application.isEditor?"Logs/GraspTask":Path.Combine(Application.persistentDataPath,"GraspTask");Directory.CreateDirectory(dir);
            File.AppendAllText(Path.Combine(dir,"events.jsonl"),JsonUtility.ToJson(new Entry{time=DateTime.UtcNow.ToString("O"),action=action,target=target.targetId,delivered=delivered,position=target.transform.position,closure=Closure})+"\n");
        }
        void OnDisable(){if(attached)Release("task disabled");simulatedHold=null;}
    }
}
