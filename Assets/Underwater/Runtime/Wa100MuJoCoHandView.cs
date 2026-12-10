using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline
{
    // Scene renderers driven by returned reduced-space coordinates, with no second physics hand.
    sealed class Wa100MuJoCoHandView : IDisposable
    {
        internal static readonly string[] JointNames =
        {
            "Thumb_J1_Yaw", "Thumb_J2", "Thumb_J3",
            "Index_Finger_J1", "Index_Finger_J2", "Middle_Finger_J1", "Middle_Finger_J2",
            "Ring_Finger_J1", "Ring_Finger_J2", "Little_Finger_J1", "Little_Finger_J2"
        };

        readonly Wa100UdexRealArticulationMapper source;
        readonly Joint[] joints = new Joint[JointNames.Length];
        readonly Joint pitch;
        readonly Transform palm;
        readonly Transform thumbRoot;
        readonly GameObject root;
        Pose lastPalm;
        Vector3? lastThumbRoot;
        internal bool Active { get; private set; }

        readonly struct Joint
        {
            readonly Transform view;
            public Transform Visual => view;
            readonly Quaternion childAnchor, parentAnchor;
            readonly Vector3 childPosition, parentPosition;

            public Joint(ArticulationBody body, Transform visual)
            {
                view = visual;
                childAnchor = body.anchorRotation;
                parentAnchor = body.parentAnchorRotation;
                childPosition = body.anchorPosition;
                parentPosition = body.parentAnchorPosition;
            }

            public float SetDegrees(float degrees)
            {
                view.localRotation = parentAnchor * Quaternion.AngleAxis(degrees, Vector3.right) *
                    Quaternion.Inverse(childAnchor);
                view.localPosition = parentPosition - view.localRotation * Vector3.Scale(childPosition, view.localScale);
                var read = Quaternion.Inverse(parentAnchor) * view.localRotation * childAnchor;
                return Mathf.DeltaAngle(0, 2 * Mathf.Atan2(read.x, read.w) * Mathf.Rad2Deg);
            }
        }

        internal Wa100MuJoCoHandView(Wa100UdexRealArticulationMapper source, Transform sourcePalm)
        {
            if (!source.Network || source.Network.transform.IsChildOf(source.transform))
                throw new InvalidOperationException("The HandDriver receiver must have its own active GameObject.");
            this.source = source;
            root = new GameObject("WA100 MuJoCo display") { hideFlags = HideFlags.DontSave };
            root.SetActive(false);
            try
            {
                var copies = new Dictionary<Transform, Transform>();
                CopyMeshes(source.transform, root.transform, source.transform.parent, copies);
                palm = copies[sourcePalm];
                for (int i = 0; i < joints.Length; i++)
                    joints[i] = Bind(JointNames[i], copies);
                thumbRoot = joints[0].Visual;
                pitch = Bind("Thumb_J1_Pitch", copies);
                pitch.SetDegrees(0);
            }
            catch
            {
                Object.Destroy(root);
                throw;
            }
        }

        Joint Bind(string name, Dictionary<Transform, Transform> copies)
        {
            var mapping = Array.Find(source.JointMappings, value => value != null && value.JointName == name);
            var body = mapping?.Joint;
            if (!body || mapping.Axis != Wa100UdexRealArticulationMapper.DriveAxis.X ||
                body.jointType != ArticulationJointType.RevoluteJoint || !copies.TryGetValue(body.transform, out var visual))
                throw new InvalidOperationException("Expected a mapped WA100 revolute joint: " + name);
            return new Joint(body, visual);
        }

        static void CopyMeshes(Transform original, Transform copy, Transform parent,
                               Dictionary<Transform, Transform> copies)
        {
            copy.SetParent(parent, false);
            copy.SetLocalPositionAndRotation(original.localPosition, original.localRotation);
            copy.localScale = original.localScale;
            copy.gameObject.layer = original.gameObject.layer;
            copies.Add(original, copy);
            if (original.TryGetComponent<MeshFilter>(out var mesh) && mesh.sharedMesh &&
                original.TryGetComponent<MeshRenderer>(out var renderer))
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
                CopyMeshes(child, node.transform, copy, copies);
            }
        }

        internal float Apply(Pose pose, float[] mujocoRadians, float[] displayedDegrees, Vector3? thumbRootPosition)
        {
            lastPalm = pose;
            lastThumbRoot = thumbRootPosition;
            float maxError = 0;
            for (int i = 0; i < joints.Length; i++)
            {
                // Thumb_J1 and Thumb_J3 have reversed axes in the MJCF. Pitch is unmapped.
                float expected = mujocoRadians[i] * Mathf.Rad2Deg * (i == 0 || i == 2 ? -1 : 1);
                displayedDegrees[i] = joints[i].SetDegrees(expected);
                maxError = Mathf.Max(maxError, Mathf.Abs(Mathf.DeltaAngle(expected, displayedDegrees[i])));
            }
            palm.SetPositionAndRotation(pose.position, pose.rotation);
            if (lastThumbRoot.HasValue) thumbRoot.position = lastThumbRoot.Value;
            if (!Active)
            {
                source.gameObject.SetActive(false);
                root.SetActive(true);
                Active = true;
            }
            return maxError;
        }

        internal void HoldPose()
        {
            if (!Active) return;
            palm.SetPositionAndRotation(lastPalm.position, lastPalm.rotation);
            if (lastThumbRoot.HasValue) thumbRoot.position = lastThumbRoot.Value;
        }

        public void Dispose()
        {
            if (root)
            {
                root.SetActive(false);
                Object.Destroy(root);
            }
            if (Active && source) source.gameObject.SetActive(true);
            Active = false;
        }
    }
}
