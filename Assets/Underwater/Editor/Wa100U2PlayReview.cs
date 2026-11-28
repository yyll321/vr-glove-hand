using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline
{
    [InitializeOnLoad]
    static class Wa100U2PlayReview
    {
        const string Survey = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        const string Owned = "WA100.U2.PlayReview.Owned";
        const string FixtureRole = "U2ReplayRight";
        const int FixturePort = 15557;
        static string Folder => Path.Combine(Wa100U2Link.Project, "Logs", "MuJoCo", "U2");
        static string Progress => Path.Combine(Folder, "progress.txt");
        static IEnumerator review;
        static double nextPoll;

        static Wa100U2PlayReview()
        {
            EditorApplication.update += Poll;
            EditorApplication.playModeStateChanged += state =>
            {
                if (state == PlayModeStateChange.EnteredPlayMode && SessionState.GetBool(Owned, false)) review = Run();
                if (state == PlayModeStateChange.ExitingPlayMode && review != null) End("Play exited before U2 verification completed.");
                if (state == PlayModeStateChange.EnteredEditMode) SessionState.EraseBool(Owned);
            };
        }

        [MenuItem("Tools/Underwater/U2 Verify Glove Replay in Play")]
        static void Start()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play before the isolated U2 replay.");
            if (SceneManager.GetActiveScene().path != Survey)
            {
                if (Enumerable.Range(0, SceneManager.sceneCount).Any(i => SceneManager.GetSceneAt(i).isDirty))
                    throw new InvalidOperationException("Save or close the current scene before running the isolated U2 replay.");
                EditorSceneManager.OpenScene(Survey);
            }
            Directory.CreateDirectory(Folder);
            File.WriteAllText(Progress, "U2 test requested\n");
            SessionState.SetBool(Owned, true);
            Editor.UnderwaterPhysicsTestMode.Enter();
        }

        static void Poll()
        {
            if (review != null)
            {
                if (EditorApplication.isPaused) return;
                try { if (!review.MoveNext()) End(); }
                catch (Exception error) { End(error.ToString()); }
                return;
            }
            if (EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.timeSinceStartup < nextPoll) return;
            nextPoll = EditorApplication.timeSinceStartup + 0.5;
            string request = Path.Combine(Folder, "run.request");
            if (!File.Exists(request)) return;
            File.Delete(request);
            try { Start(); }
            catch (Exception error) { End(error.ToString()); }
        }

        static void End(string error = null)
        {
            var stopped = review as IDisposable;
            review = null;
            stopped?.Dispose();
            if (error != null)
            {
                File.WriteAllText(Path.Combine(Folder, "error.txt"), error);
                Debug.LogError(error);
            }
            if (SessionState.GetBool(Owned, false)) EditorApplication.isPlaying = false;
        }

        [Serializable] sealed class JointRow
        {
            public string joint;
            public double old_requested_deg, old_actual_deg, new_actual_deg, mujoco_deg, old_new_error_deg;
        }
        [Serializable] sealed class Trial
        {
            public string gesture, input, hold_reason, legacy_parity, display_alignment;
            public int repeat;
            public float[] six_sent_unity_deg;
            public double[] six_actual_mujoco_deg;
            public double max_old_new_deg, max_display_error_deg, old_pitch_deg, new_pitch_deg, min_legacy_coupling_error_deg;
            public JointRow[] joints;
        }
        [Serializable] sealed class Repeat
        {
            public string gesture, status;
            public double[] six_span_deg;
            public double max_span_deg;
        }
        [Serializable] sealed class Report
        {
            public bool unity_play;
            public string integrity_status, legacy_parity, live_glove_status = "pending", latency_basis = "glove_udp_receipt_to_unity_transform_write";
            public string old_chain = "pool WA100 native articulation", new_chain = "seabed WA100 U2 kinematic display";
            public string[] command_order;
            public long sent, last_ack_seq;
            public int latency_samples;
            public double latency_p50_ms, latency_p99_ms, disconnect_hold_max_deg;
            public string simulated_latency_status, watchdog_status;
            public Trial[] trials;
            public Repeat[] repeated_gestures;
        }

        internal static float[] Gesture(float yaw, float thumb, float index, float middle, float ring, float little)
        {
            var angles = new float[23];
            angles[3] = yaw;
            angles[0] = angles[1] = -thumb;
            angles[5] = angles[6] = -index;
            angles[9] = angles[10] = -middle;
            angles[13] = angles[14] = -ring;
            angles[17] = angles[18] = -little;
            return angles;
        }

        internal static byte[] Packet(float[] angles, string role = FixtureRole)
        {
            var payload = new StringBuilder("{\"" + role + "\":{\"Parameter\":[");
            for (int i = 0; i < angles.Length; i++)
            {
                if (i > 0) payload.Append(',');
                payload.Append(FormattableString.Invariant($"{{\"Name\":\"r{i}\",\"Value\":{angles[i]}}}"));
            }
            return Encoding.UTF8.GetBytes(payload.Append("]}}").ToString());
        }

        sealed class Playback
        {
            internal Wa100U2Link Link;
            internal UdpClient Glove;
            internal readonly List<double> Latency = new List<double>();
            internal long LastAck;

            internal void Tick()
            {
                Link.Tick();
                if (Link.AckSequence == LastAck) return;
                LastAck = Link.AckSequence;
                if (Link.LatencyMs >= 0) Latency.Add(Link.LatencyMs);
            }

            internal IEnumerator Send(float[] angles, double seconds)
            {
                byte[] packet = Packet(angles);
                double start = Time.realtimeSinceStartupAsDouble, next = start;
                do
                {
                    double now = Time.realtimeSinceStartupAsDouble;
                    if (now >= next) { Glove.Send(packet, packet.Length); next = now + 0.025; }
                    Tick();
                    yield return null;
                } while (Time.realtimeSinceStartupAsDouble - start < seconds);
            }
        }

        static IEnumerator Run()
        {
            if (!Application.isPlaying) throw new InvalidOperationException("Native Play is required for U2 review.");
            yield return null;
            foreach (var motor in Object.FindObjectsOfType<UnderwaterMotor>()) motor.enabled = false;
            foreach (var task in Object.FindObjectsOfType<UnderwaterGraspTask>()) task.enabled = false;
            foreach (var arm in Object.FindObjectsOfType<PicoArmPoseDriver>()) arm.enabled = false;
            var arms = Object.FindObjectsOfType<PicoArmPoseDriver>(true);
            var mappers = Object.FindObjectsOfType<Wa100UdexRealArticulationMapper>(true).Where(mapper => mapper.gameObject.scene.path == Survey).ToArray();
            var old = mappers.Single(mapper => arms.Any(arm => !arm.SeabedArea && arm.Wrist && mapper.transform.IsChildOf(arm.Wrist)));
            var source = mappers.Single(mapper => arms.Any(arm => arm.SeabedArea && arm.Wrist && mapper.transform.IsChildOf(arm.Wrist)));
            var receiver = new GameObject("U2 isolated glove input").AddComponent<Network>();
            receiver.Port = FixturePort;
            old.Network = source.Network = receiver;
            old.CharacterName = source.CharacterName = FixtureRole;
            yield return null;

            var results = new List<Trial>();
            using var glove = new UdpClient();
            glove.Connect(IPAddress.Loopback, FixturePort);
            using var link = new Wa100U2Link(source, Wa100U2Link.DefaultPort);
            var playback = new Playback { Link = link, Glove = glove };
            var gestures = new[] {
                ("open", Gesture(0, 0, 0, 0, 0, 0)), ("half", Gesture(37.5f, 25, 30, 45, 45, 45)),
                ("full", Gesture(75, 50, 60, 90, 90, 90)), ("pinch", Gesture(58, 50, 58, 5, 5, 5)),
                ("point", Gesture(25, 40, 0, 68, 68, 68)), ("thumbs_up", Gesture(0, 0, 70, 70, 70, 70)) };
            foreach (var (name, angles) in gestures)
            for (int repeat = 1; repeat <= 3; repeat++)
            {
                if (name != "open")
                {
                    var reset = playback.Send(gestures[0].Item2, 0.95);
                    while (reset.MoveNext()) yield return null;
                }
                long before = link.AckSequence;
                var trial = playback.Send(angles, 1.55);
                while (trial.MoveNext()) yield return null;
                if (link.AckSequence <= before || !old.HasFreshFrame)
                    throw new InvalidOperationException("U2 missed end-to-end feedback or the isolated old-chain fixture.");
                var row = Compare(name, "synthetic_gesture", repeat, old, link);
                results.Add(row);
                File.AppendAllText(Progress, $"{name} #{repeat}: Unity readback {row.max_display_error_deg:F6} deg; old/new {row.max_old_new_deg:F3} deg\n");
            }

            // Existing captured glove values replayed by UnderwaterGloveSandChecks.
            var recorded = Gesture(0, 0, 0, 0, 0, 0);
            recorded[2] = -14.3f; recorded[3] = -23.4f;
            recorded[6] = -21.8f; recorded[5] = -24.9f; recorded[10] = -80; recorded[9] = -100;
            recorded[14] = -30; recorded[13] = -42.4f; recorded[18] = -9.8f; recorded[17] = -11.6f;
            var oldSample = playback.Send(recorded, 1.6);
            while (oldSample.MoveNext()) yield return null;
            results.Add(Compare("historical", "GloveSand captured input replay", 1, old, link));

            var prepare = playback.Send(gestures[0].Item2, 1);
            while (prepare.MoveNext()) yield return null;
            var move = playback.Send(gestures[2].Item2, 0.25);
            while (move.MoveNext()) yield return null;
            double disconnected = Time.realtimeSinceStartupAsDouble;
            double[] stopped = null;
            double drift = 0;
            while (Time.realtimeSinceStartupAsDouble - disconnected < 0.8)
            {
                playback.Tick();
                if (link.Current?.HoldReason == "input_timeout")
                {
                    stopped ??= link.Current.QposRad.ToArray();
                    drift = Math.Max(drift, stopped.Zip(link.Current.QposRad, (a, b) => Math.Abs(a - b)).Max() * 180 / Math.PI);
                }
                yield return null;
            }

            var repeats = results.Where(row => row.input == "synthetic_gesture").GroupBy(row => row.gesture)
                .Select(group =>
                {
                    double[] span = Enumerable.Range(0, Wa100U2Link.ChannelCount).Select(i =>
                        group.Max(row => row.six_actual_mujoco_deg[i]) - group.Min(row => row.six_actual_mujoco_deg[i])).ToArray();
                    return new Repeat { gesture = group.Key, six_span_deg = span, max_span_deg = span.Max(),
                        status = group.Count() == 3 && span.Max() < 1 ? "pass" : "fail" };
                }).ToArray();
            double[] latency = playback.Latency.OrderBy(value => value).ToArray();
            if (latency.Length == 0) throw new InvalidOperationException("No glove receipt to Unity timing samples.");
            double p50 = latency[(int)Math.Ceiling(0.50 * latency.Length) - 1];
            bool watchdog = stopped != null && drift == 0;
            var report = new Report { unity_play = true, trials = results.ToArray(), repeated_gestures = repeats,
                command_order = link.ActiveNames, sent = link.Sent, last_ack_seq = link.AckSequence,
                latency_samples = latency.Length, latency_p50_ms = p50, latency_p99_ms = latency[(int)Math.Ceiling(0.99 * latency.Length) - 1],
                simulated_latency_status = p50 < 100 ? "pass" : "fail", disconnect_hold_max_deg = drift,
                watchdog_status = watchdog ? "pass" : "fail", legacy_parity = results.All(row => row.legacy_parity == "pass") ? "pass" : "fail",
                integrity_status = results.All(row => row.display_alignment == "pass") && repeats.All(row => row.status == "pass") &&
                                   p50 < 100 && watchdog ? "pass" : "fail" };
            File.WriteAllText(Path.Combine(Folder, "unity_report.json"), JsonUtility.ToJson(report, true) + "\n");
            File.AppendAllText(Progress, $"Play results: integrity {report.integrity_status}, legacy parity {report.legacy_parity}\n");
        }

        static Trial Compare(string gesture, string input, int repeat, Wa100UdexRealArticulationMapper old, Wa100U2Link link)
        {
            var feedback = link.Compare();
            var oldByName = old.JointMappings.ToDictionary(joint => joint.JointName);
            var joints = feedback.joints.Select(axis =>
            {
                var original = oldByName[axis.unity_joint];
                float native = Wa100JointPoseHold.ReadAngle(original);
                return new JointRow { joint = axis.mujoco_joint, old_requested_deg = original.RequestedTarget,
                    old_actual_deg = native, new_actual_deg = axis.unity_deg, mujoco_deg = axis.mujoco_deg,
                    old_new_error_deg = Math.Abs(native - axis.unity_deg) };
            }).ToArray();
            double Pre(string name) => Math.Abs(joints.Single(row => row.joint == name).old_actual_deg);
            double couplingBound = new[] { Math.Abs(Pre("Thumb_J3") - Pre("Thumb_J2")),
                Math.Abs(Pre("Index_Finger_J2") - Pre("Index_Finger_J1")), Math.Abs(Pre("Middle_Finger_J2") - Pre("Middle_Finger_J1")),
                Math.Abs(Pre("Ring_Finger_J2") - Pre("Ring_Finger_J1")), Math.Abs(Pre("Little_Finger_J2") - Pre("Little_Finger_J1")) }.Max() / 2;
            double max = joints.Max(row => row.old_new_error_deg);
            return new Trial { gesture = gesture, repeat = repeat, input = input, hold_reason = link.Current.HoldReason,
                six_sent_unity_deg = link.RequestedUnityDeg.ToArray(),
                six_actual_mujoco_deg = link.ActiveNames.Select(name => joints.Single(row => row.joint == name).mujoco_deg).ToArray(),
                display_alignment = feedback.status, legacy_parity = max < 2 ? "pass" : "fail", max_old_new_deg = max,
                max_display_error_deg = feedback.max_error_deg, min_legacy_coupling_error_deg = couplingBound,
                old_pitch_deg = Wa100JointPoseHold.ReadAngle(oldByName[Wa100U1JointMap.Pitch]), new_pitch_deg = feedback.pitch_deg, joints = joints };
        }
    }
}
