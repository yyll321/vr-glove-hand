using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using UnityEngine;

namespace Shenhao
{
    // Unity-side command arbitration and feedback loop. The transport also works without Unity.
    public sealed class ShenhaoArmController : MonoBehaviour
    {
        [Header("UDP")]
        [SerializeField] string armIPv4 = "127.0.0.1";
        [SerializeField] string feedbackBindIPv4 = "0.0.0.0";
        [SerializeField] int commandPort = 14550;
        [SerializeField] int feedbackPort = 14551;
        [SerializeField] bool connectOnStart = true;
        [SerializeField, Min(0.10f)] float feedbackTimeout = 0.30f;

        [Header("Motion")]
        [SerializeField, Range(1, 30)] float jointCommandLimit = 12;
        [SerializeField, Min(0.001f)] float cartesianSpeedLimit = 0.05f;
        [SerializeField, Min(0.06f)] float requestTimeout = 0.16f;

        [Header("Gripper feedback loop")]
        [SerializeField] ShenhaoGloveInput glove;
        [SerializeField, Range(0, 400)] float openDegrees = 0;
        [SerializeField, Range(0, 400)] float closedDegrees = 400;
        [SerializeField] bool invertGloveMapping = false;
        [SerializeField, Min(0.1f)] float gripperTolerance = 2;
        [SerializeField, Min(0.1f)] float gripperSpeedLimit = 24;
        [SerializeField, Min(0.01f)] float gripperStepLimit = 2;
        [SerializeField, Tooltip("Fast grip jogging for the local MuJoCo sandbox. Turn off for a loopback tunnel to hardware.")]
        bool useSandboxGripProfile = true;

        [Header("J1 latency probe")]
        [SerializeField, Range(0.5f, 5)] float probeCommand = 3;
        [SerializeField, Range(0.10f, 0.50f)] float probePulse = 0.24f;
        [SerializeField, Min(0.05f)] float probeThreshold = 0.6f;
        [SerializeField, Min(0.5f)] float probeTimeout = 1.5f;

        const double SendInterval = 1.0 / 30.0;
        const double StationaryTolerance = 0.10;
        const double JogPulseSeconds = 0.20;
        readonly ShenhaoLatency latency = new ShenhaoLatency();
        ShenhaoUdp udp;
        Action<Feedback> receiveFeedback;
        double nextSend;
        double lastFeedbackAt;
        double lastRequestAt = double.NegativeInfinity;
        double jogPulseUntil = double.NegativeInfinity;
        double lastMotionAt = double.NegativeInfinity;
        double stableStart;
        double stableBaseline;
        int stableFrames;
        int neutralRepeats;
        int probeDirection;
        double probeSentAt;
        bool outputWasMoving;
        bool sandboxGripProfile;
        bool manualGrip;
        float manualGripTarget;
        Vector3 requestedAxes;
        float requestedWrist;
        CommandMode requestedMode = CommandMode.JointVelocity;

        public event Action<Feedback> FeedbackReceived;
        public ShenhaoLatency Latency => latency;
        public Feedback Latest { get; private set; }
        public long FeedbackCount { get; private set; }
        public long MotionFrameCount { get; private set; }
        public JointValues LastMotion { get; private set; }
        public CommandMode LastMotionMode { get; private set; }
        public double FeedbackAgeMs => FeedbackCount > 0 ? (ShenhaoUdp.Now - lastFeedbackAt) * 1000 : double.NaN;
        public double FeedbackIntervalMs { get; private set; } = double.NaN;
        public bool HasFreshFeedback => FeedbackCount > 0 && ShenhaoUdp.Now - lastFeedbackAt <= feedbackTimeout;
        public bool IsListening => udp != null;
        public bool IsArmed { get; private set; }
        public bool FollowingGlove { get; private set; }
        public bool ProbeActive => probeDirection != 0;
        public string Endpoint => $"{armIPv4}:{commandPort} → UDP {feedbackPort}";
        public string Status { get; private set; } = "未监听";
        public string GripStatus { get; private set; } = "保持";

        void Awake()
        {
            receiveFeedback = OnFeedback;
            if (glove == null)
                glove = GetComponent<ShenhaoGloveInput>();
        }

        void Start()
        {
            if (connectOnStart && !IsListening)
                Connect();
        }

