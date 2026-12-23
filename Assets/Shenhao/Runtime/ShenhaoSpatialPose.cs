using UnityEngine;

namespace Shenhao
{
    // Relative hand pose -> position IK for the link4 origin, independent of transport.
    // The geometry and signs are those of arm5_urdf and utils/arm5_ik.hpp.
    public sealed class ShenhaoSpatialPose
    {
        const float BaseHeight = 0.128f;
        const float Upper = 0.414f;
        const float Lower = 0.2667f;
        const float Lateral = 0.001f;
        const float JointErrorTolerance = 0.35f;
        const float FineTranslationTolerance = 0.10f;

        Vector3 handAnchor;
        Vector3 lastHand;
        Quaternion rotationAnchor;
        Quaternion lastRotation;
        Vector3 tipAnchor;
        Vector3 jointAnchor;
        float wristAnchor;
        float continuousTwist;
        bool waitForRelease = true;
        bool engaged;

        public float PositionScale { get; set; } = 0.65f;
        public float MaximumOffsetMetres { get; set; } = 0.12f;
        public float LateralVerticalScale { get; set; } = 1f;
        public float MaximumJointCommand { get; set; } = 5f;
        public float MaximumTranslationJointOffset { get; set; } = 180f;
        public float MaximumWristOffset { get; set; } = 40f;
        public float ControllerYaw { get; set; }
        public float RollSign { get; set; } = 1f;
        public bool ControllerAnchorFrame { get; set; }
        public bool Engaged => engaged;
        public Vector3 RequestedOffset { get; private set; }
        public Vector3 TargetMetres { get; private set; }
        public Vector3 FeedbackMetres { get; private set; }
        public Vector3 TargetJoints { get; private set; }
        public float TargetWrist { get; private set; }
        public string Status { get; private set; } = "松开右手握持键后重新按住";

        public void Invalidate()
        {
            waitForRelease = true;
            engaged = false;
            RequestedOffset = Vector3.zero;
        }

