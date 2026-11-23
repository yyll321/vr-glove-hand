using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEditor.XR.Management;
using UnityEngine;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterTeleopAcceptanceChecks
    {
        const string Key = "Underwater.TeleopAcceptance";
        static UnderwaterTeleopAcceptanceChecks()
        {
            EditorApplication.playModeStateChanged += state => {
                if (state == PlayModeStateChange.EnteredPlayMode && SessionState.GetBool(Key, false))
                    new GameObject("Task 1 software regression").AddComponent<UnderwaterTeleopAcceptanceProbe>();
                if (state == PlayModeStateChange.EnteredEditMode && SessionState.GetBool(Key, false))
                {
                    SessionState.EraseBool(Key);
                    if (Application.isBatchMode)
                    {
                        var xr = XRGeneralSettingsPerBuildTarget.XRGeneralSettingsForBuildTarget(BuildTargetGroup.Standalone);
                        if (xr) xr.InitManagerOnStart = SessionState.GetBool(Key + ".xr", true);
                        EditorApplication.delayCall += () => EditorApplication.Exit(SessionState.GetInt(Key + ".exit", 1));
                    }
                }
            };
        }
        [MenuItem("Tools/Underwater/Task 1/Run software regression")]
        public static void Run()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play first.");
            if (UnityEngine.SceneManagement.SceneManager.GetActiveScene().path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open UnderwaterRadarSurveyEditable before this regression.");
            SessionState.SetString(Key + ".phase", "after");
            SessionState.SetBool(Key, true);
            UnderwaterPhysicsTestMode.Enter();
        }
        public static void RunBatch()
        {
            string[] args = Environment.GetCommandLineArgs();
            int index = Array.IndexOf(args, "-acceptancePhase");
            SessionState.SetString(Key + ".phase", index >= 0 && index + 1 < args.Length ? args[index + 1] : "after");
            var xr = XRGeneralSettingsPerBuildTarget.XRGeneralSettingsForBuildTarget(BuildTargetGroup.Standalone);
            SessionState.SetBool(Key + ".xr", xr && xr.InitManagerOnStart);
            if (xr) xr.InitManagerOnStart = false; // In-memory only; headless tests do not start PICO.
            EditorSceneManager.OpenScene(UnderwaterRadarSurveyTools.ScenePath);
            foreach (var console in Object.FindObjectsOfType<UnderwaterTaskConsole>()) console.enabled = false;
            foreach (var camera in Object.FindObjectsOfType<Camera>()) camera.enabled = false;
            SessionState.SetBool(Key, true);
            EditorApplication.isPlaying = true;
        }
        internal static void Finish(bool passed)
        {
            SessionState.SetInt(Key + ".exit", passed ? 0 : 1);
            EditorApplication.isPlaying = false;
        }
        internal static string Phase => SessionState.GetString(Key + ".phase", "after");
    }

    public sealed class UnderwaterTeleopAcceptanceProbe : MonoBehaviour
    {
        [Serializable] public class PathRow
        {
            public string area, axis;
            public Vector3 requested, wristDelta, palmDelta, controlDelta;
            public float maximumPalmCrossTrack, maximumControlCrossTrack, finalError, maximumBackwardsStep, stoppedMotion;
            public float referenceResidual;
        }
        [Serializable] public class Report
        {
            public string utc, phase, scope = "Synthetic software regression; wearer acceptance is pending.";
            public bool passed;
            public string[] checks, failures;
            public PathRow[] paths;
        }
        readonly List<string> checks = new List<string>(), failures = new List<string>();
        readonly List<PathRow> paths = new List<PathRow>();
        void Awake()
        {
            if (!Application.isBatchMode) return;
            // The production console explicitly calls Camera.Render, which URP
            // cannot submit to the null graphics device used by -nographics.
            foreach (var console in Object.FindObjectsOfType<UnderwaterTaskConsole>()) console.enabled = false;
            foreach (var camera in Object.FindObjectsOfType<Camera>()) camera.enabled = false;
        }
        void Check(bool ok, string message) { (ok ? checks : failures).Add(message); }
        IEnumerator Start()
        {
            try
            {
                foreach (var motor in Object.FindObjectsOfType<UnderwaterMotor>()) motor.enabled = false;
                var tasks = Object.FindObjectsOfType<UnderwaterGraspTask>();
                if (tasks.Length != 2) throw new InvalidOperationException("Both regional tasks must be present; no scene checks may be skipped.");
                foreach (var task in tasks)
                {
                    task.enabled = false; task.glove.enabled = false;
                    var arm = task.arm; arm.enabled = false; arm.ResolveBindings();
                    foreach (var legacy in arm.PreviousControllers) if (legacy) legacy.enabled = false;
                    TestPaths(task);
                }
                TestMapping();
                TestLayerCoverage();
                TestFingerGuard(false);
                TestFingerGuard(true);
                TestComposedFingers();
            }
            catch (Exception e) { failures.Add(e.ToString()); Debug.LogException(e); }
            string folder = "Logs/TeleopAcceptance/" + UnderwaterTeleopAcceptanceChecks.Phase;
            Directory.CreateDirectory(folder);
            File.WriteAllText(folder + "/results.json", JsonUtility.ToJson(new Report {
                utc = DateTime.UtcNow.ToString("O"), phase = UnderwaterTeleopAcceptanceChecks.Phase,
                passed = failures.Count == 0, checks = checks.ToArray(), failures = failures.ToArray(), paths = paths.ToArray()
            }, true));
            Debug.Log($"[Task1 regression] {checks.Count} passed, {failures.Count} failed. {folder}/results.json");
            UnderwaterTeleopAcceptanceChecks.Finish(failures.Count == 0);
            yield break;
        }
        static Vector3 ControlPoint(PicoArmPoseDriver arm)
        {
            var property = typeof(PicoArmPoseDriver).GetProperty("ControlledPosition");
            return property == null ? arm.Wrist.position : (Vector3)property.GetValue(arm);
        }
        void TestPaths(UnderwaterGraspTask task)
        {
            var arm = task.arm; var map = arm.MasterSlave;
            Quaternion[] saved = arm.Joints.Select(j => j.localRotation).ToArray();
            var oldMode = map.mode; var sand = map.sand; bool protect = arm.PreventSurfacePenetration;
            map.sand = null; arm.PreventSurfacePenetration = false;
            // Native mounted articulation may publish on the next physics tick.
            // Capture the calibrated palm offset once, then evaluate candidate FK
            // directly from the wrist, rather than a stale articulation Transform.
            arm.Contact.Hand.SyncMountedRoot();
            Vector3 palmOffset = arm.Wrist.InverseTransformPoint(task.PalmPoint);
            try
            {
                for (int axis = 0; axis < 3; axis++) foreach (int sign in new[] { -1, 1 })
                {
                    for (int j = 0; j < 4; j++) arm.Joints[j].localRotation = saved[j];
                    arm.ApplyControllerPose(Vector3.zero, Quaternion.identity, false, 1f / 90);
                    map.mode = UnderwaterMasterSlaveMapper.Mode.Position;
                    Vector3 p0 = arm.Wrist.TransformPoint(palmOffset), w0 = arm.Wrist.position, c0 = ControlPoint(arm);
                    Vector3 direction = arm.TrackingOrigin.rotation * (axis == 0 ? Vector3.right : axis == 1 ? Vector3.up : Vector3.forward) * sign;
                    var row = new PathRow { area = arm.name, axis = "XYZ"[axis] + (sign < 0 ? "-" : "+") };
                    Vector3 input = new Vector3(.2f, 1.1f, .4f), previous = c0;
                    arm.ApplyControllerPose(input, Quaternion.identity, true, 1f / 90);
                    for (int f = 0; f < 540; f++)
                    {
                        Vector3 delta = Vector3.zero; delta[axis] = sign * .08f * Mathf.Min(1, f / 180f);
                        arm.ApplyControllerPose(input + delta, Quaternion.identity, true, 1f / 90);
                        Vector3 palm = arm.Wrist.TransformPoint(palmOffset), control = ControlPoint(arm);
                        row.maximumPalmCrossTrack = Mathf.Max(row.maximumPalmCrossTrack, Vector3.ProjectOnPlane(palm - p0, direction).magnitude);
                        row.maximumControlCrossTrack = Mathf.Max(row.maximumControlCrossTrack, Vector3.ProjectOnPlane(control - c0, direction).magnitude);
                        row.maximumBackwardsStep = Mathf.Max(row.maximumBackwardsStep, -Vector3.Dot(control - previous, direction)); previous = control;
                    }
                    row.requested = direction * ((.08f - map.deadZoneMetres[axis]) / (map.masterHalfRange[axis] - map.deadZoneMetres[axis]) * map.slavePositionRange[axis]);
                    row.wristDelta = arm.Wrist.position - w0; row.palmDelta = arm.Wrist.TransformPoint(palmOffset) - p0; row.controlDelta = ControlPoint(arm) - c0;
                    row.finalError = Vector3.Distance(row.controlDelta, row.requested);
                    Vector3 held = ControlPoint(arm);
                    arm.ApplyControllerPose(input, Quaternion.identity, false, 1f / 90);
                    for (int f = 0; f < 90; f++) arm.ApplyControllerPose(input + Vector3.one * .15f, Quaternion.Euler(30, 40, 10), false, 1f / 90);
                    row.stoppedMotion = Vector3.Distance(ControlPoint(arm), held); paths.Add(row);
                    // Separately solve the same goal without the velocity limiter.
                    // An unreachable command must hold predictably; it cannot be
                    // assessed as if this 4-DOF chain had an unlimited workspace.
                    for (int j = 0; j < 4; j++) arm.Joints[j].localRotation = saved[j];
                    var flags=System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic;
                    for(int f=0;f<180;f++)
                    {
                        typeof(PicoArmPoseDriver).GetMethod("CaptureJointState",flags).Invoke(arm,null);
                        typeof(PicoArmPoseDriver).GetMethod("SolvePosition",flags).Invoke(arm,new object[]{c0+row.requested,.05f});
                    }
                    row.referenceResidual=Vector3.Distance(ControlPoint(arm),c0+row.requested);
                    bool referenceReachable=row.referenceResidual<.002f || row.finalError<.002f;
                    Check((!referenceReachable || row.finalError < .002f) && row.maximumControlCrossTrack < .002f,
                        arm.name + " " + row.axis + (referenceReachable?": reachable controlled point error/cross-track < 2 mm":": reference IK also limited; bounded cross-track < 2 mm, residual="+row.referenceResidual.ToString("F6")));
                    Check(row.maximumPalmCrossTrack < .002f, arm.name + " " + row.axis + ": palm cross-track < 2 mm (" + row.maximumPalmCrossTrack.ToString("F6") + " m)");
                    Check(row.stoppedMotion < .00001f, arm.name + " " + row.axis + ": releasing Grip holds pose");
                }
            }
            finally
            {
                for (int j = 0; j < 4; j++) arm.Joints[j].localRotation = saved[j];
                arm.ApplyControllerPose(Vector3.zero, Quaternion.identity, false, 1f / 90);
                map.mode = oldMode; map.sand = sand; arm.PreventSurfacePenetration = protect; arm.Contact.Hand.SyncMountedRoot();
            }
        }
        void TestMapping()
        {
            var go = new GameObject("Mapping fixture"); var map = go.AddComponent<UnderwaterMasterSlaveMapper>(); map.recordTelemetry = false;
            Check(map.mode == UnderwaterMasterSlaveMapper.Mode.Position, "New mapper defaults to explicit position control");
            map.mode = UnderwaterMasterSlaveMapper.Mode.Position;
            foreach (float dt in new[] { 1f / 72, 1f / 90, 1f / 120 })
            {
                map.Begin(Vector3.zero, Vector3.zero, Quaternion.identity);
                Vector3 actual = Vector3.zero, previous = Vector3.zero; float acceleration = 0, speed = 0;
                for (int f = 0; f < 720; f++)
                {
                    actual = map.Step(Vector3.right * .08f, actual, dt);
                    speed = Mathf.Max(speed, map.Velocity.magnitude); acceleration = Mathf.Max(acceleration, (map.Velocity - previous).magnitude / dt); previous = map.Velocity;
                }
                float expected = (.08f - map.deadZoneMetres.x) / (map.masterHalfRange.x - map.deadZoneMetres.x) * map.slavePositionRange.x;
                Check(Mathf.Abs(actual.x - expected) < .0001f && speed <= map.fineMaxSpeed + .0001f && acceleration <= map.fineMaxAcceleration + .001f, $"Position setpoint settles; speed/acceleration limits at {1 / dt:F0} Hz");
            }
            Destroy(go);
        }
        void TestLayerCoverage()
        {
            var root = new GameObject("Guard fixture"); root.transform.position = new Vector3(300, 10, 0);
            var arm = root.AddComponent<PicoArmPoseDriver>(); var shape = GameObject.CreatePrimitive(PrimitiveType.Cube);
            shape.transform.SetParent(root.transform, false); shape.transform.localScale = Vector3.one * .02f;
            var hand = shape.AddComponent<Wa100VisibilityGuard>(); hand.DisableColliders = false; shape.GetComponent<Collider>().enabled = true;
            arm.Joints = new[] { shape.transform }; arm.Wrist = shape.transform;
            var contact = root.AddComponent<Wa100SurfaceContact>(); contact.Arm = arm; contact.Hand = hand; arm.Contact = contact;
            var guard = root.AddComponent<UnderwaterArmSurfaceGuard>(); guard.arm = arm; guard.protectedRoot = shape.transform;
            var obstacle = new GameObject("Layer 10 target fixture"); obstacle.layer = 10; var box = obstacle.AddComponent<BoxCollider>(); box.size = Vector3.one * .02f;
            try
            {
                obstacle.transform.position = shape.transform.position; Physics.SyncTransforms(); contact.Rebuild(); contact.BeginMotion();
                Check(contact.Blocked(arm.Wrist.position, arm.Wrist.rotation), "Palm/hand overlap guard includes layer 10 targets");
                obstacle.transform.position = root.transform.position + Vector3.right * .05f; Physics.SyncTransforms(); contact.BeginMotion();
                Check(contact.SweepBlocked(arm.Wrist.position, arm.Wrist.rotation, arm.Wrist.position + Vector3.right * .1f), "Hand sweep includes layer 10 targets");
                guard.BeginMotion(); shape.transform.position += Vector3.right * .05f;
                Check(guard.RejectStep(), "Whole-arm guard includes layer 10 targets");
                shape.transform.localPosition = Vector3.zero; obstacle.layer = 11; obstacle.transform.position = shape.transform.position; Physics.SyncTransforms(); contact.BeginMotion();
                Check(!contact.Blocked(arm.Wrist.position, arm.Wrist.rotation), "Soft sand layer remains excluded");
                obstacle.layer = 8; Physics.SyncTransforms(); contact.BeginMotion();
                Check(contact.Blocked(arm.Wrist.position, arm.Wrist.rotation), "Hard ground layer remains protected");
            }
            finally { Destroy(root); Destroy(obstacle); }
        }
        static ArticulationBody Hinge(Transform parent,string name)
        {
            var go=new GameObject(name);go.transform.SetParent(parent,false);
            var joint=go.AddComponent<ArticulationBody>();joint.useGravity=false;
            joint.jointType=ArticulationJointType.RevoluteJoint; joint.twistLock=ArticulationDofLock.LimitedMotion;
            joint.matchAnchors=false;joint.anchorPosition=joint.parentAnchorPosition=Vector3.zero;
            joint.anchorRotation=joint.parentAnchorRotation=Quaternion.identity;
            joint.xDrive=new ArticulationDrive{lowerLimit=0,upperLimit=90,stiffness=30000,damping=220,forceLimit=180};
            return joint;
        }
        static Wa100UdexRealArticulationMapper.JointMapping Mapping(ArticulationBody joint,float goal)
        {
            return new Wa100UdexRealArticulationMapper.JointMapping{Joint=joint,Axis=Wa100UdexRealArticulationMapper.DriveAxis.X,
                LowerLimitDegrees=0,UpperLimitDegrees=90,CurrentTarget=goal,RequestedTarget=goal};
        }
        void TestFingerGuard(bool held)
        {
            var simulationMode=Physics.simulationMode;Physics.simulationMode=SimulationMode.Script;
            var root=new GameObject("Finger fixture "+held);root.transform.position=new Vector3(400+(held?2:0),10,0);
            root.SetActive(false);
            var rootBody=root.AddComponent<ArticulationBody>();rootBody.immovable=true;rootBody.useGravity=false;
            var finger=Hinge(root.transform,"Closing finger");var digit=finger.gameObject.AddComponent<BoxCollider>();
            digit.center=Vector3.up*.05f;digit.size=new Vector3(.014f,.08f,.014f);
            var item=new GameObject("Target fixture "+held);item.layer=10;var target=item.AddComponent<UnderwaterGraspTarget>();
            target.Shape.size=Vector3.one*.02f;target.Body.isKinematic=true;
            Vector3 start=root.transform.position+Quaternion.AngleAxis(35,Vector3.right)*(Vector3.up*.065f);
            item.transform.position=start;
            var ground=new GameObject("Release floor");ground.layer=8;var floor=ground.AddComponent<BoxCollider>();
            ground.transform.position=root.transform.position+Vector3.down*.2f;floor.size=new Vector3(.5f,.05f,.5f);
            var mapper=root.AddComponent<Wa100UdexRealArticulationMapper>();mapper.enabled=false;mapper.AutoBindJoints=false;mapper.AutoFindNetwork=false;
            var command=Mapping(finger,60);mapper.JointMappings=new[]{command};
            var hold=root.AddComponent<Wa100JointPoseHold>();hold.enabled=false;hold.mapper=mapper;hold.TestCommands=true;
            hold.maximumCommandSpeed=150;hold.maximumOpeningSpeed=200;
            try
            {
                root.SetActive(true);
                rootBody.immovable=true;rootBody.useGravity=false;finger.useGravity=false;
                Physics.SyncTransforms();Physics.Simulate(.001f);hold.Initialize();
                Check(finger.dofCount==1,"Finger fixture has one native DOF; actual="+finger.dofCount);
                Debug.Log($"[Finger fixture] held={held}, anchor={finger.anchorPosition:F5}, rotation={finger.anchorRotation.eulerAngles:F3}, centre={digit.bounds.center-root.transform.position:F5}, target={item.transform.position-root.transform.position:F5}, shapes={finger.GetComponentsInChildren<Collider>().Length}");
                Check(Physics.ComputePenetration(digit,finger.transform.position,Quaternion.AngleAxis(35,Vector3.right),target.Shape,item.transform.position,item.transform.rotation,out _,out _),"Fixture target intersects future 35-degree finger pose");
                for(int cycle=0;cycle<3;cycle++)
                {
                    target.Body.isKinematic=true;item.transform.position=start;
                    if(held){target.Attach(root.transform);target.IgnoreRobotContacts(new Collider[]{digit});}
                    Physics.SyncTransforms();float worst=0;int blocked=hold.BlockedCommands;
                    command.CurrentTarget=60;
                    for(int f=0;f<150;f++)
                    {
                        hold.Tick(1f/90);Physics.Simulate(1f/90);
                        if(cycle==0 && f<3)Debug.Log($"[Finger fixture step] held={held} f={f} root={root.transform.position:F5} rotation={root.transform.rotation.eulerAngles:F3} immovable={rootBody.immovable}, target={item.transform.position:F5}, body={target.Body.position:F5}, kin={target.Body.isKinematic}, collider={digit.enabled}/{target.Shape.enabled}/{target.Shape.isTrigger}, targetAngle={hold.Accepted(finger)}");
                        Physics.ComputePenetration(digit,digit.transform.position,digit.transform.rotation,target.Shape,item.transform.position,item.transform.rotation,out _,out float depth);
                        worst=Mathf.Max(worst,depth);
                    }
                    Check(hold.BlockedCommands>blocked && worst<.0008f && hold.Accepted(finger)<35,
                        $"{(held?"Attached ignored-pair":"Unheld")} target cycle {cycle+1}: closing guard blocks; max depth={worst:F6} m, accepted={hold.Accepted(finger):F3}, rejected={hold.BlockedCommands-blocked}, dof={finger.dofCount}");
                    if(cycle==0)Debug.Log($"[Finger fixture final] centre={digit.bounds.center-root.transform.position:F5}, target={item.transform.position-root.transform.position:F5}, axis={finger.transform.TransformDirection(finger.anchorRotation*Vector3.right):F3}, nearby={Physics.OverlapSphere(digit.bounds.center,.12f,(1<<8)|(1<<10)).Length}");
                    float accepted=hold.Accepted(finger);
                    for(int f=0;f<300;f++){hold.Tick(1f/90);Physics.Simulate(1f/90);}
                    Check(hold.Accepted(finger)<=accepted+.001f,"Sustained closing does not creep farther through target");
                    command.CurrentTarget=0;
                    for(int f=0;f<60;f++){hold.Tick(1f/90);Physics.Simulate(1f/90);}
                    Check(hold.Accepted(finger)<.01f,"Opening can withdraw from target contact");
                    target.Release();
                    for(int f=0;f<300;f++){Physics.Simulate(1f/90);target.SendMessage("FixedUpdate",SendMessageOptions.DontRequireReceiver);}
                    Physics.SyncTransforms();
                    float clearance=target.Shape.bounds.min.y-floor.bounds.max.y;
                    Check(Mathf.Abs(clearance)<.005f && target.Body.velocity.magnitude<.02f && target.PendingHandPairs==0,
                        $"Release fixture cycle {cycle+1}: gravity/CCD land and restore pairs, gap={clearance:F6} m (not a natural-grasp trial)");
                }
            }
            finally {Physics.simulationMode=simulationMode;Destroy(root);Destroy(item);Destroy(ground);}
        }
        void TestComposedFingers()
        {
            var simulationMode=Physics.simulationMode;Physics.simulationMode=SimulationMode.Script;
            var root=new GameObject("Composed finger fixture");root.transform.position=new Vector3(410,10,0);
            root.SetActive(false);
            var body=root.AddComponent<ArticulationBody>();body.immovable=true;body.useGravity=false;
            var first=Hinge(root.transform,"Proximal");var second=Hinge(first.transform,"Distal");
            var tip=second.gameObject.AddComponent<BoxCollider>();tip.center=Vector3.up*.2f;tip.size=Vector3.one*.001f;
            var obstacle=new GameObject("Thin composed-path obstacle");obstacle.layer=8;var box=obstacle.AddComponent<BoxCollider>();box.size=Vector3.one*.001f;
            obstacle.transform.position=root.transform.position+Quaternion.AngleAxis(2.4f,Vector3.right)*(Vector3.up*.2f);
            var mapper=root.AddComponent<Wa100UdexRealArticulationMapper>();mapper.enabled=false;mapper.AutoBindJoints=false;mapper.AutoFindNetwork=false;
            mapper.JointMappings=new[]{Mapping(first,1.2f),Mapping(second,1.2f)};
            var hold=root.AddComponent<Wa100JointPoseHold>();hold.enabled=false;hold.mapper=mapper;hold.TestCommands=true;
            hold.maximumCommandSpeed=150;hold.penetrationTolerance=.00005f;
            try
            {
                root.SetActive(true);
                body.immovable=true;body.useGravity=false;first.useGravity=second.useGravity=false;
                Physics.SyncTransforms();Physics.Simulate(.001f);hold.Tick(1f/90);
                Check(hold.BlockedCommands>0 && hold.Accepted(first)>1 && hold.Accepted(second)<.01f,
                    $"Two individually clear joint rotations cannot combine into a fingertip penetration in one tick: dof={first.dofCount}/{second.dofCount}, accepted={hold.Accepted(first):F4}/{hold.Accepted(second):F4}, blocked={hold.BlockedCommands}");
            }
            finally {Physics.simulationMode=simulationMode;Destroy(root);Destroy(obstacle);}
        }
    }
}
