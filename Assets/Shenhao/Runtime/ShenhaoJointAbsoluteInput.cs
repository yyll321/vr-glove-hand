using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using UnityEngine;

namespace Shenhao
{
    [DisallowMultipleComponent]
    [RequireComponent(typeof(ShenhaoJointFeedbackReceiver))]
    public sealed class ShenhaoJointAbsoluteInput : MonoBehaviour
    {
        public const int DefaultPort = 14660;
        const double SendPeriod = 1.0 / 30.0;
        const float GripperTolerance = 2f;

        [Serializable]
        sealed class Command
        {
            public string type = "control";
            public string mode = "joint_abs";
            public string robotType = "5";
            public string action;
            public string epoch;
            public string stream;
            public long seq;
            public long feedback_seq;
            public bool arm_motion;
            public bool gripper_motion;
            public float[] target = new float[5];
        }

        readonly Command command = new Command();
        ShenhaoJointFeedbackReceiver feedback;
        Socket socket;
        IPEndPoint destination;
        string stream;
        string armedEpoch;
        long sequence;
        double nextSend;
        bool useGripper;
        bool manualGripper;
        bool sentArmMotion;
        float opened, closed, gripperTarget;

        public bool IsListening => socket != null && feedback.IsListening;
        public bool HasFreshFeedback => feedback && feedback.HasFreshFeedback;
        public bool IsArmed => armedEpoch != null;
        public bool FollowingGlove { get; private set; }
        public string Status { get; private set; } = "ManipulatorUI joint_abs disconnected";
        public string FeedbackStatus => feedback ? feedback.Status : "ManipulatorUI feedback disconnected";
        public JointValues RequestedTarget { get; private set; }

        void Awake() => feedback = GetComponent<ShenhaoJointFeedbackReceiver>();

        public bool Connect(string host, int commandPort = DefaultPort, int feedbackPort = ShenhaoJointFeedbackReceiver.DefaultPort)
        {
            if (!IPAddress.TryParse(host, out var address) || address.AddressFamily != AddressFamily.InterNetwork ||
                address.Equals(IPAddress.Any) || commandPort < 1 || commandPort > 65535)
                return false;
            Disconnect();
            try
            {
                socket = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp) { Blocking = false };
                destination = new IPEndPoint(address, commandPort);
                stream = Guid.NewGuid().ToString("N");
                sequence = 0;
                if (!feedback.Connect(host, feedbackPort))
                {
                    Disconnect();
                    return false;
                }
                Status = "ManipulatorUI joint_abs connected";
                return true;
            }
            catch (SocketException error)
            {
                Disconnect();
                Status = error.Message;
                return false;
            }
        }

        public bool TryGetFeedback(out ShenhaoJointFeedbackReceiver.Sample sample)
        {
            sample = null;
            return feedback && feedback.TryGetFresh(out sample);
        }

        public bool Arm()
        {
            if (!IsListening || !Application.isFocused || !TryGetFeedback(out var state)) return false;
            armedEpoch = state.Epoch;
            nextSend = 0;
            Status = "Enabled · release and hold right Grip";
            return true;
        }

        public void Disarm(string reason = "Control disabled")
        {
            if (IsArmed && socket != null) Send("hold", 0, default, false, false);
            armedEpoch = null;
            sentArmMotion = false;
            FollowGlove(false);
            Status = reason;
        }

        public void Disconnect()
        {
            Disarm("ManipulatorUI joint_abs disconnected");
            socket?.Dispose();
            socket = null;
            if (feedback) feedback.Disconnect();
        }

        public bool SetGripperTravel(float openDegrees, float closedDegrees)
        {
            if (IsArmed || !JointValues.Finite(openDegrees) || !JointValues.Finite(closedDegrees) ||
                Mathf.Abs(openDegrees - closedDegrees) <= GripperTolerance)
                return false;
            opened = openDegrees;
            closed = closedDegrees;
            useGripper = true;
            return true;
        }

        public void FollowGlove(bool enable)
        {
            FollowingGlove = enable && useGripper && IsArmed;
            manualGripper = false;
        }

        public bool RequestGripper(bool close)
        {
            if (!useGripper || !IsArmed || FollowingGlove || !HasFreshFeedback) return false;
            gripperTarget = close ? closed : opened;
            manualGripper = true;
            return true;
        }

        public void ApplyPose(ShenhaoSpatialPose pose, ShenhaoGloveInput glove, bool tracked, Vector3 position,
                              Quaternion rotation, bool grip, bool armAllowed)
        {
            if (!IsArmed) return;
            if (!Application.isFocused || !TryGetFeedback(out var state) || state.Epoch != armedEpoch)
            {
                pose.Invalidate();
                Disarm("Feedback or focus lost · enable again");
                return;
            }
            if (!armAllowed) pose.Invalidate();
            if (armAllowed && !tracked && sentArmMotion)
            {
                pose.Invalidate();
                Disarm("Right-hand tracking lost · enable again");
                return;
            }

            var actual = state.Position;
            bool armMotion = armAllowed && pose.Read(tracked, position, rotation, grip, actual, out _, out _);
            bool gripMotion = GetGripperTarget(glove, actual.J5, out float j5);
            var q = pose.TargetJoints;
            RequestedTarget = armMotion
                ? new JointValues(q.x, q.y, q.z, pose.TargetWrist, j5)
                : new JointValues(actual.J1, actual.J2, actual.J3, actual.J4, j5);
            Status = armAllowed ? pose.Status : "Arm paused · gripper controls available";

            double now = ShenhaoUdp.Now;
            if (now < nextSend && !(sentArmMotion && !armMotion)) return;
            nextSend = now + SendPeriod;
            bool ready = state.Ready && state.Stream == stream;
            bool active = ready && (armMotion || gripMotion);
            if (Send(active ? "drive" : "idle", state.Sequence, RequestedTarget, active && armMotion, active && gripMotion))
                sentArmMotion = active && armMotion;
            else
            {
                pose.Invalidate();
                Disarm("ManipulatorUI UDP send failed");
            }
        }

        bool GetGripperTarget(ShenhaoGloveInput glove, float actual, out float target)
        {
            target = actual;
            if (FollowingGlove && glove && glove.TryGetClosed(out bool gripClosed))
                target = gripClosed ? closed : opened;
            else if (manualGripper)
                target = gripperTarget;
            if (Mathf.Abs(target - actual) > GripperTolerance) return true;
            manualGripper = false;
            target = actual;
            return false;
        }

        bool Send(string action, long feedbackSequence, JointValues target, bool armMotion, bool gripperMotion)
        {
            command.action = action;
            command.epoch = armedEpoch;
            command.stream = stream;
            command.seq = ++sequence;
            command.feedback_seq = feedbackSequence;
            command.arm_motion = armMotion;
            command.gripper_motion = gripperMotion;
            for (int i = 0; i < 5; ++i)
                command.target[i] = target[i];
            try
            {
                byte[] payload = Encoding.UTF8.GetBytes(JsonUtility.ToJson(command));
                return socket.SendTo(payload, destination) == payload.Length;
            }
            catch (SocketException) { return false; }
        }

        void OnApplicationFocus(bool focused)
        {
            if (!focused && IsArmed) Disarm("Window focus lost · enable again");
        }

        void OnApplicationPause(bool paused)
        {
            if (paused && IsArmed) Disarm("Application paused · enable again");
        }

        void OnDisable() => Disconnect();
    }
}