        public bool Read(bool tracked, Vector3 position, Quaternion rotation, bool grip, JointValues feedback,
            out Vector3 axisVelocity, out float wristVelocity)
        {
            axisVelocity = Vector3.zero;
            wristVelocity = 0;
            if (!tracked || !feedback.IsFinite || !ValidPosition(position) || !ValidRotation(rotation))
            {
                Invalidate();
                Status = "跟踪或反馈不可用 · 松握持键后重试";
                return false;
            }
            var actual = new Vector3(feedback.J1, feedback.J2, feedback.J3);
            FeedbackMetres = Forward(actual);
            if (!grip)
            {
                waitForRelease = false;
                engaged = false;
                RequestedOffset = Vector3.zero;
                Status = "按住右手握持键，移动手柄";
                return false;
            }
            if (waitForRelease)
            {
                Status = "先松开右手握持键，再握持";
                return false;
            }

            if (!engaged)
            {
                engaged = true;
                handAnchor = lastHand = position;
                rotationAnchor = lastRotation = rotation.normalized;
                tipAnchor = TargetMetres = FeedbackMetres;
                jointAnchor = TargetJoints = actual;
                wristAnchor = TargetWrist = feedback.J4;
                continuousTwist = 0f;
                Status = "已记录起点 · 移动或扭转手柄";
                return true;
            }

            if ((position - lastHand).sqrMagnitude > 0.18f * 0.18f ||
                (ControllerAnchorFrame && Quaternion.Angle(lastRotation, rotation.normalized) > 45f))
            {
                Invalidate();
                Status = "手柄位姿跳变 · 松开后重定零点";
                return false;
            }
            lastHand = position;
            lastRotation = rotation.normalized;

            Vector3 handOffset = position - handAnchor;
            // Freeze the grip frame so that rotating in place never translates the target.
            if (ControllerAnchorFrame)
                handOffset = Quaternion.Inverse(rotationAnchor) * handOffset;
            float distance = handOffset.magnitude;
            float verticalShare = 0f;
            float lateralVerticalShare = 0f;
            float gain = 0f;
            if (distance > 0.003f)
            {
                verticalShare = Mathf.Abs(handOffset.y) / distance;
                lateralVerticalShare = new Vector2(handOffset.x, handOffset.y).magnitude / distance;
                gain = PositionScale * (distance - 0.003f) / distance;
            }
            Vector3 offset = Vector3.ClampMagnitude(handOffset * gain, MaximumOffsetMetres);
            offset.x *= LateralVerticalScale;
            offset.y *= LateralVerticalScale;
            offset = Quaternion.AngleAxis(ControllerYaw, Vector3.up) * offset;
            // Unity tracking space: right/up/forward. Arm URDF: forward/left/up.
            RequestedOffset = new Vector3(offset.z, -offset.x, offset.y);
            Vector3 requested = tipAnchor + RequestedOffset;
            TargetMetres = ProjectReachable(requested);
            Quaternion delta = Quaternion.Inverse(rotationAnchor) * rotation.normalized;
            if (ControllerAnchorFrame && delta.w * delta.w + delta.z * delta.z < 0.04f)
            {
                Invalidate();
                Status = "手柄翻转 · 松开后重定零点";
                return false;
            }
            float twist = Mathf.DeltaAngle(0, 2 * Mathf.Atan2(delta.z, delta.w) * Mathf.Rad2Deg) * RollSign;
            if (ControllerAnchorFrame)
            {
                // Crossing +/-180 degrees must not flip a saturated wrist target.
                continuousTwist += Mathf.DeltaAngle(continuousTwist, twist);
                twist = continuousTwist;
            }
            TargetWrist = wristAnchor + Mathf.Clamp(twist, -MaximumWristOffset, MaximumWristOffset);

            // Keep the selected IK branch continuous even when feedback lags a reversal.
            Vector3 seed = ControllerAnchorFrame ? TargetJoints : actual;
            Vector3 targetJoints;
            if (ControllerAnchorFrame && distance <= 0.003f)
            {
                // At full extension, roundoff in acos can otherwise create a
                // small elbow motion during a wrist-only gesture.
                targetJoints = jointAnchor;
                TargetMetres = tipAnchor;
            }
            else if (!TryInverse(TargetMetres, seed, out targetJoints))
            {
                Status = "目标不可达 · 等待回到工作范围";
                return false;
            }
            // Keep the yaw limit near the upright pose. Give shoulder and elbow room for the vertical travel.
            Vector3 fromAnchor = JointDelta(jointAnchor, targetJoints);
            float bendLimit = MaximumTranslationJointOffset * Mathf.Lerp(1f, LateralVerticalScale, verticalShare);
            float offsetRatio = Mathf.Max(Mathf.Abs(fromAnchor.x) / MaximumTranslationJointOffset,
                Mathf.Max(Mathf.Abs(fromAnchor.y), Mathf.Abs(fromAnchor.z)) / bendLimit);
            if (offsetRatio > 1f)
            {
                targetJoints = jointAnchor + fromAnchor / offsetRatio;
                TargetMetres = Forward(targetJoints);
                Status = "跟随中 · 单次握持关节幅度已限幅";
            }
            else
                Status = (requested - TargetMetres).sqrMagnitude > 1e-7f ? "跟随中 · 目标已限在工作空间内" : "跟随手柄位姿";

            TargetJoints = targetJoints;
            Vector3 error = JointDelta(actual, targetJoints);
            // A coarse angle tolerance leaves different tip errors along the two translation directions.
            float precisionBlend = lateralVerticalShare * Mathf.Clamp01(LateralVerticalScale - 1f);
            float translationTolerance = Mathf.Lerp(JointErrorTolerance, FineTranslationTolerance, precisionBlend);
            axisVelocity = Vector3.ClampMagnitude(new Vector3(Drive(error.x, translationTolerance),
                Drive(error.y, translationTolerance), Drive(error.z, translationTolerance)), MaximumJointCommand);
            wristVelocity = Mathf.Clamp(Drive(TargetWrist - feedback.J4), -MaximumJointCommand, MaximumJointCommand);
            return true;
        }

