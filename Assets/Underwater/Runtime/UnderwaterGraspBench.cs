using UnityEngine;

namespace UnderwaterBaseline
{
    // Local collision-pair filtering: leave all existing floor/hand layer rules intact.
    [DefaultExecutionOrder(270)]
    public sealed class UnderwaterGraspBench : MonoBehaviour
    {
        public UnderwaterGraspTask task;
        public BoxCollider sand;
        public Collider support;
        public float sandDepth=.06f;
        [Header("Compressible layer approximation (not a DEM soil solver)")]
        public float pressurePerDepth=18000f,viscousPressure=500f;
        public float toolForceBudget=35f,fingerForceBudget=9f,maximumResistance=200f;
        public float visualSurfaceOffset;
        public float LastToolResistance {get;private set;}
        public float LastFingerResistance {get;private set;}
        public float LastInsertionDepth {get;private set;}
        public float SurfaceHeight=>sand?SurfaceAt(sand.bounds.center):0;
        public int IgnoredHandPairs {get;private set;}
        public UnderwaterDeformableSand deformable;
        void Start(){ConfigureFiltering();}
        void OnEnable(){if(Application.isPlaying)ConfigureFiltering();}
        [ContextMenu("Refresh sand / robot collision pairs")]
        public void ConfigureFiltering()
        {
            if(!task || !task.arm || !sand)return;
            IgnoredHandPairs=0;
            foreach(var c in task.arm.GetComponentsInChildren<Collider>(true))
                if(c && c.enabled && !c.GetComponentInParent<UnderwaterGraspTarget>())
                {
                    Physics.IgnoreCollision(c,sand,true);
                    if(deformable && deformable.SurfaceCollider)Physics.IgnoreCollision(c,deformable.SurfaceCollider,true);
                    if(deformable && deformable.sediment)Physics.IgnoreCollision(c,deformable.sediment.support,true);
                    IgnoredHandPairs++;
                }
            if(deformable && deformable.SurfaceCollider)
                foreach(var target in task.targets)if(target && target.GetComponent<Collider>())
                {Physics.IgnoreCollision(target.GetComponent<Collider>(),sand,true);Physics.IgnoreCollision(target.GetComponent<Collider>(),deformable.SurfaceCollider,false);}
            // Query protection sees layer 8 support, but never the layer 11 sand.
            // Targets keep normal collisions with sand and the support below it.
        }

        public float Resistance(float depth,float area,float speed,bool withdrawing)
        {
            return Mathf.Clamp((pressurePerDepth*Mathf.Max(0,depth)+viscousPressure*Mathf.Max(0,speed))*Mathf.Max(0,area)*(withdrawing?.25f:1),0,maximumResistance);
        }
        public float Sample(Bounds shape,Vector3 velocity,out float depth)
        {
            depth=0;if(velocity.sqrMagnitude<1e-10f)return 0;
            return ObserveResistance(shape,velocity,out depth,out _);
        }
        // Read-only observation of the same resistance law used by the motion
        // brake. Static compression may be observed without changing its guards.
        public float ObserveResistance(Bounds shape,Vector3 velocity,out float depth,out float area)
        {
            depth=area=0;
            if(!SandOverlap(shape,out float x,out float z,out float top) || shape.min.y>=top)return 0;
            depth=Mathf.Clamp(top-shape.min.y,0,sandDepth);
            float submergedHeight=Mathf.Min(shape.size.y,depth);
            Vector3 dir=velocity.sqrMagnitude>1e-10f?velocity.normalized:Vector3.up;
            area=Mathf.Abs(dir.y)*x*z+Mathf.Abs(dir.x)*z*submergedHeight+Mathf.Abs(dir.z)*x*submergedHeight;
            return Resistance(depth,area,velocity.magnitude,velocity.y>0);
        }
        public bool TouchesSand(Bounds shape)=>SandOverlap(shape,out _,out _,out _);

        float SurfaceAt(Vector3 position)=>deformable && deformable.sediment?
            deformable.RestHeightAt(position):sand.bounds.max.y+visualSurfaceOffset;

        bool SandOverlap(Bounds shape,out float x,out float z,out float top)
        {
            x=z=top=0;
            if(!sand)return false;
            var sediment=deformable?deformable.sediment:null;
            var volume=sediment?sediment.Footprint:sand.bounds;
            float x0=Mathf.Max(shape.min.x,volume.min.x),x1=Mathf.Min(shape.max.x,volume.max.x);
            float z0=Mathf.Max(shape.min.z,volume.min.z),z1=Mathf.Min(shape.max.z,volume.max.z);
            x=x1-x0;z=z1-z0;
            if(x<=0 || z<=0)return false;
            top=SurfaceAt(new Vector3((x0+x1)*.5f,shape.center.y,(z0+z1)*.5f));
            return shape.min.y<=top && shape.max.y>=(sediment?top-sandDepth:volume.min.y);
        }
        public Vector3 ResistTool(Wa100VisibilityGuard hand,Vector3 velocity,out float force)
        {
            force=0;LastInsertionDepth=0;
            // Each collider belongs to one articulation link; avoid overlapping
            // renderer duplicates and use the physical collision geometry.
            foreach(var c in hand.GetComponentsInChildren<Collider>())if(c.enabled && !c.isTrigger)
            {force+=Sample(c.bounds,velocity,out float depth);LastInsertionDepth=Mathf.Max(depth,LastInsertionDepth);}
            LastToolResistance=force=Mathf.Min(force,maximumResistance);
            return velocity/(1+force/Mathf.Max(1,toolForceBudget));
        }
        public float FingerMobility(ArticulationBody joint,float angularVelocity,Vector3 localAxis=default)
        {
            float force=0;Vector3 pivot=joint.transform.TransformPoint(joint.anchorPosition);
            if(localAxis.sqrMagnitude<.1f)localAxis=Vector3.right;
            Vector3 axis=joint.transform.TransformDirection(joint.anchorRotation*localAxis);
            foreach(var c in joint.GetComponentsInChildren<Collider>())if(c.enabled && !c.isTrigger)
            {
                Vector3 v=Vector3.Cross(axis,c.bounds.center-pivot)*angularVelocity*Mathf.Deg2Rad;
                force+=Sample(c.bounds,v,out float depth);LastInsertionDepth=Mathf.Max(LastInsertionDepth,depth);
            }
            LastFingerResistance=Mathf.Min(force,maximumResistance);
            return 1/(1+LastFingerResistance/Mathf.Max(1,fingerForceBudget));
        }
    }
}
