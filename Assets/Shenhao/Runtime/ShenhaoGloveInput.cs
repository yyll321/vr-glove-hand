using System;
using System.Globalization;
using UnityEngine;

namespace Shenhao
{
    [DisallowMultipleComponent]
    [AddComponentMenu("Shenhao/Glove Input")]
    public sealed class ShenhaoGloveInput : MonoBehaviour
    {
        // These are the proximal flexion channels used by the existing WA100 mapper.
        private static readonly string[] RightChannels = { "r6", "r10", "r14", "r18" };
        private static readonly string[] LeftChannels = { "l6", "l10", "l14", "l18" };
        private const float MinimumFingerTravelDegrees = 12f;
        private const int MinimumCalibratedFingers = 3;

        [Tooltip("Assign the existing HandDriver Network component (usually UDP 5555).")]
        public global::Network Receiver;
        [Tooltip("Exact HandDriver character/role name. Blank pins the first fresh complete role.")]
        public string Role = string.Empty;
        public bool LeftHand;
        [Min(0.05f), Tooltip("Reject glove samples older than this many seconds.")]
        public float MaximumSampleAge = 0.25f;
        [Range(0f, 0.95f)] public float OpenThreshold = 0.35f;
        [Range(0.05f, 1f)] public float FistThreshold = 0.65f;

        private float[] openAngles;
        private float[] fistAngles;
        private string calibrationRole;
        private bool calibrationLeftHand;
        private bool gestureKnown;
        private bool fistGesture;
        private string pinnedRole;

        public string ResolvedRole { get; private set; } = string.Empty;
        public string Status { get; private set; } = "等待手套数据。";
        public float Closure { get; private set; }
        public bool HasCalibration => openAngles != null && fistAngles != null &&
            calibrationLeftHand == LeftHand && string.Equals(calibrationRole, RequestedRole, StringComparison.Ordinal);

        private string RequestedRole => string.IsNullOrWhiteSpace(Role) ? pinnedRole : Role.Trim();

        private void Awake()
        {
            if (!Receiver)
                Receiver = FindObjectOfType<global::Network>();
        }

        private void OnDisable()
        {
            gestureKnown = false;
        }

        private void OnValidate()
        {
            MaximumSampleAge = Mathf.Max(0.05f, MaximumSampleAge);
            OpenThreshold = Mathf.Clamp(OpenThreshold, 0f, 0.95f);
            FistThreshold = Mathf.Clamp(FistThreshold, OpenThreshold + 0.05f, 1f);
        }

        public bool TryGetClosed(out bool closed)
        {
            closed = false;
            if (!TryRead(out float[] angles, out _))
            {
                gestureKnown = false;
                return false;
            }

            if (!HasCalibration)
            {
                Status = openAngles == null || !CalibrationMatchesInput()
                    ? "请张开手并标定。" : "请握拳并标定。";
                return false;
            }

            float sum = 0f;
            int calibrated = 0;
            for (int finger = 0; finger < angles.Length; finger++)
            {
                float travel = fistAngles[finger] - openAngles[finger];
                if (Mathf.Abs(travel) < MinimumFingerTravelDegrees)
                    continue;
                sum += Mathf.Clamp01((angles[finger] - openAngles[finger]) / travel);
                calibrated++;
            }
            Closure = sum / calibrated;

            if (Closure >= FistThreshold)
            {
                fistGesture = true;
                gestureKnown = true;
            }
            else if (Closure <= OpenThreshold)
            {
                fistGesture = false;
                gestureKnown = true;
            }

            closed = gestureKnown && fistGesture;
            Status = !gestureKnown ? "请完全张开或握拳。" : closed ? "握拳" : "张开";
            return gestureKnown;
        }

        [ContextMenu("Calibrate Open Hand")]
        private void CalibrateOpenFromInspector() => CalibrateOpen();

        [ContextMenu("Calibrate Fist")]
        private void CalibrateFistFromInspector() => CalibrateFist();

        public bool CalibrateOpen()
        {
            if (!TryRead(out float[] angles, out string role))
                return false;

            openAngles = angles;
            fistAngles = null;
            calibrationRole = role;
            calibrationLeftHand = LeftHand;
            gestureKnown = false;
            Status = "已记录张开姿态，请握拳并标定。";
            return true;
        }

        public bool CalibrateFist()
        {
            if (!TryRead(out float[] angles, out _))
                return false;
            if (openAngles == null || !CalibrationMatchesInput())
            {
                Status = "请先标定同一只手的张开姿态。";
                return false;
            }

            int calibrated = 0;
            for (int finger = 0; finger < angles.Length; finger++)
            {
                if (Mathf.Abs(angles[finger] - openAngles[finger]) >= MinimumFingerTravelDegrees)
                    calibrated++;
            }
            if (calibrated < MinimumCalibratedFingers)
            {
                Status = "弯曲幅度不足。请完全握拳后重试。";
                return false;
            }

            fistAngles = angles;
            gestureKnown = false;
            Status = "手套标定完成。";
            return true;
        }

        public void ClearCalibration()
        {
            openAngles = null;
            fistAngles = null;
            calibrationRole = null;
            gestureKnown = false;
            Closure = 0f;
            pinnedRole = null;
            ResolvedRole = string.Empty;
            Status = "等待手套数据。";
        }

        private bool CalibrationMatchesInput() => calibrationLeftHand == LeftHand &&
            string.Equals(calibrationRole, RequestedRole, StringComparison.Ordinal);

        private bool TryRead(out float[] angles, out string role)
        {
            angles = null;
            role = null;
            if (!isActiveAndEnabled || !Receiver || !Receiver.isActiveAndEnabled)
            {
                Status = "没有可用的 HandDriver Network 接收器。";
                return false;
            }

            string[] channels = LeftHand ? LeftChannels : RightChannels;
            if (!Receiver.TryGetAngleSnapshot(RequestedRole, channels, out angles, out role, out string utc) ||
                !DateTime.TryParse(utc, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out DateTime stamp))
            {
                Status = string.IsNullOrEmpty(RequestedRole) ? "等待完整手套帧。" : $"等待手套角色 {RequestedRole}。";
                return false;
            }

            double age = (DateTime.UtcNow - stamp.ToUniversalTime()).TotalSeconds;
            if (age < 0d || age > MaximumSampleAge)
            {
                Status = $"手套数据超时（{role}）。";
                return false;
            }

            ResolvedRole = role;
            if (string.IsNullOrWhiteSpace(Role))
                pinnedRole = role;
            return true;
        }
    }
}