        static Vector3 JointDelta(Vector3 from, Vector3 to) => new Vector3(Mathf.DeltaAngle(from.x, to.x),
            Mathf.DeltaAngle(from.y, to.y), Mathf.DeltaAngle(from.z, to.z));

        static float Drive(float error, float tolerance = JointErrorTolerance)
            => Mathf.Abs(error) <= tolerance ? 0f : 0.52f * error;

        public static Vector3 Forward(Vector3 degrees)
        {
            var angles = degrees * Mathf.Deg2Rad;
            float forearm = angles.z - angles.y;
            float reach = -Upper * Mathf.Sin(angles.y) + Lower * Mathf.Sin(forearm);
            return new Vector3(reach * Mathf.Cos(angles.x) - Lateral * Mathf.Sin(angles.x),
                reach * Mathf.Sin(angles.x) + Lateral * Mathf.Cos(angles.x),
                BaseHeight + Upper * Mathf.Cos(angles.y) + Lower * Mathf.Cos(forearm));
        }

        public static bool TryInverse(Vector3 point, Vector3 seedDegrees, out Vector3 result)
        {
            result = seedDegrees;
            float radius2 = point.x * point.x + point.y * point.y;
            if (radius2 < 0.999f * Lateral * Lateral)
                return false;
            float radial = Mathf.Sqrt(Mathf.Max(0, radius2 - Lateral * Lateral));
            float height = point.z - BaseHeight;
            float cosine = (radial * radial + height * height - Upper * Upper - Lower * Lower) / (2 * Upper * Lower);
            if (Mathf.Abs(cosine) > 1.0001f)
                return false;
            float elbow = Mathf.Acos(Mathf.Clamp(cosine, -1, 1));
            float azimuth = Mathf.Atan2(point.y, point.x);
            float bestDistance = float.PositiveInfinity;
            for (int reachSign = 1; reachSign >= -1; reachSign -= 2)
            for (int elbowSign = 1; elbowSign >= -1; elbowSign -= 2)
            {
                float reach = radial * reachSign;
                float bend = elbow * elbowSign;
                float yaw = azimuth - Mathf.Atan2(Lateral, reach);
                float shoulder = Mathf.Atan2(Lower * Mathf.Sin(bend), Upper + Lower * Mathf.Cos(bend)) - Mathf.Atan2(reach, height);
                var delta = new Vector3(Mathf.DeltaAngle(seedDegrees.x, yaw * Mathf.Rad2Deg),
                    Mathf.DeltaAngle(seedDegrees.y, shoulder * Mathf.Rad2Deg),
                    Mathf.DeltaAngle(seedDegrees.z, bend * Mathf.Rad2Deg));
                if (delta.sqrMagnitude >= bestDistance)
                    continue;
                result = seedDegrees + delta;
                bestDistance = delta.sqrMagnitude;
            }
            return true;
        }

        static Vector3 ProjectReachable(Vector3 point)
        {
            float rho = Mathf.Sqrt(point.x * point.x + point.y * point.y);
            float radial = Mathf.Sqrt(Mathf.Max(0, rho * rho - Lateral * Lateral));
            var plane = new Vector2(radial, point.z - BaseHeight);
            float distance = plane.magnitude;
            float bounded = Mathf.Clamp(distance, Upper - Lower, Upper + Lower);
            if (distance > 0.0001f)
                plane *= bounded / distance;
            else
                plane = new Vector2(0, bounded);
            float adjusted = Mathf.Sqrt(plane.x * plane.x + Lateral * Lateral);
            Vector2 direction = rho > 0.0001f ? new Vector2(point.x, point.y) / rho : Vector2.up;
            return new Vector3(direction.x * adjusted, direction.y * adjusted, BaseHeight + plane.y);
        }

        static bool ValidPosition(Vector3 value) => JointValues.Finite(value.x) && JointValues.Finite(value.y) &&
            JointValues.Finite(value.z) && value.sqrMagnitude < 10000f;

        static bool ValidRotation(Quaternion value)
        {
            float norm = Quaternion.Dot(value, value);
            return norm > 0.5f && norm < 1.5f;
        }
    }
}
