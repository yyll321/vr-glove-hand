using System;
using System.Collections.Generic;
using UnityEngine;

namespace UnderwaterBaseline
{
    // A virtual position brake, not a passive/underactuated finger model.
    // Native joint limits bound compliance; no Transform teleporting is used.
    [DefaultExecutionOrder(200)]
    public sealed class Wa100JointPoseHold : MonoBehaviour
    {
        public Wa100UdexRealArticulationMapper mapper;
        public UnderwaterGraspBench sand;
        public Wa100SurfaceContact contact;
        public LayerMask blockedLayers=(1<<8)|(1<<10);
        public float stiffness=20000, damping=180,forceLimit=120;
        public float passiveComplianceDegrees=.6f,maximumCommandSpeed=55;
        [Tooltip("Follow the collision-accepted servo angle using native joint coordinates; no passive finger spring.")]
        public bool rigidPositionServo=true;
        public float maximumOpeningSpeed=200f;
        public float penetrationTolerance=.0005f;
        public int BlockedCommands {get;private set;}
        public float MaximumHoldError {get;private set;}
        public bool FreshCommand {get;private set;}
        public float RequestedClosure {get;private set;}
        public float AcceptedClosure {get;private set;}
        public float CommandClosure {get;private set;}
        public float BlockedClosingEffort {get;private set;}
        public Vector3 BlockingPoint {get;private set;}
        public string BlockingSurface {get;private set;}
        [NonSerialized] public bool TestCommands;
        readonly List<State> joints=new List<State>();
        Wa100UdexRealArticulationMapper.JointMapping[] boundMappings;
        readonly Collider[] nearby=new Collider[96];
        readonly Dictionary<Transform,Pose> predicted=new Dictionary<Transform,Pose>();
        Transform[] predictionLinks;
        IndexPinchPreview pinchPreview;
        sealed class State
        {
            public Wa100UdexRealArticulationMapper.JointMapping mapping;
            public ArticulationDrive original;
            public ArticulationDofLock originalLock;
            public Collider[] shapes;
            public Transform[] descendants;
            public float accepted;
        }
        sealed class IndexPinchPreview
        {
            // Distal STL witness check on the WA100 flange-mounted hand.
            // Thumb_J3 and Index_Finger_J2 follow their active axes 1:1.
            public static readonly string[] JointNames =
            {
                "Thumb_J1_Yaw", "Thumb_J1_Pitch", "Thumb_J2", "Thumb_J3", "Index_Finger_J1", "Index_Finger_J2"
            };
            public const int IndexProximalJoint = 4;
            public static readonly float[] Angles = { -79.7f, 0f, 39.7f, -39.7f, 64.44f, 64.44f };
            public readonly State[] joints = new State[JointNames.Length];
            public readonly float[] initial = new float[JointNames.Length];
            public readonly float[] next = new float[JointNames.Length];
            public bool held, restoreInitialOnRelease;
            public bool Reached(float[] goals)
            {
                for (int i = 0; i < joints.Length; i++)
                    if (Mathf.Abs(joints[i].accepted - goals[i]) > .05f) return false;
                return true;
            }
        }
        public bool IndexPinchPreviewReached => pinchPreview != null && pinchPreview.held &&
            pinchPreview.Reached(IndexPinchPreview.Angles);

        public bool SetIndexPinchPreview(bool held)
        {
            if (!held)
            {
                if (pinchPreview != null) pinchPreview.held = false;
                return true;
            }
            if (!isActiveAndEnabled) return false;
            Initialize();
            if (!BindIndexPinchPreview()) return false;
            pinchPreview.held = true;
            pinchPreview.restoreInitialOnRelease = true;
            return true;
        }

        bool BindIndexPinchPreview()
        {
            if (pinchPreview != null) return true;
            var preview = new IndexPinchPreview();
            for (int i = 0; i < preview.joints.Length; i++)
            {
                var joint = joints.Find(s => s.mapping.JointName == IndexPinchPreview.JointNames[i]);
                float angle = IndexPinchPreview.Angles[i];
                if (joint == null || angle < joint.mapping.LowerLimitDegrees || angle > joint.mapping.UpperLimitDegrees)
                    return false;
                preview.joints[i] = joint;
                preview.initial[i] = joint.accepted;
            }
            pinchPreview = preview;
            return true;
        }

