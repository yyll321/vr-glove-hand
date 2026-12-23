using System;
using System.Reflection;
using System.Threading;
using RosMessageTypes.Std;
using UnityEditor;
using UnityEngine;
using Unity.Robotics.ROSTCPConnector;

namespace Shenhao
{
    public static class ShenhaoRosPoseChecks
    {
        static void Check(bool condition, string message)
        {
            if (!condition) throw new InvalidOperationException(message);
        }

        [MenuItem("Tools/Shenhao/Verify ROS hand mapping (offline)")]
        public static void Run()
        {
            var pose = new ShenhaoSpatialPose
            {
                ControllerAnchorFrame = true, PositionScale = .065f, MaximumOffsetMetres = .012f,
                LateralVerticalScale = 2f, MaximumTranslationJointOffset = 4f
            };
            var q = new JointValues(12, -25, 38, 17, 60);
            var origin = new Vector3(.12f, 1.06f, -.42f);
            var frame = Quaternion.Euler(17, 81, -24);
            bool Read(Vector3 local, Quaternion relative, bool grip = true) =>
                pose.Read(true, origin + frame * local, frame * relative, grip, q, out _, out _);
            var id = Quaternion.identity;
            Check(!Read(Vector3.zero, id), "Must require a grip release at startup");
            Read(Vector3.zero, id, false);
            Check(Read(Vector3.zero, id) && pose.TargetWrist == q.J4, "Clutch must start at feedback");
            Check(Read(Vector3.right * .053f, id) &&
                  (pose.RequestedOffset - Vector3.down * .0065f).magnitude < 1e-6f, "Hand-local right");
            Check((ShenhaoSpatialPose.Forward(pose.TargetJoints) - pose.FeedbackMetres -
                  pose.RequestedOffset).magnitude < 1e-5f, "IK -> FK residual");
            Check(Read(Vector3.up * .053f, id) &&
                  (pose.RequestedOffset - Vector3.forward * .0065f).magnitude < 1e-6f, "Hand-local up");
            Check(Read(Vector3.forward * .053f, id) &&
                  (pose.RequestedOffset - Vector3.right * .00325f).magnitude < 1e-6f, "Hand-local forward");
            var wrist = Quaternion.AngleAxis(20, Vector3.forward);
            Check(Read(Vector3.zero, wrist) && Mathf.Abs(pose.TargetWrist - 37) < .001f &&
                  pose.RequestedOffset.magnitude < 1e-6f &&
                  pose.TargetJoints == new Vector3(q.J1, q.J2, q.J3), "Pure roll must not translate");
            for (int angle = 50; angle <= 200; angle += 30)
                Check(Read(Vector3.zero, Quaternion.AngleAxis(angle, Vector3.forward)) &&
                      Mathf.Abs(pose.TargetWrist - (q.J4 + 40)) < .001f, "Roll wrap reversed the wrist limit");
            Check(!Read(Vector3.zero, Quaternion.AngleAxis(110, Vector3.up)), "Rotation jump");
            Check(!Read(Vector3.zero, id), "Require release after tracking jump");
            Read(Vector3.right, id, false);
            Check(Read(Vector3.right, id) && pose.RequestedOffset == Vector3.zero,
                "Re-clutch must not retain previous target");
            Debug.Log("PASS Shenhao ROS hand frame, FK/IK, twist, jump rejection and re-clutch");
        }

        // Batch-only test against the local Python simulator fixture. Never read a
        // scene's robot address or use a live ROS namespace for this test.
        public static void Loopback()
        {
            Run();
            int port = int.Parse(Environment.GetEnvironmentVariable("SHENHAO_TEST_PORT") ?? "0");
            Check(Application.isBatchMode && port >= 1024 && port <= 65535, "Missing test fixture");
            var go = new GameObject("ROS-TCP test only") { hideFlags = HideFlags.HideAndDontSave };
            var input = go.AddComponent<ShenhaoJointAbsoluteInput>();
            try
            {
                Check(input.ConnectRos("127.0.0.1", port, ShenhaoJointFeedbackReceiver.RosMode.Sim), "Connect");
                var ros = go.GetComponentInChildren<ROSConnection>();
                // The editor's batch loop has no player Update or focus. Drive only
                // the connector and synthetic test packets, never arm runtime input.
                var pump = (Action)Delegate.CreateDelegate(typeof(Action), ros,
                    typeof(ROSConnection).GetMethod("Update", BindingFlags.NonPublic | BindingFlags.Instance));
                var cmd = new ShenhaoJointAbsoluteInput.Command { stream = "fixture" };
                var pose = new ShenhaoSpatialPose { ControllerAnchorFrame = true, PositionScale = .065f };
                var watch = System.Diagnostics.Stopwatch.StartNew();
                long start = -1;
                bool moved = false;
                while (watch.ElapsedMilliseconds < 8000)
                {
                    pump();
                    if (input.TryGetFeedback(out var sample))
                    {
                        if (start < 0) start = watch.ElapsedMilliseconds;
                        long ms = watch.ElapsedMilliseconds - start;
                        bool grip = ms >= 250 && ms < 2800;
                        Vector3 delta = ms > 500 ? Vector3.forward * .08f : Vector3.zero;
                        Quaternion twist = Quaternion.AngleAxis(ms > 500 ? 2f : 0f, Vector3.forward);
                        var q = sample.Position;
                        bool moving = pose.Read(true, delta, twist, grip, q, out _, out _) && sample.Ready;
                        var goal = pose.TargetJoints;
                        cmd.action = moving ? "drive" : "idle";
                        cmd.arm_motion = moving;
                        cmd.epoch = sample.Epoch;
                        cmd.feedback_seq = sample.Sequence;
                        cmd.seq++;
                        cmd.target = new[] { goal.x, goal.y, goal.z, pose.TargetWrist, q.J5 };
                        ros.Publish("/shenhao/vr/sim/command", new StringMsg(JsonUtility.ToJson(cmd)));
                        moved |= sample.Active && sample.AcceptedCommandSequence > 0 &&
                                 q.J4 > 18.8f && Mathf.Abs(q.J2 + 25) > .05f;
                        if (ms > 3000 && moved && !sample.Active)
                        {
                            Debug.Log($"PASS ROS-TCP sim joint feedback and release: {q.J1:F3}, {q.J2:F3}, {q.J3:F3}, {q.J4:F3}, {q.J5:F3}");
                            return;
                        }
                    }
                    Thread.Sleep(32);
                }
                throw new TimeoutException(input.FeedbackStatus + " " + input.Status);
            }
            finally
            {
                input.Disconnect();
                UnityEngine.Object.DestroyImmediate(go);
            }
        }
    }
}
