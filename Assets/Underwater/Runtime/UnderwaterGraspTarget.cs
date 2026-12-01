using System.Collections.Generic;
using UnityEngine;
namespace UnderwaterBaseline
{
    [RequireComponent(typeof(Rigidbody),typeof(BoxCollider))]
    public sealed class UnderwaterGraspTarget : MonoBehaviour
    {
        public enum DriveMode { Attach, MuJoCo }

        public string targetId;public bool seabed;
        [SerializeField] DriveMode driveMode = DriveMode.Attach;
        public DriveMode Mode
        {
            get => driveMode;
            set { driveMode = value; if (Body) SyncDriveMode(); }
        }
        public bool Held => driveMode == DriveMode.Attach ? attached :
            remoteGrip && Time.realtimeSinceStartupAsDouble - lastMuJoCoPose < Wa100MuJoCoObjectBridge.TimeoutSeconds;
        public bool Delivered {get;private set;}
        public float liftedHeight=.12f;
        public Vector3 InitialPosition {get;private set;}
        public int GraspCount {get;private set;}
        public int DeliveryCount {get;private set;}
        public Rigidbody Body {get;private set;}
        public BoxCollider Shape {get;private set;}
        public int PendingHandPairs=>ignoredHand.Count;
        public float ReleasedAt {get;private set;}=-100;
        Transform home;
        bool attached, ownsRemotePose, remoteGrip;
        double lastMuJoCoPose = double.NegativeInfinity;
        Pose remotePose;
        bool localKinematic, localGravity, localDetectCollisions, localShapeEnabled;
        CollisionDetectionMode localDetectionMode;
        struct Pair{public Collider hand;public bool wasIgnored;}
        readonly List<Pair> ignoredHand=new List<Pair>();
        void Awake()
        {
            Body=GetComponent<Rigidbody>();Shape=GetComponent<BoxCollider>();InitialPosition=transform.position;home=transform.parent;
            SyncDriveMode();
        }
        public void Attach(Transform wrist)
        {
            if (Mode != DriveMode.Attach) return;
            attached=true;Delivered=false;GraspCount++;Body.velocity=Body.angularVelocity=Vector3.zero;
            Body.collisionDetectionMode=CollisionDetectionMode.ContinuousSpeculative;Body.isKinematic=true;
            transform.SetParent(wrist,true);
        }
        public void IgnoreRobotContacts(Collider[] robot)
        {
            if (Mode != DriveMode.Attach) return;
            RestorePairs(true);
            foreach(var c in robot)if(c && c!=Shape && !c.transform.IsChildOf(transform))
            {
                ignoredHand.Add(new Pair{hand=c,wasIgnored=Physics.GetIgnoreCollision(c,Shape)});
                Physics.IgnoreCollision(c,Shape,true);
            }
        }
        public void Release()
        {
            if (Mode == DriveMode.Attach) ReleaseAttachment();
        }
        void ReleaseAttachment()
        {
            attached=false;ReleasedAt=Time.unscaledTime;transform.SetParent(home,true);
            Shape.enabled=true;Shape.isTrigger=false;Body.detectCollisions=true;
            Body.isKinematic=false;Body.useGravity=true;Body.constraints=RigidbodyConstraints.None;
            Body.collisionDetectionMode=CollisionDetectionMode.ContinuousDynamic;
            Body.velocity=Body.angularVelocity=Vector3.zero;Body.WakeUp();
            // Environment/sand collision is always enabled. Restore each temporary
            // robot pair only after that shape has cleared the released item, so
            // embedded fingers cannot trap or explosively eject it on opening.
            RestorePairs(false);
        }
        void FixedUpdate()
        {
            SyncDriveMode();
            if (Mode == DriveMode.Attach && !attached && ignoredHand.Count > 0) RestorePairs(false);
        }

        void LateUpdate()
        {
            if (ownsRemotePose && Mode == DriveMode.MuJoCo)
                transform.SetPositionAndRotation(remotePose.position, remotePose.rotation);
        }

        internal void ApplyMuJoCoPose(Pose pose, float[] fingertipForces, double receivedAt)
        {
            if (Mode != DriveMode.MuJoCo) return;
            SyncDriveMode();
            const float contactThresholdN = 0.1f;
            bool gripping = false;
            if (fingertipForces != null && fingertipForces[0] >= contactThresholdN)
            {
                for (int i = 1; i < fingertipForces.Length; i++)
                    gripping |= fingertipForces[i] >= contactThresholdN;
            }
            if (gripping && !Held) { GraspCount++; Delivered = false; }
            remoteGrip = gripping;
            lastMuJoCoPose = receivedAt;
            remotePose = pose;
            transform.SetPositionAndRotation(pose.position, pose.rotation);
        }

        void SyncDriveMode()
        {
            if (Mode == DriveMode.Attach)
            {
                RestoreLocalPhysics();
                return;
            }
            if (ownsRemotePose) return;
            if (attached) ReleaseAttachment();
            RestorePairs(true);

            localKinematic = Body.isKinematic;
            localGravity = Body.useGravity;
            localDetectCollisions = Body.detectCollisions;
            localDetectionMode = Body.collisionDetectionMode;
            localShapeEnabled = Shape.enabled;
            if (!Body.isKinematic) Body.velocity = Body.angularVelocity = Vector3.zero;
            Body.collisionDetectionMode = CollisionDetectionMode.Discrete;
            Body.isKinematic = true;
            Body.useGravity = false;
            Body.detectCollisions = false;
            Shape.enabled = false;
            remotePose = new Pose(transform.position, transform.rotation);
            ownsRemotePose = true;
        }

        void RestoreLocalPhysics()
        {
            if (!ownsRemotePose) return;
            ownsRemotePose = remoteGrip = false;
            lastMuJoCoPose = double.NegativeInfinity;
            Body.isKinematic = localKinematic;
            Body.useGravity = localGravity;
            Body.detectCollisions = localDetectCollisions;
            Body.collisionDetectionMode = localDetectionMode;
            Shape.enabled = localShapeEnabled;
        }

        void RestorePairs(bool force)
        {
            if(!Shape)return;
            for(int i=ignoredHand.Count-1;i>=0;i--)
            {
                var pair=ignoredHand[i];var c=pair.hand;
                if(!c){ignoredHand.RemoveAt(i);continue;}
                bool clear=force || !c.enabled || !c.gameObject.activeInHierarchy;
                if(!clear)
                {
                    var padded=Shape.bounds;padded.Expand(.008f);
                    clear=!padded.Intersects(c.bounds);
                    // ClosestPoint does not support imported non-convex meshes.
                    // Their conservative bounds suffice once the dropped object
                    // clears the robot; primitive/convex digits use exact gaps.
                    bool convex=c is BoxCollider || c is SphereCollider || c is CapsuleCollider || c is MeshCollider mesh && mesh.convex;
                    if(!clear && convex)
                    {
                        bool overlap=Physics.ComputePenetration(Shape,Shape.transform.position,Shape.transform.rotation,c,c.transform.position,c.transform.rotation,out _,out _);
                        Vector3 p=c.ClosestPoint(Shape.bounds.center),q=Shape.ClosestPoint(p);
                        clear=!overlap && Vector3.Distance(p,q)>.004f;
                    }
                }
                if(clear){Physics.IgnoreCollision(c,Shape,pair.wasIgnored);ignoredHand.RemoveAt(i);}
            }
        }
        void OnDisable()
        {
            RestorePairs(true);
            if (Body && Shape) RestoreLocalPhysics();
        }
        public void MarkDelivered(){if(!Held&&!Delivered){Delivered=true;DeliveryCount++;}}
    }
}
