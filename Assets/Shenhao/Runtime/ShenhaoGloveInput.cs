using System;
using System.Globalization;
using System.Net.Sockets;
using UnityEngine;

namespace Shenhao
{
    internal interface IShenhaoSharedGloveReceiver
    {
        MonoBehaviour Component { get; }
        int Port { get; }
        long PacketCount { get; }
        string LastRole { get; }
        string LastPacketUtc { get; }
        bool TryGetSnapshot(string role, string[] channels, out float[] values, out string resolvedRole, out string utc);
    }

    [DisallowMultipleComponent]
    [AddComponentMenu("Shenhao/Glove Input")]
    public sealed class ShenhaoGloveInput : MonoBehaviour
    {
        public const int DefaultPort = 5555;
        public const int AlternatePort = 15555;
        private const float MinimumFingerTravelDegrees = 12f;
        private const int MinimumCalibratedFingers = 3;

        [Tooltip("Assign the existing HandDriver Network component (usually UDP 5555).")]
        public MonoBehaviour Receiver;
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
        internal static Func<IShenhaoSharedGloveReceiver[]> DiscoverSharedReceivers = null;
        private IShenhaoSharedGloveReceiver[] sharedReceivers = Array.Empty<IShenhaoSharedGloveReceiver>();
        private IShenhaoSharedGloveReceiver sharedReceiver;
        private ShenhaoHandDriverUdp ownedReceiver;
        private double nextStatusUpdate;
        private string connectionError;

        public string ResolvedRole { get; private set; } = string.Empty;
        public string Status { get; private set; } = "等待手套数据。";
        public string ReceiverStatus { get; private set; } = "手套 UDP 5555 · 未接入";
        public int ReceiverPort { get; private set; } = DefaultPort;
        public bool HasSource => ownedReceiver != null || IsSharedReceiver(sharedReceiver, ReceiverPort);
        public bool HasFreshFrame { get; private set; }
        public float Closure { get; private set; }
        public bool HasOpenCalibration => openAngles != null && CalibrationMatchesInput();
        public bool HasCalibration => HasOpenCalibration && fistAngles != null;

        private string RequestedRole => string.IsNullOrWhiteSpace(Role) ? pinnedRole : Role.Trim();

        private void Awake()
        {
            AttachSharedReceiver(Receiver, usePreferredPort: true);
            RefreshReceiverStatus();
        }

        private void OnDisable()
        {
            ReleaseOwnedReceiver();
            HasFreshFrame = false;
            gestureKnown = false;
        }

        private void Update()
        {
            ownedReceiver?.Poll();
            double now = ShenhaoUdp.Now;
            if (now < nextStatusUpdate)
                return;
            nextStatusUpdate = now + 0.10;
            RefreshReceiverStatus();
        }

        private void OnValidate()
        {
            MaximumSampleAge = Mathf.Max(0.05f, MaximumSampleAge);
            OpenThreshold = Mathf.Clamp(OpenThreshold, 0f, 0.95f);
            FistThreshold = Mathf.Clamp(FistThreshold, OpenThreshold + 0.05f, 1f);
        }

        public bool ConnectReceiver(int port)
        {
            if (port < 1 || port > ushort.MaxValue)
                return false;
            MonoBehaviour previous = Receiver;
            bool sameSource = port == ReceiverPort && HasSource;
            ReceiverPort = port;
            connectionError = null;

            // Retry an already-owned socket without rebinding it. For scene-owned receivers,
            // rescan so that a second live source with valid frames can be selected.
            if (!(sameSource && ownedReceiver != null))
            {
                ReleaseOwnedReceiver();
                AttachSharedReceiver(previous);
                if (!HasSource)
                {
                    try { ownedReceiver = new ShenhaoHandDriverUdp(port); }
                    catch (SocketException exception)
                    {
                        connectionError = exception.SocketErrorCode == SocketError.AddressAlreadyInUse
                            ? $"UDP {port} 已被占用。请改用另一端口，并同步修改 HandDriver 的目标端口。"
                            : $"UDP {port} 接收失败 · {exception.SocketErrorCode}";
                    }
                }
            }

            if (!sameSource)
                ClearCalibration();
            RefreshReceiverStatus();
            return HasSource;
        }

        public void DisconnectReceiver()
        {
            ReleaseOwnedReceiver();
            Receiver = null;
            sharedReceiver = null;
            sharedReceivers = Array.Empty<IShenhaoSharedGloveReceiver>();
            connectionError = null;
            ClearCalibration();
            RefreshReceiverStatus();
        }

        private void AttachSharedReceiver(MonoBehaviour preferred, bool usePreferredPort = false)
        {
            sharedReceivers = DiscoverSharedReceivers?.Invoke() ?? Array.Empty<IShenhaoSharedGloveReceiver>();
            sharedReceiver = null;
            if (preferred != null)
            {
                foreach (IShenhaoSharedGloveReceiver candidate in sharedReceivers)
                {
                    if (candidate.Component != preferred || !preferred.isActiveAndEnabled)
                        continue;
                    if (usePreferredPort)
                        ReceiverPort = candidate.Port;
                    if (candidate.Port == ReceiverPort)
                        sharedReceiver = candidate;
                    break;
                }
            }
            foreach (IShenhaoSharedGloveReceiver candidate in sharedReceivers)
            {
                if (IsSharedReceiver(candidate, ReceiverPort) &&
                    (sharedReceiver == null || candidate.PacketCount > sharedReceiver.PacketCount))
                    sharedReceiver = candidate;
            }
            Receiver = sharedReceiver?.Component;
        }

