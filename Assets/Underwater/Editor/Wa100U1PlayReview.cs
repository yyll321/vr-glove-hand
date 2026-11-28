using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline
{
    [InitializeOnLoad]
    static class Wa100U1PlayReview
    {
        const string SurveyScene = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        const string OwnedPlay = "WA100.U1.PlayReview.Owned";
        static readonly string Project = Path.GetDirectoryName(Application.dataPath);
        static readonly string Folder = Path.Combine(Project, "Logs", "MuJoCo", "U1", "Play");
        static IEnumerator run;
        static double nextPoll;

        static Wa100U1PlayReview()
        {
            EditorApplication.update += Poll;
            EditorApplication.playModeStateChanged += ModeChanged;
        }

        [MenuItem("Tools/Underwater/U1 Review Four Poses in Play")]
        static void Start()
        {
            if (run != null) return;
            if (SceneManager.GetActiveScene().path != SurveyScene)
            {
                if (Enumerable.Range(0, SceneManager.sceneCount).Any(i => SceneManager.GetSceneAt(i).isDirty) ||
                    EditorApplication.isPlayingOrWillChangePlaymode)
                    throw new InvalidOperationException("Open the saved A1b survey scene before running the review.");
                EditorSceneManager.OpenScene(SurveyScene);
            }
            if (!File.Exists(Path.Combine(Folder, "reference.json")))
                throw new FileNotFoundException("Run u1_play_review.py prepare to generate the MuJoCo inputs.");
            if (Application.isPlaying) run = Review();
            else
            {
                SessionState.SetBool(OwnedPlay, true);
                Editor.UnderwaterPhysicsTestMode.Enter();
            }
        }

        static void ModeChanged(PlayModeStateChange change)
        {
            if (change == PlayModeStateChange.EnteredPlayMode && SessionState.GetBool(OwnedPlay, false)) run = Review();
            if (change == PlayModeStateChange.ExitingPlayMode && run != null) Finish("Play exited before the review finished.");
            if (change == PlayModeStateChange.EnteredEditMode) SessionState.EraseBool(OwnedPlay);
        }

        static void Poll()
        {
            if (run != null)
            {
                if (EditorApplication.isPaused) return;
                try { if (!run.MoveNext()) Finish(); }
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
            var stopped = run as IDisposable;
            run = null;
            stopped?.Dispose();
            if (error != null)
            {
                File.WriteAllText(Path.Combine(Folder, "error.txt"), error);
                Debug.LogError(error);
            }
            if (SessionState.GetBool(OwnedPlay, false)) EditorApplication.isPlaying = false;
        }

        [Serializable] sealed class CameraSpec { public Vector3 position = default, forward = default, up = default; public float fovy = 37; }
        [Serializable] sealed class ReferencePose { public string pose = ""; public Quaternion[] thumb = Array.Empty<Quaternion>(); }
        [Serializable] sealed class Reference
        {
            public ReferencePose[] poses = Array.Empty<ReferencePose>();
            public CameraSpec[] cameras = Array.Empty<CameraSpec>();
            public Vector3 middle_origin = default;
        }
        [Serializable] sealed class PoseReport
        {
            public string pose;
            public Wa100U1KinematicHand.Comparison angles;
            public float[] thumb_link_error_deg;
        }
        [Serializable] sealed class HoldReport
        {
            public double duration_s, play_fixed_time_s;
            public int samples;
            public float max_link_motion_mm, max_link_rotation_deg, max_downward_motion_mm, max_world_link_motion_mm;
            public bool physics_disabled_throughout;
            public string status;
        }
        [Serializable] sealed class HandReport
        {
            public string area;
            public PoseReport[] poses;
            public HoldReport hold = new HoldReport { physics_disabled_throughout = true };
        }
        [Serializable] sealed class Report
        {
            public bool unity_play;
            public string scene, unity_version, status;
            public HandReport[] hands;
        }

        sealed class Hand : IDisposable
        {
            internal Wa100U1KinematicHand display;
            internal Wa100UdexRealArticulationMapper source;
            internal Transform palm, pitch;
            internal Transform[] thumb, tracked;
            internal Vector3 mountOffset;
            internal HandReport result;
            Pose[] start;
            Vector3[] worldStart;

            internal void BeginHold()
            {
                start = tracked.Select(LocalPose).ToArray();
                worldStart = tracked.Select(part => part.position).ToArray();
            }

            Pose LocalPose(Transform part) => new Pose(palm.InverseTransformPoint(part.position), Quaternion.Inverse(palm.rotation) * part.rotation);

            internal void SampleHold()
            {
                var hold = result.hold;
                hold.samples++;
                hold.physics_disabled_throughout &= !source.gameObject.activeSelf && display.Available;
                for (int i = 0; i < tracked.Length; i++)
                {
                    var current = LocalPose(tracked[i]);
                    var diff = 1000 * (current.position - start[i].position);
                    hold.max_link_motion_mm = Mathf.Max(hold.max_link_motion_mm, diff.magnitude);
                    hold.max_downward_motion_mm = Mathf.Max(hold.max_downward_motion_mm, -diff.y);
                    hold.max_world_link_motion_mm = Mathf.Max(hold.max_world_link_motion_mm, 1000 * Vector3.Distance(tracked[i].position, worldStart[i]));
                    hold.max_link_rotation_deg = Mathf.Max(hold.max_link_rotation_deg, RotationError(current.rotation, start[i].rotation));
                }
            }

            public void Dispose() => display?.Dispose();
        }

        static IEnumerator Review()
        {
            if (!Application.isPlaying) throw new InvalidOperationException("Unity Play mode is required.");
            var reference = JsonUtility.FromJson<Reference>(File.ReadAllText(Path.Combine(Folder, "reference.json")));
            var map = Wa100U1JointMap.Load(Path.Combine(Project, "Sim", "MuJoCo", "u1_joint_map.json"));
            var hands = new List<Hand>();
            try
            {
                yield return null;
                var arms = Object.FindObjectsOfType<PicoArmPoseDriver>(true);
                var sources = Object.FindObjectsOfType<Wa100UdexRealArticulationMapper>(true)
                    .Where(source => source.gameObject.scene.path == SurveyScene).ToArray();
                foreach (var source in sources)
                {
                    var arm = arms.Single(candidate => candidate.Wrist && source.transform.IsChildOf(candidate.Wrist));
                    if (!source.gameObject.activeInHierarchy) throw new InvalidOperationException("Expected both survey hands active in Play.");
                    var hand = new Hand { source = source, display = new Wa100U1KinematicHand(source, map), result =
                        new HandReport { area = arm.SeabedArea ? "seabed" : "pool", poses = new PoseReport[reference.poses.Length] } };
                    hands.Add(hand);
                    var pivot = source.GetComponentsInChildren<ArticulationBody>(true).Single(body => body.name == "base_link");
                    hand.palm = hand.display.DisplayFor(pivot.transform);
                    var byName = source.JointMappings.ToDictionary(joint => joint.JointName,
                        joint => hand.display.DisplayFor(joint.Joint.transform));
                    hand.pitch = byName[Wa100U1JointMap.Pitch];
                    hand.thumb = new[] { byName["Thumb_J1_Yaw"], byName["Thumb_J2"], byName["Thumb_J3"] };
                    hand.tracked = byName.Values.ToArray();
                    hand.mountOffset = hand.palm.InverseTransformPoint(byName["Middle_Finger_J1"].position) - reference.middle_origin;
                }
                if (hands.Count != 2 || hands.Select(hand => hand.result.area).Distinct().Count() != 2)
                    throw new InvalidOperationException("Expected one water-pool and one seabed WA100.");

                for (int i = 0; i < reference.poses.Length; i++)
                {
                    var pose = reference.poses[i];
                    var frame = ReadPose(pose.pose);
                    foreach (var hand in hands) hand.display.Apply(frame);
                    int writtenAt = Time.frameCount;
                    while (Time.frameCount == writtenAt) yield return null;
                    foreach (var hand in hands)
                    {
                        string prefix = hand.result.area + "_" + pose.pose;
                        Capture(hand, reference.cameras[0], prefix + "_oblique.png", false);
                        Capture(hand, reference.cameras[1], prefix + "_thumb.png", true);
                        if (pose.pose == "open" || pose.pose == "full")
                            Capture(hand, reference.cameras[0], prefix + "_pitch_zero.png", true, true);
                        hand.result.poses[i] = new PoseReport { pose = pose.pose, angles = hand.display.Compare(frame),
                            thumb_link_error_deg = hand.thumb.Select((link, axis) => RotationError(
                                Quaternion.Inverse(hand.palm.rotation) * link.rotation, pose.thumb[axis])).ToArray() };
                    }
                    File.AppendAllText(Path.Combine(Folder, "progress.txt"), $"{pose.pose}: both hands captured in frame {Time.frameCount}\n");
                }

                var full = ReadPose("full");
                foreach (var hand in hands) hand.display.Apply(full);
                int fullAt = Time.frameCount;
                while (Time.frameCount == fullAt) yield return null;
                foreach (var hand in hands) hand.BeginHold();
                File.AppendAllText(Path.Combine(Folder, "progress.txt"), "Full hold started for both hands.\n");
                double start = Time.realtimeSinceStartupAsDouble, fixedStart = Time.fixedTimeAsDouble;
                int sampledFrame = -1;
                do
                {
                    if (Time.frameCount != sampledFrame)
                    {
                        foreach (var hand in hands) hand.SampleHold();
                        sampledFrame = Time.frameCount;
                    }
                    yield return null;
                } while (Time.realtimeSinceStartupAsDouble - start < 30);
                foreach (var hand in hands)
                {
                    hand.SampleHold();
                    var hold = hand.result.hold;
                    hold.duration_s = Time.realtimeSinceStartupAsDouble - start;
                    hold.play_fixed_time_s = Time.fixedTimeAsDouble - fixedStart;
                    hold.status = hold.duration_s >= 30 && hold.play_fixed_time_s >= 29 && hold.samples > 30 &&
                        hold.physics_disabled_throughout && hold.max_link_motion_mm < 0.2f && hold.max_link_rotation_deg < 0.05f &&
                        hand.display.Compare(full).status == "pass" ? "pass" : "fail";
                }
                bool pass = hands.All(hand => hand.result.hold.status == "pass" && hand.result.poses.All(pose =>
                    pose.angles.status == "pass" && pose.thumb_link_error_deg.All(error => error < 0.1f)));
                var report = new Report { unity_play = Application.isPlaying, scene = SurveyScene, unity_version = Application.unityVersion,
                    hands = hands.Select(hand => hand.result).ToArray(), status = pass ? "pass" : "fail" };
                File.WriteAllText(Path.Combine(Folder, "report.json"), JsonUtility.ToJson(report, true) + "\n");
            }
            finally { foreach (var hand in hands) hand.Dispose(); }
        }

        static Wa100U1Frame ReadPose(string pose) => Wa100U1Frame.Decode(File.ReadAllBytes(Path.Combine(Folder, pose + "_frame.json")));

        static float RotationError(Quaternion actual, Quaternion expected)
        {
            var delta = Quaternion.Inverse(expected) * actual;
            return 2 * Mathf.Atan2(new Vector3(delta.x, delta.y, delta.z).magnitude, Mathf.Abs(delta.w)) * Mathf.Rad2Deg;
        }

        static bool FourFingerMesh(Transform part, Transform root)
        {
            for (var link = part; link && link != root; link = link.parent)
                if (link.name.Contains("_Finger_")) return true;
            return false;
        }

        static void Capture(Hand hand, CameraSpec spec, string filename, bool thumbOnly, bool close = false)
        {
            const int Width = 600, Height = 560, Layer = 30;
            var renderers = hand.display.DisplayRoot.GetComponentsInChildren<MeshRenderer>()
                .Where(renderer => renderer.enabled && (!thumbOnly || !FourFingerMesh(renderer.transform, hand.palm))).ToArray();
            if (renderers.Length == 0) throw new InvalidOperationException("The WA100 display has no active renderers.");
            int[] layers = renderers.Select(renderer => renderer.gameObject.layer).ToArray();
            var cameraObject = new GameObject("U1 WA100 review camera");
            var lightObject = new GameObject("U1 WA100 review light");
            var camera = cameraObject.AddComponent<Camera>();
            camera.enabled = false;
            camera.stereoTargetEye = StereoTargetEyeMask.None;
            var urp = camera.GetUniversalAdditionalCameraData();
            urp.allowXRRendering = false;
            urp.renderPostProcessing = false;
            camera.cullingMask = 1 << Layer;
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.085f, 0.105f, 0.135f);
            camera.nearClipPlane = 0.002f;
            camera.farClipPlane = 2;
            camera.fieldOfView = spec.fovy;
            camera.aspect = (float)Width / Height;
            Vector3 forward = hand.palm.TransformDirection(spec.forward);
            Vector3 position = close ? hand.pitch.position - forward * (0.19f * hand.palm.lossyScale.x) :
                hand.palm.TransformPoint(spec.position + hand.mountOffset);
            camera.transform.SetPositionAndRotation(position, Quaternion.LookRotation(forward, hand.palm.TransformDirection(spec.up)));

            var light = lightObject.AddComponent<Light>();
            light.type = LightType.Directional;
            light.intensity = 1.35f;
            light.cullingMask = 1 << Layer;
            light.transform.rotation = Quaternion.LookRotation(forward + camera.transform.up * -0.35f + camera.transform.right * 0.25f);
            var target = RenderTexture.GetTemporary(Width, Height, 24, RenderTextureFormat.ARGB32);
            var pixels = new Texture2D(Width, Height, TextureFormat.RGB24, false);
            var previous = RenderTexture.active;
            try
            {
                foreach (var renderer in renderers) renderer.gameObject.layer = Layer;
                RenderPipeline.SubmitRenderRequest(camera, new UniversalRenderPipeline.SingleCameraRequest { destination = target });
                RenderTexture.active = target;
                pixels.ReadPixels(new Rect(0, 0, Width, Height), 0, 0);
                pixels.Apply();
                File.WriteAllBytes(Path.Combine(Folder, filename), pixels.EncodeToPNG());
            }
            finally
            {
                for (int i = 0; i < renderers.Length; i++) renderers[i].gameObject.layer = layers[i];
                light.enabled = false;
                RenderTexture.active = previous;
                RenderTexture.ReleaseTemporary(target);
                Object.Destroy(pixels);
                Object.Destroy(cameraObject);
                Object.Destroy(lightObject);
            }
        }
    }
}
