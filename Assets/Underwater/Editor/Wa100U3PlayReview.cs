using System;
using System.Collections;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline
{
    [InitializeOnLoad]
    static class Wa100U3PlayReview
    {
        const string Scene = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        const string Owned = "WA100.U3.PlayReview.Owned";
        const string Role = "U3ReplayRight";
        const int GlovePort = 15558;
        static string Folder => Path.Combine(Wa100U2Link.Project, "Logs", "MuJoCo", "U3b");
        static string Progress => Path.Combine(Folder, "progress.txt");
        static IEnumerator review;
        static double nextPoll;

        static Wa100U3PlayReview()
        {
            EditorApplication.update += Poll;
            EditorApplication.playModeStateChanged += state =>
            {
                if (state == PlayModeStateChange.EnteredPlayMode && SessionState.GetBool(Owned, false)) review = Run();
                if (state == PlayModeStateChange.ExitingPlayMode && review != null) Finish("Play exited during U3.");
                if (state == PlayModeStateChange.EnteredEditMode) SessionState.EraseBool(Owned);
            };
        }

        [MenuItem("Tools/Underwater/U3 Verify Grasp Replay in Play")]
        static void Start()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) throw new InvalidOperationException("Exit Play before the isolated U3 replay.");
            var stat = JsonUtility.FromJson<Gate>(File.ReadAllText(Path.Combine(Folder, "gate1_static.json")));
            if (stat.status != "pass") throw new InvalidOperationException("U3 gate 1 did not pass.");
            if (SceneManager.GetActiveScene().path != Scene)
            {
                if (Enumerable.Range(0, SceneManager.sceneCount).Any(i => SceneManager.GetSceneAt(i).isDirty))
                    throw new InvalidOperationException("Save or close the current scene before the isolated replay.");
                EditorSceneManager.OpenScene(Scene);
            }
            File.WriteAllText(Progress, "U3 gate 1 pass. Starting isolated HandDriver replay.\n");
            File.Delete(Path.Combine(Folder, "error.txt"));
            Save(new Report());
            SessionState.SetBool(Owned, true);
            Editor.UnderwaterPhysicsTestMode.Enter();
        }

        static void Poll()
        {
            if (review != null)
            {
                if (EditorApplication.isPaused) return;
                try { if (!review.MoveNext()) Finish(); }
                catch (Exception error) { Finish(error.ToString()); }
                return;
            }
            if (EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.timeSinceStartup < nextPoll) return;
            nextPoll = EditorApplication.timeSinceStartup + 0.5;
            string request = Path.Combine(Folder, "run.request");
            if (!File.Exists(request)) return;
            File.Delete(request);
            try { Start(); }
            catch (Exception error) { Finish(error.ToString()); }
        }

        static void Finish(string error = null)
        {
            var stopped = review as IDisposable;
            review = null;
            stopped?.Dispose();
            if (error != null) { File.WriteAllText(Path.Combine(Folder, "error.txt"), error); Debug.LogError(error); }
            if (SessionState.GetBool(Owned, false)) EditorApplication.isPlaying = false;
        }

        [Serializable] sealed class Grip { public float[] pinch_deg = Array.Empty<float>(), grip_deg = Array.Empty<float>(); }
        [Serializable] sealed class Inputs { public Grip[] blocks = Array.Empty<Grip>(); }
        [Serializable] sealed class Gate
        {
            public string status = "pending", outcome;
            public double[] tip_n, native_touch_n;
            public double force_error_n, maximum_rise_m, minimum_hold_rise_m, hold_s, maximum_relative_slip_m;
            public int loaded_fingers;
            public bool rested_again, lost_opposing_contact;
        }
        [Serializable] sealed class Report
        {
            public bool unity_play, display_only;
            public string input = "synthetic_handdriver_udp_replay", live_glove_status = "pending";
            public string status = "running";
            public double duration_s, max_display_position_error_m;
            public int frames;
            public Gate gate2_contact = new Gate(), gate3_abs = new Gate(), gate4_steel = new Gate(), gate5_media = new Gate();
        }
        [Serializable] sealed class TraceRow
        {
            public string phase;
            public double time_s;
            public double[] qpos_rad;
            public Wa100U3State world;
        }

        sealed class Playback
        {
            internal Wa100U2Link Link;
            internal Wa100U3Preview View;
            internal UdpClient Glove;
            internal StreamWriter Trace;
            internal Report Result;
            double start = double.NaN;
            internal Wa100U3State World => Link.Current.World;
            internal double TimeS => double.IsNaN(start) ? 0 : Link.Current.SimTimeSeconds - start;

            internal IEnumerator Phase(string label, float[] pose, double x, double z, double end, Action<Wa100U3State> sample = null)
            {
                float[] raw = Wa100U2PlayReview.Gesture(pose[0], pose[1], pose[2], pose[3], pose[4], pose[5]);
                byte[] packet = Wa100U2PlayReview.Packet(raw, Role);
                Link.SetWristTarget(x, z);
                double next = 0, lastReceived = EditorApplication.timeSinceStartup;
                while (TimeS + 1e-9 < end)
                {
                    double now = EditorApplication.timeSinceStartup;
                    if (now >= next) { Glove.Send(packet, packet.Length); next = now + 0.025; }
                    if (Link.Tick())
                    {
                        lastReceived = now;
                        if (double.IsNaN(start)) start = Link.Current.SimTimeSeconds;
                        View.Apply(World);
                        Result.max_display_position_error_m = Math.Max(Result.max_display_position_error_m, View.PositionError(World));
                        Result.display_only &= View.DisplayOnly;
                        Result.duration_s = TimeS;
                        Result.frames++;
                        Trace.WriteLine(JsonUtility.ToJson(new TraceRow { phase = label, time_s = TimeS,
                            qpos_rad = Link.Current.QposRad, world = World }));
                        sample?.Invoke(World);
                    }
                    if (now - lastReceived > 5) throw new InvalidOperationException("U3 object or touch feedback stopped.");
                    yield return null;
                }
                Trace.Flush();
                File.AppendAllText(Progress, $"{label}: t={TimeS:F2} s\n");
            }
        }

        static bool ThreeFingerContact(Wa100U3State world) =>
            world.tip_n[0] >= 0.10 && world.tip_n[1] >= 0.10 && world.tip_n[2] >= 0.10;

        sealed class LiftCheck
        {
            readonly int block;
            readonly double height;
            double[] relative;
            internal double Peak, Minimum = double.PositiveInfinity, Slip;
            internal bool Lost, Supported;
            internal LiftCheck(int block, Wa100U3State world) { this.block = block; height = world.blocks[block].pos_m[2]; }
            internal void RecordLift(Wa100U3State state)
            {
                Peak = Math.Max(Peak, state.blocks[block].pos_m[2] - height);
                Lost |= !ThreeFingerContact(state);
            }
            internal void RecordHold(Wa100U3State state)
            {
                RecordLift(state);
                Minimum = Math.Min(Minimum, state.blocks[block].pos_m[2] - height);
                Supported |= state.on_plane[block];
                double[] offset = state.blocks[block].pos_m.Zip(state.palm.pos_m, (a, b) => a - b).ToArray();
                relative ??= offset;
                Slip = Math.Max(Slip, Math.Sqrt(relative.Zip(offset, (a, b) => (a - b) * (a - b)).Sum()));
            }
            internal Gate Outcome(double holdTime) => new Gate { maximum_rise_m = Peak, hold_s = holdTime,
                minimum_hold_rise_m = Minimum, maximum_relative_slip_m = Slip, lost_opposing_contact = Lost,
                outcome = Minimum >= 0.12 && holdTime >= 3 && !Supported && !Lost && Slip <= 0.005 ? "lifted" : "did_not_hold_12cm" };
        }

        static void Save(Report report) => File.WriteAllText(Path.Combine(Folder, "unity_report.json"), JsonUtility.ToJson(report, true) + "\n");

        static IEnumerator Run()
        {
            if (!Application.isPlaying) throw new InvalidOperationException("U3 validation requires native Unity Play.");
            yield return null;
            foreach (var motor in Object.FindObjectsOfType<UnderwaterMotor>()) motor.enabled = false;
            foreach (var task in Object.FindObjectsOfType<UnderwaterGraspTask>()) task.enabled = false;
            foreach (var arm in Object.FindObjectsOfType<PicoArmPoseDriver>()) arm.enabled = false;
            var source = Object.FindObjectsOfType<Wa100UdexRealArticulationMapper>()
                .First(hand => hand.gameObject.scene.path == Scene && hand.MatchHandDriverAngles);
            var receiver = new GameObject("U3 isolated HandDriver replay").AddComponent<Network>();
            receiver.Port = GlovePort;
            source.Network = receiver;
            source.CharacterName = Role;
            var input = JsonUtility.FromJson<Inputs>(File.ReadAllText(Path.Combine(Folder, "grip_inputs.json")));
            yield return null;

            using var link = new Wa100U2Link(source, Wa100U3Display.Port);
            using var preview = new Wa100U3Preview(source, link);
            using var glove = new UdpClient();
            glove.Connect(IPAddress.Loopback, GlovePort);
            using var trace = new StreamWriter(Path.Combine(Folder, "trace.jsonl"));
            var result = new Report { unity_play = true, display_only = true };
            var run = new Playback { Link = link, View = preview, Glove = glove, Trace = trace, Result = result };
            var open = new float[6];
            var abs = input.blocks[0];
            var steel = input.blocks[1];
            var phase = run.Phase("abs_preshape", abs.pinch_deg, 0, 0.10, 4);
            while (phase.MoveNext()) yield return null;
            bool noInitialContact = run.World.loaded_fingers == 0 && run.World.on_plane.All(value => value);
            double approachStart = run.World.wrist_m[1];
            double absZ = run.World.pick_wrist_m[0][1];
            phase = run.Phase("abs_approach", abs.pinch_deg, 0, absZ, 8);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("abs_grip", abs.grip_deg, 0, absZ, 13);
            while (phase.MoveNext()) yield return null;
            var contact = run.World;
            double error = contact.tip_n.Zip(contact.touch_n, (a, b) => Math.Abs(a - b)).Max();
            bool gate2 = noInitialContact && approachStart - contact.wrist_m[1] >= 0.09 && contact.on_plane[0] &&
                ThreeFingerContact(contact) && contact.loaded_fingers == 3 && contact.point_count.Take(3).All(n => n > 0) &&
                contact.point_count.Take(3).Sum() > 3 && error < 0.02 && result.display_only && result.max_display_position_error_m < 0.0001;
            result.gate2_contact = new Gate { status = gate2 ? "pass" : "fail", tip_n = contact.tip_n, native_touch_n = contact.touch_n,
                loaded_fingers = contact.loaded_fingers, force_error_n = error };
            if (!gate2) { result.status = "stopped_at_gate2"; Save(result); yield break; }
            Save(result);
            preview.Capture(Path.Combine(Folder, "unity_contact.png"));

            var absLift = new LiftCheck(0, run.World);
            double absLiftZ = absZ + Wa100U3Display.LiftTargetM;
            phase = run.Phase("abs_lift", abs.grip_deg, 0, absLiftZ, 18, absLift.RecordLift);
            while (phase.MoveNext()) yield return null;
            double holdStart = run.TimeS;
            phase = run.Phase("abs_hold", abs.grip_deg, 0, absLiftZ, 21.3, absLift.RecordHold);
            while (phase.MoveNext()) yield return null;
            var check = absLift.Outcome(run.TimeS - holdStart);
            result.gate3_abs = check;
            if (check.outcome != "lifted") { check.status = "fail"; result.status = "stopped_at_gate3"; Save(result); yield break; }
            preview.Capture(Path.Combine(Folder, "unity_abs_hold.png"));
            phase = run.Phase("abs_lower", abs.grip_deg, 0, absZ, 25.3);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("abs_release", abs.pinch_deg, 0, absZ, 27.1);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("abs_retreat", abs.pinch_deg, 0, 0.10, 30);
            while (phase.MoveNext()) yield return null;
            check.rested_again = run.World.on_plane[0] && run.World.loaded_fingers == 0 && Math.Abs(run.World.blocks[0].pos_m[2] - 0.0175) < 0.001;
            check.status = check.rested_again ? "pass" : "fail";
            if (!check.rested_again) { result.status = "stopped_at_gate3"; Save(result); yield break; }
            Save(result);

            phase = run.Phase("park", open, 0, 0.10, 31);
            while (phase.MoveNext()) yield return null;
            double steelX = run.World.pick_wrist_m[1][0], steelZ = run.World.pick_wrist_m[1][1];
            phase = run.Phase("steel_preshape", steel.pinch_deg, steelX, 0.10, 36);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("steel_approach", steel.pinch_deg, steelX, steelZ, 40);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("steel_grip", steel.grip_deg, steelX, steelZ, 44);
            while (phase.MoveNext()) yield return null;
            if (!ThreeFingerContact(run.World))
            {
                result.gate4_steel.status = "fail";
                result.gate4_steel.outcome = "no_valid_initial_grip";
                result.status = "stopped_at_gate4";
                Save(result);
                yield break;
            }
            var steelLift = new LiftCheck(1, run.World);
            double steelLiftZ = steelZ + Wa100U3Display.LiftTargetM;
            phase = run.Phase("steel_lift", steel.grip_deg, steelX, steelLiftZ, 49, steelLift.RecordLift);
            while (phase.MoveNext()) yield return null;
            holdStart = run.TimeS;
            phase = run.Phase("steel_hold", steel.grip_deg, steelX, steelLiftZ, 52.3, steelLift.RecordHold);
            while (phase.MoveNext()) yield return null;
            check = steelLift.Outcome(run.TimeS - holdStart);
            if (check.outcome == "lifted") preview.Capture(Path.Combine(Folder, "unity_steel_hold.png"));
            if (check.outcome != "lifted") check.outcome = check.lost_opposing_contact ? "slipped" : "did_not_lift_12cm";
            result.gate4_steel = check;
            phase = run.Phase("steel_lower", steel.grip_deg, steelX, steelZ, 56);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("steel_release", steel.pinch_deg, steelX, steelZ, 57.4);
            while (phase.MoveNext()) yield return null;
            phase = run.Phase("steel_retreat", steel.pinch_deg, steelX, 0.10, 60);
            while (phase.MoveNext()) yield return null;
            check.rested_again = run.World.on_plane[1] && run.World.loaded_fingers == 0;
            check.status = check.rested_again ? "pass" : "fail";
            if (!check.rested_again) { result.status = "stopped_at_gate4"; Save(result); yield break; }
            result.status = "physical_gates_passed";
            Save(result);
        }
    }
}