        public bool ConnectLanRelay(string gatewayIPv4)
        {
            if (!IPAddress.TryParse(gatewayIPv4, out var address) || address.AddressFamily != AddressFamily.InterNetwork ||
                IPAddress.IsLoopback(address) || address.Equals(IPAddress.Any) || address.Equals(IPAddress.Broadcast) ||
                address.GetAddressBytes()[0] >= 224)
                return false;

            armIPv4 = address.ToString();
            feedbackBindIPv4 = "0.0.0.0";
            commandPort = 14560;
            feedbackPort = 14561;
            useSandboxGripProfile = false;
            return Connect();
        }

        public bool SetGripperTravel(float opened, float closed)
        {
            if (!Finite(opened) || !Finite(closed) || opened < 0 || opened > 400 || closed < 0 || closed > 400 ||
                Mathf.Abs(opened - closed) <= gripperTolerance || IsArmed)
                return false;
            openDegrees = opened;
            closedDegrees = closed;
            return true;
        }

        public bool Connect()
        {
            Disconnect();
            try
            {
                udp = new ShenhaoUdp(armIPv4, commandPort, feedbackPort, feedbackBindIPv4);
                sandboxGripProfile = useSandboxGripProfile && IPAddress.TryParse(armIPv4, out var address) &&
                    IPAddress.IsLoopback(address);
                Status = "已监听，等待机械臂反馈";
                return true;
            }
            catch (Exception error) when (error is SocketException || error is ArgumentException || error is InvalidOperationException)
            {
                Status = $"连接失败 · {error.Message}";
                return false;
            }
        }

        public bool SendNeutralProbe()
        {
            if (udp == null || IsArmed)
                return false;
            if (!Send(CommandMode.JointVelocity, default, out _))
                return false;
            Status = "已发零指令，等待机械臂反馈";
            return true;
        }

        public bool ArmMotion()
        {
            if (!IsListening || !HasFreshFeedback || neutralRepeats > 0 || !Application.isFocused)
            {
                Status = "无法使能 · 需要窗口焦点和新鲜反馈";
                return false;
            }
            IsArmed = true;
            Status = "控制已使能";
            return true;
        }

        // Renew axis requests each Update while the input is held. Grip is independently controlled.
        public bool RequestJointVelocity(Vector3 degreesPerSecond, float wristDegreesPerSecond)
            => RequestMotion(CommandMode.JointVelocity, Vector3.ClampMagnitude(degreesPerSecond, jointCommandLimit),
                Mathf.Clamp(wristDegreesPerSecond, -jointCommandLimit, jointCommandLimit));

        public bool RequestCartesianVelocity(Vector3 metresPerSecond, float wristInputDegrees)
            => RequestMotion(CommandMode.CartesianVelocity, Vector3.ClampMagnitude(metresPerSecond, cartesianSpeedLimit),
                Mathf.Clamp(wristInputDegrees, -jointCommandLimit, jointCommandLimit));

        // A brief intentional tap should reach at least one planner tick, even if Update
        // sees the press and release between the periodic UDP sends.
        public bool PulseJointVelocity(Vector3 degreesPerSecond, float wristDegreesPerSecond)
            => QueueJogPulse(RequestJointVelocity(degreesPerSecond, wristDegreesPerSecond));

        public bool PulseCartesianVelocity(Vector3 metresPerSecond, float wristInputDegrees)
            => QueueJogPulse(RequestCartesianVelocity(metresPerSecond, wristInputDegrees));

        bool QueueJogPulse(bool accepted)
        {
            if (!accepted)
                return false;
            double now = ShenhaoUdp.Now;
            jogPulseUntil = now + JogPulseSeconds;
            nextSend = Math.Min(nextSend, now);
            return true;
        }

        bool RequestMotion(CommandMode mode, Vector3 axes, float wrist)
        {
            if (!IsArmed || ProbeActive || !HasFreshFeedback ||
                !Finite(axes.x) || !Finite(axes.y) || !Finite(axes.z) || !Finite(wrist))
                return false;
            requestedMode = mode;
            requestedAxes = axes;
            requestedWrist = wrist;
            lastRequestAt = ShenhaoUdp.Now;
            return true;
        }

        public void ReleaseArmMotion() => lastRequestAt = double.NegativeInfinity;

        // Used when handing off an input source, releasing an XR grip, or losing tracking.
        // Leave the glove and any independent manual gripper request active.
        public void CancelArmJog()
        {
            ReleaseArmMotion();
            jogPulseUntil = double.NegativeInfinity;
            nextSend = Math.Min(nextSend, ShenhaoUdp.Now);
        }

        public void FollowGlove(bool enable)
        {
            if (ProbeActive)
                return;
            FollowingGlove = enable;
            manualGrip = false;
            GripStatus = enable ? "跟手已开启 · 等待手套姿态" : "跟手已关闭";
        }