        private static bool IsSharedReceiver(IShenhaoSharedGloveReceiver receiver, int port) =>
            receiver != null && receiver.Component != null && receiver.Component.isActiveAndEnabled && receiver.Port == port;

        private void ReleaseOwnedReceiver()
        {
            ownedReceiver?.Dispose();
            ownedReceiver = null;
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
            if (!TryGetLatestSnapshot(out angles, out role, out DateTime stamp))
            {
                Status = !HasSource ? "请先接入手套接收器。" : string.IsNullOrEmpty(RequestedRole)
                    ? "等待完整手套帧。" : $"等待手套角色 {RequestedRole}。";
                return false;
            }
            if (!IsFresh(stamp))
            {
                Status = $"手套数据超时（{role}）。";
                return false;
            }
            ResolvedRole = role;
            if (string.IsNullOrWhiteSpace(Role))
                pinnedRole = role;
            return true;
        }

        private bool TryGetLatestSnapshot(out float[] angles, out string role, out DateTime stamp)
        {
            angles = null;
            role = null;
            stamp = default;
            if (!isActiveAndEnabled)
                return false;
            if (ownedReceiver != null)
                return ownedReceiver.TryGetSnapshot(RequestedRole, LeftHand, out angles, out role, out stamp);

            IShenhaoSharedGloveReceiver selected = sharedReceiver;
            ConsiderSnapshot(selected, ref angles, ref role, ref stamp, ref selected);
            foreach (IShenhaoSharedGloveReceiver other in sharedReceivers)
            {
                if (other != sharedReceiver)
                    ConsiderSnapshot(other, ref angles, ref role, ref stamp, ref selected);
            }
            if (angles == null)
                return false;
            sharedReceiver = selected;
            Receiver = selected.Component;
            return true;
        }

        private void ConsiderSnapshot(IShenhaoSharedGloveReceiver candidate, ref float[] angles, ref string role,
            ref DateTime stamp, ref IShenhaoSharedGloveReceiver selected)
        {
            string[] channels = LeftHand ? ShenhaoHandDriverUdp.LeftChannels : ShenhaoHandDriverUdp.RightChannels;
            if (!IsSharedReceiver(candidate, ReceiverPort) ||
                !candidate.TryGetSnapshot(RequestedRole, channels, out float[] values, out string resolvedRole, out string utc) ||
                !TryParseUtc(utc, out DateTime time) || time <= stamp)
                return;
            angles = values;
            role = resolvedRole;
            stamp = time;
            selected = candidate;
        }

        private static bool TryParseUtc(string utc, out DateTime stamp)
        {
            if (!DateTime.TryParse(utc, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out stamp))
                return false;
            stamp = stamp.ToUniversalTime();
            return true;
        }

        private bool IsFresh(DateTime stamp)
        {
            double age = (DateTime.UtcNow - stamp).TotalSeconds;
            return age >= 0 && age <= MaximumSampleAge;
        }

        private void RefreshReceiverStatus()
        {
            HasFreshFrame = TryGetLatestSnapshot(out _, out string role, out DateTime stamp) && IsFresh(stamp);
            if (connectionError != null)
            {
                ReceiverStatus = connectionError;
                return;
            }
            if (!HasSource)
            {
                ReceiverStatus = $"手套 UDP {ReceiverPort} · 未接入";
                return;
            }

            string source;
            string seenRole;
            DateTime lastPacket;
            long count;
            if (ownedReceiver != null)
            {
                source = $"手套 UDP {ReceiverPort} · 已监听";
                if (ownedReceiver.Error != null)
                {
                    ReceiverStatus = $"{source} · 读取失败 {ownedReceiver.Error}";
                    return;
                }
                seenRole = ownedReceiver.LastRole;
                lastPacket = ownedReceiver.LastReceivedUtc;
                count = ownedReceiver.PacketCount;
            }
            else
            {
                source = $"手套 UDP {ReceiverPort} · 复用 {Receiver.gameObject.name}";
                seenRole = sharedReceiver.LastRole;
                TryParseUtc(sharedReceiver.LastPacketUtc, out lastPacket);
                count = sharedReceiver.PacketCount;
            }

            if (HasFreshFrame)
                ReceiverStatus = $"{source} · {role} 数据就绪";
            else if (count == 0)
                ReceiverStatus = $"{source} · 尚未收包，请确认 HandDriver 目标端口为 {ReceiverPort}";
            else if (!IsFresh(lastPacket))
                ReceiverStatus = $"{source} · 数据已断流";
            else if (!string.IsNullOrEmpty(RequestedRole) && role == null)
                ReceiverStatus = $"{source} · 等待角色 {RequestedRole} 的完整帧";
            else
                ReceiverStatus = $"{source} · {seenRole ?? "未识别角色"}，等待{(LeftHand ? "左" : "右")}手完整帧";
        }
    }
}
