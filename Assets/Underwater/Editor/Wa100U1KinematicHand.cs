using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;
using NumericsQuaternion = System.Numerics.Quaternion;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline
{
    sealed class Wa100U1KinematicHand : IDisposable
    {
        struct Joint
        {
            public Transform Visual;
            public NumericsQuaternion Rest, ChildAnchor;
            public Vector3 LocalAnchor, ParentAnchor;

            public void SetDegrees(double degrees)
            {
                var rotation = Wa100U1Rotation.Apply(Rest, ChildAnchor, degrees);
                Visual.localRotation = new Quaternion(rotation.X, rotation.Y, rotation.Z, rotation.W);
                Visual.localPosition = ParentAnchor - Visual.localRotation * Vector3.Scale(LocalAnchor, Visual.localScale);
            }

            public double ReadDegrees() => Wa100U1Rotation.ReadDegrees(Rest, ChildAnchor, Convert(Visual.localRotation));

            internal static NumericsQuaternion Convert(Quaternion q) => new NumericsQuaternion(q.x, q.y, q.z, q.w);
        }

        [Serializable]
        internal sealed class Angle
        {
            public string mujoco_joint, unity_joint;
            public double mujoco_rad, mujoco_deg, expected_unity_deg, unity_deg, error_deg;
        }

        [Serializable]
        internal sealed class Comparison
        {
            public string status, pose, hand, pitch_status = "unmapped";
            public double sim_time_s, max_error_deg, pitch_deg;
            public long step;
            public bool kinematic, source_physics_disabled, pitch_mapping_disabled;
            public Angle[] joints;

            public string Format()
            {
                var text = new StringBuilder($"U1 {hand} | {pose} | step {step}\n");
                text.AppendLine("MuJoCo joint         Unity joint           MuJoCo rad     MuJoCo deg    Unity target    Unity readback    Error deg");
                foreach (var axis in joints)
                    text.AppendLine(string.Format(CultureInfo.InvariantCulture,
                        "{0,-20} {1,-20} {2,12:F8} {3,13:F6} {4,14:F6} {5,16:F6} {6,12:F8}", axis.mujoco_joint,
                        axis.unity_joint, axis.mujoco_rad, axis.mujoco_deg, axis.expected_unity_deg, axis.unity_deg, axis.error_deg));
                text.AppendLine(FormattableString.Invariant($"{Wa100U1JointMap.Pitch}: {pitch_status}, {pitch_deg:F6} deg"));
                text.AppendLine(FormattableString.Invariant($"Maximum error: {max_error_deg:F8} deg (required <0.1 deg) | {status}"));
                return text.ToString();
            }
        }

        readonly Wa100UdexRealArticulationMapper source;
        readonly Wa100U1JointMap mapping;
        readonly Wa100UdexRealArticulationMapper.JointMapping sourcePitch;
        readonly bool pitchWasEnabled, pitchCountedForClosure;
        readonly Joint[] joints = new Joint[Wa100U1JointMap.JointCount];
        readonly Dictionary<Transform, Transform> visuals = new Dictionary<Transform, Transform>();
        readonly string sceneHandPath;
        Joint pitch;
        GameObject visualRoot;
        Rigidbody rigidbody;
        bool sourceDisabled;

        internal bool Available => source && visualRoot;
        internal Transform DisplayRoot => visualRoot.transform;
        internal Transform DisplayFor(Transform original) => visuals[original];

        internal Wa100U1KinematicHand(Wa100UdexRealArticulationMapper source, Wa100U1JointMap map)
        {
            this.source = source ? source : throw new ArgumentNullException(nameof(source));
            mapping = map;
            if (!source.gameObject.activeSelf || source.JointMappings == null)
                throw new InvalidOperationException("Select the authored WA100 hand with its articulation mapping.");
            var path = new Stack<string>();
            for (Transform node = source.transform; node; node = node.parent) path.Push(node.name);
            sceneHandPath = string.Join("/", path);

            var byName = new Dictionary<string, Wa100UdexRealArticulationMapper.JointMapping>(StringComparer.Ordinal);
            foreach (var joint in source.JointMappings)
                if (joint != null && joint.Joint) byName.Add(joint.JointName, joint);
            sourcePitch = byName[Wa100U1JointMap.Pitch];
            pitchWasEnabled = sourcePitch.Enabled;
            pitchCountedForClosure = sourcePitch.CountsForClosure;
            try
            {
                visualRoot = new GameObject("WA100 U1 kinematic display") { hideFlags = HideFlags.DontSave };
                visualRoot.SetActive(false);
                CopyVisuals(source.transform, visualRoot.transform, source.transform.parent, visuals);
                if (visualRoot.GetComponentsInChildren<MeshRenderer>(true).Length == 0)
                    throw new InvalidOperationException("The selected WA100 has no display meshes.");
                for (int i = 0; i < joints.Length; i++)
                    joints[i] = Bind(byName[map.Mapped[i].Unity], visuals);
                pitch = Bind(sourcePitch, visuals); // Keep the neutral pivot for the remaining thumb hierarchy.

                rigidbody = visualRoot.AddComponent<Rigidbody>();
                rigidbody.isKinematic = true;
                rigidbody.useGravity = false;
                rigidbody.detectCollisions = false;
                rigidbody.interpolation = RigidbodyInterpolation.None;
                sourcePitch.Enabled = false;
                sourcePitch.CountsForClosure = false;
                sourceDisabled = true;
                // The original hierarchy retains its bodies and scripts. While inactive they cannot drive or collide.
                source.gameObject.SetActive(false);
                visualRoot.SetActive(true);
            }
            catch
            {
                Dispose();
                throw;
            }
        }

        static Joint Bind(Wa100UdexRealArticulationMapper.JointMapping mapping, Dictionary<Transform, Transform> visuals)
        {
            var body = mapping.Joint;
            if (mapping.Axis != Wa100UdexRealArticulationMapper.DriveAxis.X ||
                body.jointType != ArticulationJointType.RevoluteJoint || !body.transform.parent ||
                !body.transform.parent.GetComponent<ArticulationBody>())
                throw new InvalidOperationException($"{mapping.JointName} is not a bound X-axis WA100 hinge.");
            var anchor = Joint.Convert(body.anchorRotation);
            var joint = new Joint
            {
                Visual = visuals[body.transform],
                ChildAnchor = anchor,
                Rest = Wa100U1Rotation.Rest(Joint.Convert(body.parentAnchorRotation), anchor),
                ParentAnchor = body.parentAnchorPosition,
                LocalAnchor = body.anchorPosition
            };
            joint.SetDegrees(0);
            return joint;
        }

        static void CopyVisuals(Transform original, Transform copy, Transform parent, Dictionary<Transform, Transform> visuals)
        {
            copy.SetParent(parent, false);
            copy.SetLocalPositionAndRotation(original.localPosition, original.localRotation);
            copy.localScale = original.localScale;
            copy.gameObject.layer = original.gameObject.layer;
            visuals.Add(original, copy);
            var mesh = original.GetComponent<MeshFilter>();
            var renderer = original.GetComponent<MeshRenderer>();
            if (mesh && mesh.sharedMesh && renderer)
            {
                copy.gameObject.AddComponent<MeshFilter>().sharedMesh = mesh.sharedMesh;
                var visible = copy.gameObject.AddComponent<MeshRenderer>();
                visible.sharedMaterials = renderer.sharedMaterials;
                visible.enabled = renderer.enabled;
                visible.shadowCastingMode = renderer.shadowCastingMode;
                visible.receiveShadows = renderer.receiveShadows;
            }
            foreach (Transform child in original)
            {
                var node = new GameObject(child.name) { hideFlags = HideFlags.DontSave };
                node.SetActive(child.gameObject.activeSelf);
                CopyVisuals(child, node.transform, copy, visuals);
            }
        }

        internal void Apply(Wa100U1Frame frame)
        {
            for (int i = 0; i < joints.Length; i++) joints[i].SetDegrees(mapping.UnityDegrees(frame, i));
        }

        internal Comparison Compare(Wa100U1Frame frame)
        {
            var output = new Comparison
            {
                hand = sceneHandPath, pose = frame.Pose, step = frame.Step, sim_time_s = frame.SimTimeSeconds,
                kinematic = rigidbody.isKinematic && !rigidbody.useGravity && !rigidbody.detectCollisions &&
                            rigidbody.interpolation == RigidbodyInterpolation.None &&
                            visualRoot.GetComponentsInChildren<ArticulationBody>(true).Length == 0,
                pitch_deg = pitch.ReadDegrees(), pitch_mapping_disabled = !sourcePitch.Enabled && !sourcePitch.CountsForClosure,
                source_physics_disabled = !source.gameObject.activeSelf,
                joints = new Angle[joints.Length]
            };
            for (int i = 0; i < joints.Length; i++)
            {
                double expected = mapping.UnityDegrees(frame, i);
                double actual = joints[i].ReadDegrees();
                output.joints[i] = new Angle
                {
                    mujoco_joint = mapping.Mapped[i].Mujoco, unity_joint = mapping.Mapped[i].Unity,
                    mujoco_rad = frame.QposRad[i], mujoco_deg = frame.QposRad[i] * (180 / Math.PI),
                    expected_unity_deg = expected, unity_deg = actual, error_deg = Math.Abs(actual - expected)
                };
                output.max_error_deg = Math.Max(output.max_error_deg, output.joints[i].error_deg);
            }
            output.status = output.kinematic && output.source_physics_disabled && output.pitch_mapping_disabled &&
                            Math.Abs(output.pitch_deg) < 0.001 && output.max_error_deg < 0.1 ? "pass" : "fail";
            return output;
        }

        public void Dispose()
        {
            if (visualRoot)
            {
                visualRoot.SetActive(false);
                if (Application.isPlaying) Object.Destroy(visualRoot);
                else Object.DestroyImmediate(visualRoot);
            }
            visualRoot = null;
            if (!sourceDisabled || !source) return;
            sourceDisabled = false;
            sourcePitch.Enabled = pitchWasEnabled;
            sourcePitch.CountsForClosure = pitchCountedForClosure;
            source.gameObject.SetActive(true);
        }
    }
}