        public bool RequestGripper(bool close)
            => RequestGripperDegrees(close ? closedDegrees : openDegrees);

        public bool RequestGripperDegrees(float target)
        {
            if (!IsArmed || ProbeActive || FollowingGlove || !HasFreshFeedback || !Finite(target))
                return false;
            manualGripTarget = Mathf.Clamp(target, Mathf.Min(openDegrees, closedDegrees), Mathf.Max(openDegrees, closedDegrees));
            float actual = Latest.Position.J5;
            manualGrip = Mathf.Abs(manualGripTarget - actual) > gripperTolerance;
            GripStatus = manualGrip ? $"J5 {actual:F1}° → {manualGripTarget:F1}°" : $"J5 已在目标角 {manualGripTarget:F1}°";
            if (manualGrip)
                nextSend = Math.Min(nextSend, ShenhaoUdp.Now);
            return true;
        }

        public bool StartLatencyProbe(int direction)
        {
            double now = ShenhaoUdp.Now;
            if (!IsArmed || !HasFreshFeedback || ProbeActive || FollowingGlove || manualGrip ||
                Latest.ReceivedAt < now - 0.12 || stableFrames < 3 || lastFeedbackAt - stableStart < 0.05 ||
                now - lastMotionAt < 0.25 || outputWasMoving || neutralRepeats > 0 ||
                AxisRequestActive(now) || (direction != 1 && direction != -1))
            {
                Status = "测量需使能、关闭跟手，并等待 J1 稳定";
                return false;
            }

            float baseline = Latest.Position.J1;
            var command = new JointValues(direction * probeCommand, 0, 0, 0, 0);
            if (!Send(CommandMode.JointVelocity, command, out probeSentAt))
                return false;
            outputWasMoving = true;
            lastMotionAt = probeSentAt;
            nextSend = probeSentAt + SendInterval;
            if (!latency.Begin(probeSentAt, baseline, direction, probeThreshold, probeTimeout))
            {
                StopMotion();
                return false;
            }
            probeDirection = direction;
            Status = "测量 J1 动作响应";
            return true;
        }

        public string SaveLatencyCsv()
        {
            string directory = Path.Combine(Application.persistentDataPath, "Shenhao");
            Directory.CreateDirectory(directory);
            string path = Path.Combine(directory, $"latency-{DateTime.UtcNow:yyyyMMdd-HHmmss-fff}.csv");
            File.WriteAllText(path, latency.ExportCsv());
            return path;
        }

        public void StopMotion()
        {
            Stop("控制已停用");
        }

        void Stop(string reason)
        {
            IsArmed = false;
            FollowingGlove = false;
            manualGrip = false;
            GripStatus = "保持";
            CancelArmJog();
            if (ProbeActive)
                latency.Cancel(reason);
            probeDirection = 0;
            if (outputWasMoving)
            {
                neutralRepeats = 3;
                SendNeutral();
            }
            Status = reason;
        }

        public void Disconnect()
        {
            Stop("未监听");
            // No more Update calls are guaranteed during close or scene unload.
            while (udp != null && neutralRepeats > 0)
                SendNeutral();
            udp?.Dispose();
            udp = null;
            FeedbackCount = 0;
            MotionFrameCount = 0;
            LastMotion = default;
            LastMotionMode = CommandMode.JointVelocity;
            FeedbackIntervalMs = double.NaN;
            Latest = default;
            stableFrames = 0;
        }

        void OnDisable() => Disconnect();
        void OnApplicationFocus(bool focused) { if (!focused && IsArmed) Stop("窗口失焦，控制已停用"); }
        void OnApplicationPause(bool paused) { if (paused && IsArmed) Stop("应用暂停，控制已停用"); }

