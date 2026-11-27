using System;
using UnityEngine;

namespace UnderwaterBaseline
{
    // Temporarily suspend controller input while an Editor tool writes these transforms.
    sealed class B1VirtualArm : IDisposable
    {
        readonly PicoArmPoseDriver arm;
        readonly Transform[] joints;
        readonly Quaternion[] origin = new Quaternion[3];
        readonly Vector3[] axes = new Vector3[3];
        bool disposed;

        static bool HasBindings(PicoArmPoseDriver driver) => driver && driver.enabled && driver.gameObject.activeInHierarchy &&
            driver.Joints != null && driver.Joints.Length == 4 && Array.TrueForAll(driver.Joints, joint => joint);

        internal static bool CanBind(PicoArmPoseDriver driver) => HasBindings(driver) && driver.ControlEnabled;
        internal static PicoArmPoseDriver DefaultArm()
        {
            PicoArmPoseDriver fallback = null;
            foreach (var candidate in UnityEngine.Object.FindObjectsOfType<PicoArmPoseDriver>())
            {
                if (!CanBind(candidate)) continue;
                if (!candidate.SeabedArea) return candidate;
                fallback = candidate;
            }
            return fallback;
        }

        internal bool IsAvailable => !disposed && HasBindings(arm) && !arm.ControlEnabled &&
            joints[0] == arm.Joints[0] && joints[1] == arm.Joints[1] && joints[2] == arm.Joints[2];

        internal B1VirtualArm(PicoArmPoseDriver driver)
        {
            if (!CanBind(driver)) throw new InvalidOperationException("机械臂不可用，或已由另一联调窗口接管。");
            arm = driver;
            joints = (Transform[])driver.Joints.Clone();
            driver.ResolveBindings();
            for (int i = 0; i < 3; i++)
            {
                origin[i] = joints[i].localRotation;
                axes[i] = driver.JointAxisLocal(i);
            }
            driver.ControlEnabled = false;
        }

        internal float JointOffsetDeg(int i)
        {
            Quaternion rotation = Quaternion.Inverse(origin[i]) * joints[i].localRotation;
            float projection = Vector3.Dot(new Vector3(rotation.x, rotation.y, rotation.z), axes[i]);
            return Mathf.DeltaAngle(0, 2f * Mathf.Atan2(projection, rotation.w) * Mathf.Rad2Deg);
        }

        internal void SetJointOffsetDeg(int i, float offset) =>
            joints[i].localRotation = origin[i] * Quaternion.AngleAxis(offset, axes[i]);

        internal void ApplyFeedback(B1ArmFeedback reference, B1ArmFeedback current)
        {
            SetJointOffsetDeg(0, Delta(reference.Joint1Deg, current.Joint1Deg));
            SetJointOffsetDeg(1, Delta(reference.Joint2Deg, current.Joint2Deg));
            SetJointOffsetDeg(2, Delta(reference.Joint3Deg, current.Joint3Deg));
        }

        static float Delta(float reference, float current) => Mathf.DeltaAngle(reference % 360f, current % 360f);

        public void Dispose()
        {
            if (disposed) return;
            disposed = true;
            if (arm) arm.ControlEnabled = true;
        }
    }
}