        void PrepareIndexPinchStep(float dt)
        {
            bool trackedPinch = FreshCommand && mapper && mapper.isActiveAndEnabled && mapper.CalibratedIndexPinchActive;
            if (trackedPinch && !BindIndexPinchPreview()) return;
            var preview = pinchPreview;
            if (preview == null) return;
            bool held = preview.held || trackedPinch;
            // Fresh input can resume the normal slew-limited drive immediately.
            // With no fresh input, return to the pose from before the preview.
            if (!held && (FreshCommand || !preview.restoreInitialOnRelease || preview.Reached(preview.initial)))
            {
                pinchPreview = null;
                return;
            }
            var goals = held ? IndexPinchPreview.Angles : preview.initial;
            float span = 0;
            for (int i = 0; i < goals.Length; i++)
                span = Mathf.Max(span, Mathf.Abs(goals[i] - preview.joints[i].accepted));
            float step = Mathf.Min(maximumCommandSpeed, maximumOpeningSpeed) * dt;
            float fraction = span > .0001f ? Mathf.Clamp01(step / span) : 1f;
            for (int i = 0; i < goals.Length; i++)
                preview.next[i] = Mathf.Lerp(preview.joints[i].accepted, goals[i], fraction);
        }
        void Start(){Initialize();}
        public void Initialize()
        {
            if(!mapper)mapper=GetComponent<Wa100UdexRealArticulationMapper>();
            if(!mapper || mapper.JointMappings==null)return;
            if(joints.Count>0 && boundMappings==mapper.JointMappings)return;
            // Inspector mapping/reset actions replace the array. Never keep
            // accepting commands from detached mapping objects after a rebind.
            RestoreDrives();boundMappings=mapper.JointMappings;
            mapper.UseArticulationDriveLimits=false;
            mapper.ConfigureDriveStrength=false;
            foreach(var m in mapper.JointMappings)if(m!=null && m.Joint && m.Joint.dofCount>0)
            {
                var b=m.Joint;
                joints.Add(new State{mapping=m,original=Wa100UdexRealArticulationMapper.GetDrive(m),originalLock=GetLock(m),shapes=b.GetComponentsInChildren<Collider>(),descendants=b.GetComponentsInChildren<Transform>(),accepted=Mathf.Clamp(ReadAngle(m),m.LowerLimitDegrees,m.UpperLimitDegrees)});
                b.solverIterations=32;b.solverVelocityIterations=12;
                b.maxJointVelocity=Mathf.Max(3,Mathf.Max(maximumCommandSpeed,maximumOpeningSpeed)*Mathf.Deg2Rad*1.2f);
            }
            predictionLinks=GetComponentsInChildren<Transform>();
        }
        void FixedUpdate(){Tick(Time.fixedDeltaTime);}
        public void Tick(float dt)
        {
            Initialize();if(dt<=0)return;
            // Several mapped joints may move the same fingertip in this tick.
            // Predict their composed FK, even when native jointPosition writes
            // have not yet been published to the scene Transforms.
            Physics.SyncTransforms();predicted.Clear();
            if(predictionLinks!=null)foreach(var link in predictionLinks)if(link)predicted[link]=new Pose(link.position,link.rotation);
            FreshCommand=TestCommands || mapper && mapper.enabled && (mapper.MatchHandDriverAngles?mapper.HasFreshFrame:mapper.Network && DateTime.TryParse(mapper.Network.LastPacketUtc,out var packet) && (DateTime.UtcNow-packet.ToUniversalTime()).TotalSeconds<1);
            PrepareIndexPinchStep(dt);
            MaximumHoldError=0;BlockedClosingEffort=0;BlockingSurface="";float requestedSum=0,acceptedSum=0,commandSum=0;int count=0;
            foreach(var s in joints)
            {
                var m=s.mapping;var b=m.Joint;if(!b)continue;
                float requested=FreshCommand?Mathf.Clamp(m.CurrentTarget,m.LowerLimitDegrees,m.UpperLimitDegrees):s.accepted;
                float closingLimit=Mathf.Abs(m.LowerLimitDegrees)>Mathf.Abs(m.UpperLimitDegrees)?m.LowerLimitDegrees:m.UpperLimitDegrees;
                if(m.Enabled && m.CountsForClosure && Mathf.Abs(closingLimit)>.01f)
                {
                    requestedSum+=Mathf.Clamp01(requested/closingLimit);
                    commandSum+=Mathf.Clamp01((TestCommands?requested:FreshCommand?m.RequestedTarget:s.accepted)/closingLimit);count++;
                }
                int pinchIndex = pinchPreview != null ? Array.IndexOf(pinchPreview.joints, s) : -1;
                if (pinchIndex >= 0) requested = pinchPreview.next[pinchIndex];
                bool opening=Mathf.Abs(requested)<Mathf.Abs(s.accepted);
                float speed=opening?maximumOpeningSpeed:maximumCommandSpeed;
                float step=Mathf.Clamp(requested-s.accepted,-speed*dt,speed*dt);
                if(sand)step*=sand.FingerMobility(b,step/dt,Wa100UdexRealArticulationMapper.AxisVector(m));
                // Predict each small FK rotation against solids/targets before
                // moving the joint's allowed window. Sand is excluded explicitly.
                float actual=ReadAngle(m);
                float next=s.accepted+step;
                if(Mathf.Abs(step)>.0001f && WouldWorsenContact(s,next-actual,pinchIndex))
                {
                    next=s.accepted;BlockedCommands++;if(contact)contact.Pulse();
                    if(FreshCommand && !string.IsNullOrEmpty(BlockingSurface) && Mathf.Abs(closingLimit)>.001f)
                        BlockedClosingEffort=Mathf.Max(BlockedClosingEffort,Mathf.Clamp01((TestCommands?requested:m.RequestedTarget)/closingLimit)-Mathf.Clamp01(next/closingLimit));
                }
                // Keep command intent separate from the accepted physical pose.
                // Overwriting the mapper's smoothing state here loses close effort
                // at contact and can prevent a stable grasp despite enclosure.
                s.accepted=next;
                AdvancePrediction(s,next-actual);
                if(m.Enabled && m.CountsForClosure && Mathf.Abs(closingLimit)>.01f)acceptedSum+=Mathf.Clamp01(next/closingLimit);
                var drive=Wa100UdexRealArticulationMapper.GetDrive(m);
                drive.stiffness=stiffness;drive.damping=damping;drive.forceLimit=forceLimit;
                drive.lowerLimit=Mathf.Max(m.LowerLimitDegrees,next-passiveComplianceDegrees);
                drive.upperLimit=Mathf.Min(m.UpperLimitDegrees,next+passiveComplianceDegrees);
                drive.target=next;drive.targetVelocity=0;
                SetLock(m,ArticulationDofLock.LimitedMotion);Wa100UdexRealArticulationMapper.SetDrive(m,drive);
                if(rigidPositionServo && b.dofCount==1)
                {
                    b.jointPosition=new ArticulationReducedSpace(next*Mathf.Deg2Rad);
                    b.jointVelocity=new ArticulationReducedSpace(0);
                }
                MaximumHoldError=Mathf.Max(MaximumHoldError,Mathf.Abs(actual-next));
            }
            RequestedClosure=count>0?requestedSum/count:0;AcceptedClosure=count>0?acceptedSum/count:0;CommandClosure=count>0?commandSum/count:0;
        }
        bool WouldWorsenContact(State state,float deltaDegrees,int pinchIndex)
        {
            BlockingSurface="";
            var body=state.mapping.Joint;
            var bodyPose=predicted[body.transform];
            Vector3 pivot=bodyPose.position+bodyPose.rotation*Vector3.Scale(body.anchorPosition,body.transform.lossyScale);
            Vector3 axis=bodyPose.rotation*body.anchorRotation*Wa100UdexRealArticulationMapper.AxisVector(state.mapping);
            // Faster servo commands still inspect the swept angular path in small
            // increments; speed increases must not jump through thin obstacles.
            int steps=Mathf.Max(1,Mathf.CeilToInt(Mathf.Abs(deltaDegrees)/.4f));
            // Self contact between the two preview digits is opt-in.
            var opposing = pinchIndex < 0 ? null : pinchPreview.joints[
                pinchIndex < IndexPinchPreview.IndexProximalJoint ? IndexPinchPreview.IndexProximalJoint : 0].shapes;
            foreach(var c in state.shapes)if(c && c.enabled && !c.isTrigger)
            {
                var pose=predicted[c.transform];
                Vector3 centre=pose.position+pose.rotation*(Quaternion.Inverse(c.transform.rotation)*(c.bounds.center-c.transform.position));
                if (opposing != null)
                    foreach (var other in opposing)
                        if (other && other.enabled && !other.isTrigger &&
                            SweptContact(c, pose, other, predicted[other.transform], pivot, axis, deltaDegrees, steps))
                        {
                            BlockingPoint = other.ClosestPoint(centre);
                            BlockingSurface = other.name;
                            return true;
                        }
                float travel=Mathf.Abs(deltaDegrees)*Mathf.Deg2Rad*(Vector3.Distance(pivot,centre)+c.bounds.extents.magnitude);
                int count=Physics.OverlapSphereNonAlloc(centre,c.bounds.extents.magnitude+travel+.002f,nearby,blockedLayers,QueryTriggerInteraction.Ignore);
                if(count==nearby.Length)return true;
                for(int i=0;i<count;i++)
                {
                    var other=nearby[i];
                    if(!other || other==c || sand && other==sand.sand)continue;
                    // Native pairs are ignored while an item is attached (and
                    // until separated on release). That must never disable the
                    // command guard, even after parenting it under the wrist.
                    bool target=other.GetComponentInParent<UnderwaterGraspTarget>();
                    if(!target && (other.transform.IsChildOf(transform) || Physics.GetIgnoreCollision(c,other)))continue;
                    if (SweptContact(c, pose, other, new Pose(other.transform.position, other.transform.rotation),
                        pivot, axis, deltaDegrees, steps))
                    {
                        BlockingPoint=other is MeshCollider mesh && !mesh.convex?other.bounds.ClosestPoint(centre):other.ClosestPoint(centre);
                        BlockingSurface=other.name;
                        return true;
                    }
                }
            }
            return false;
        }
        bool SweptContact(Collider shape, Pose pose, Collider other, Pose otherPose, Vector3 pivot,
            Vector3 axis, float deltaDegrees, int steps)
        {
            Physics.ComputePenetration(shape, pose.position, pose.rotation, other, otherPose.position,
                otherPose.rotation, out _, out float before);
            for (int sample = 1; sample <= steps; sample++)
            {
                var turn = Quaternion.AngleAxis(deltaDegrees * sample / steps, axis);
                Vector3 p = pivot + turn * (pose.position - pivot);
                if (Physics.ComputePenetration(shape, p, turn * pose.rotation, other, otherPose.position,
                    otherPose.rotation, out _, out float after) && after > Mathf.Max(penetrationTolerance, before))
                    return true;
            }
            return false;
        }
        void AdvancePrediction(State state,float deltaDegrees)
        {
            var body=state.mapping.Joint;var pose=predicted[body.transform];
            Vector3 pivot=pose.position+pose.rotation*Vector3.Scale(body.anchorPosition,body.transform.lossyScale);
            Vector3 axis=pose.rotation*body.anchorRotation*Wa100UdexRealArticulationMapper.AxisVector(state.mapping);
            var turn=Quaternion.AngleAxis(deltaDegrees,axis);
            foreach(var child in state.descendants)if(child && predicted.TryGetValue(child,out var current))
                predicted[child]=new Pose(pivot+turn*(current.position-pivot),turn*current.rotation);
        }
        public float Accepted(ArticulationBody b)
        {foreach(var s in joints)if(s.mapping.Joint==b)return s.accepted;return 0;}
        public static float ReadAngle(Wa100UdexRealArticulationMapper.JointMapping m)
        {int index=Wa100UdexRealArticulationMapper.DofIndex(m);return index<m.Joint.dofCount?m.Joint.jointPosition[index]*Mathf.Rad2Deg:0;}
        static ArticulationDofLock GetLock(Wa100UdexRealArticulationMapper.JointMapping m)=>m.Axis==Wa100UdexRealArticulationMapper.DriveAxis.Y?m.Joint.swingYLock:m.Axis==Wa100UdexRealArticulationMapper.DriveAxis.Z?m.Joint.swingZLock:m.Joint.twistLock;
        static void SetLock(Wa100UdexRealArticulationMapper.JointMapping m,ArticulationDofLock value)
        {if(m.Axis==Wa100UdexRealArticulationMapper.DriveAxis.Y)m.Joint.swingYLock=value;else if(m.Axis==Wa100UdexRealArticulationMapper.DriveAxis.Z)m.Joint.swingZLock=value;else m.Joint.twistLock=value;}
        void OnDisable()
        {RestoreDrives();}
        void RestoreDrives()
        {
            foreach(var s in joints)if(s.mapping.Joint){Wa100UdexRealArticulationMapper.SetDrive(s.mapping,s.original);SetLock(s.mapping,s.originalLock);}
            pinchPreview = null;
            joints.Clear();boundMappings=null;
        }
    }
}