        void Update()
        {
            if (udp == null)
                return;
            // Check before draining queued datagrams so a long Unity stall also disarms motion.
            if (IsArmed && !HasFreshFeedback)
                Stop("关节反馈超时，控制已停用");
            udp.DrainFeedback(receiveFeedback, out string error);
            if (error != null)
            {
                Stop($"反馈接收失败 · {error}");
                return;
            }

            double now = ShenhaoUdp.Now;
            if (ProbeActive)
            {
                latency.Tick(now);
                if (latency.State != LatencyState.Measuring)
                {
                    probeDirection = 0;
                    Status = latency.Status;
                    if (outputWasMoving)
                    {
                        neutralRepeats = 3;
                        SendNeutral();
                    }
                }
            }

            if (now < nextSend)
                return;
            nextSend = Math.Max(nextSend + SendInterval, now);
            if (neutralRepeats > 0)
            {
                SendNeutral();
                return;
            }
            if (!IsArmed)
                return;

            CommandMode mode = CommandMode.JointVelocity;
            JointValues command;
            if (ProbeActive)
            {
                float pulse = now - probeSentAt < probePulse ? probeDirection * probeCommand : 0;
                command = new JointValues(pulse, 0, 0, 0, 0);
            }
            else
            {
                bool axisActive = AxisRequestActive(now);
                Vector3 axes = axisActive ? requestedAxes : Vector3.zero;
                float wrist = axisActive ? requestedWrist : 0;
                if (axisActive)
                    mode = requestedMode;
                command = new JointValues(axes.x, axes.y, axes.z, wrist, GripperCommand(mode));
            }

            if (command.J1 == 0 && command.J2 == 0 && command.J3 == 0 && command.J4 == 0 && command.J5 == 0)
            {
                if (outputWasMoving)
                {
                    neutralRepeats = 3;
                    SendNeutral();
                }
                return;
            }

            if (Send(mode, command, out double sentAt))
            {
                outputWasMoving = true;
                lastMotionAt = sentAt;
            }
            else
            {
                Stop(Status);
            }
        }

        void OnFeedback(Feedback feedback)
        {
            if (FeedbackCount > 0)
                FeedbackIntervalMs = (feedback.ReceivedAt - lastFeedbackAt) * 1000;
            if (stableFrames == 0 || feedback.ReceivedAt - lastFeedbackAt > 0.12 ||
                Math.Abs(feedback.Position.J1 - stableBaseline) > StationaryTolerance)
            {
                stableStart = feedback.ReceivedAt;
                stableBaseline = feedback.Position.J1;
                stableFrames = 0;
            }
            stableFrames = Math.Min(4, stableFrames + 1);
            if (FeedbackCount == 0 && !IsArmed)
                Status = "已收到机械臂反馈，待使能";
            Latest = feedback;
            lastFeedbackAt = feedback.ReceivedAt;
            FeedbackCount++;
            if (ProbeActive)
                latency.Observe(feedback.ReceivedAt, feedback.Position.J1);
            FeedbackReceived?.Invoke(feedback);
        }

        float GripperCommand(CommandMode mode)
        {
            float target;
            if (FollowingGlove)
            {
                if (glove == null || !glove.TryGetClosed(out bool closed))
                {
                    GripStatus = "等待有效手套姿态";
                    return 0;
                }
                target = closed != invertGloveMapping ? closedDegrees : openDegrees;
            }
            else if (manualGrip)
                target = manualGripTarget;
            else
            {
                return 0;
            }

            float error = target - Latest.Position.J5;
            if (Mathf.Abs(error) <= gripperTolerance)
            {
                manualGrip = false;
                GripStatus = $"到位 · {target:F1}°";
                return 0;
            }
            GripStatus = $"J5 {Latest.Position.J5:F1}° → {target:F1}° · 余差 {Mathf.Abs(error):F1}°";
            if (mode == CommandMode.CartesianVelocity)
                return Mathf.Clamp(error * 0.20f, -gripperStepLimit, gripperStepLimit);

            // The planner turns this field into an angle increment at each 10 ms tick.
            // The nominal hardware setting advances just 0.24 degrees per tick. The
            // local simulator can use a larger lead without changing the wire format.
            if (sandboxGripProfile)
                return Mathf.Clamp(error * 45f, -900f, 900f);
            return Mathf.Clamp(error * 1.8f, -gripperSpeedLimit, gripperSpeedLimit);
        }

        bool AxisRequestActive(double now) => (now - lastRequestAt <= requestTimeout || now < jogPulseUntil) &&
            (requestedAxes != Vector3.zero || requestedWrist != 0);

        void SendNeutral()
        {
            neutralRepeats--;
            outputWasMoving = false;
            nextSend = ShenhaoUdp.Now + SendInterval;
            Send(CommandMode.JointVelocity, default, out _);
        }

        bool Send(CommandMode mode, JointValues values, out double sentAt)
        {
            if (udp.TrySend(mode, values, out sentAt, out string error))
            {
                if (values.J1 != 0 || values.J2 != 0 || values.J3 != 0 || values.J4 != 0 || values.J5 != 0)
                {
                    MotionFrameCount++;
                    LastMotion = values;
                    LastMotionMode = mode;
                }
                return true;
            }
            Status = $"发送失败 · {error}";
            return false;
        }

        static bool Finite(float value) => !float.IsNaN(value) && !float.IsInfinity(value);
    }
}
