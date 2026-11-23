using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;
using UnityEngine.XR;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterPresenceReview
    {
        internal const string Folder = "Logs/LivePreviewReview";
        const string Key = "Underwater.PresenceReview.OwnedPlay";
        static double nextPoll, nextSample, deadline;
        static int eyeDraws;
        static UnderwaterHeadTracking head;
        static readonly List<XRDisplaySubsystem> displays = new List<XRDisplaySubsystem>();
        static UnderwaterPresenceReview()
        {
            EditorApplication.update += Update;
            EditorApplication.playModeStateChanged += State;
            RenderPipelineManager.endCameraRendering += EndCamera;
        }

        [MenuItem("Tools/Underwater/Presence Research/Capture project views and check Live Preview")]
        static void StartReview()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode ||
                SceneManager.GetActiveScene().name != "UnderwaterRadarSurveyEditable")
            {
                Debug.LogWarning("Open UnderwaterRadarSurveyEditable and exit Play before starting a review.");
                return;
            }
            Directory.CreateDirectory(Folder);
            SessionState.SetBool(Key, true);
            EditorApplication.isPlaying = true;
        }

        static void State(PlayModeStateChange state)
        {
            if (!SessionState.GetBool(Key, false)) return;
            if (state == PlayModeStateChange.EnteredPlayMode)
            {
                deadline = EditorApplication.timeSinceStartup + 70;
                eyeDraws = 0;
                File.WriteAllText(Folder + "/play-state.txt", "playing");
                File.WriteAllText(Folder + "/phase-history.txt", DateTime.Now.ToString("O") + " review started\n");
                File.WriteAllText(Folder + "/unity-stream.csv",
                    "local_time,app_frame,eye_draws,display_running,passes,eye_allow_xr,stereo_enabled,present_count,root_yaw\n");
                new GameObject("Presence review - transient").AddComponent<PresenceReviewCapture>();
            }
            if (state == PlayModeStateChange.EnteredEditMode)
            {
                File.WriteAllText(Folder + "/play-state.txt", "edit");
                SessionState.EraseBool(Key);
            }
        }

        static void EndCamera(ScriptableRenderContext context, Camera camera)
        {
            if (head && camera == head.eye) eyeDraws++;
        }

        static void Update()
        {
            double now = EditorApplication.timeSinceStartup;
            if (now < nextPoll || EditorApplication.isCompiling || EditorApplication.isUpdating) return;
            nextPoll = now + .25;
            const string request = Folder + "/capture.request";
            if (!EditorApplication.isPlayingOrWillChangePlaymode && File.Exists(request))
            {
                File.Delete(request);
                StartReview();
                return;
            }
            if (!SessionState.GetBool(Key, false) || !EditorApplication.isPlaying || deadline <= 0) return;
            if (now >= deadline) { EditorApplication.isPlaying = false; return; }
            if (now < nextSample) return;
            nextSample = now + 1;
            if (!head) head = Object.FindObjectOfType<UnderwaterHeadTracking>();
            if (!head || !head.eye) return;
            displays.Clear();
            SubsystemManager.GetInstances(displays);
            var display = displays.Find(d => d.running);
            int present = -1;
            if (display != null && display.TryGetFramePresentCount(out int count)) present = count;
            var eye = head.eye;
            File.AppendAllText(Folder + "/unity-stream.csv", string.Format(CultureInfo.InvariantCulture,
                "{0:O},{1},{2},{3},{4},{5},{6},{7},{8:F2}\n", DateTime.Now, Time.frameCount, eyeDraws,
                display != null, display?.GetRenderPassCount() ?? 0, eye.GetUniversalAdditionalCameraData().allowXRRendering,
                eye.stereoEnabled, present, eye.transform.eulerAngles.y));
        }
    }

    public sealed class PresenceReviewCapture : MonoBehaviour
    {
        const string Folder = UnderwaterPresenceReview.Folder;
        Camera observer;
        RenderTexture target;
        IEnumerator Start()
        {
            var motor = FindObjectOfType<UnderwaterMotor>();
            var model = FindObjectOfType<UnderwaterSensoryHydrodynamics>();
            if (!motor || !model) throw new InvalidOperationException("Review requires the underwater research scene.");
            yield return new WaitForSecondsRealtime(3);
            if(File.Exists(Folder+"/natural-demo.request"))
            {
                File.Delete(Folder+"/natural-demo.request");
                UnderwaterReportDemo.Apply(true);
            }
            if (File.Exists(Folder + "/paired-capture.request"))
            {
                File.Delete(Folder + "/paired-capture.request");
                if (motor.InSeabed) motor.SwitchArea();
                yield return CompareDisplay("01-pool", motor);
                motor.SwitchArea();
                yield return CompareDisplay("02-sea", motor);
                var console = FindObjectOfType<UnderwaterTaskConsole>();
                if (File.Exists(Folder + "/yaw.request"))
                {
                    File.Delete(Folder + "/yaw.request");
                    RotateRig(motor, 25);
                    yield return CompareDisplay("03-sea-yaw25", motor);
                    RotateRig(motor, -25);
                    yield return CompareDisplay("04-sea-yaw-restored", motor);
                }
                else
                {
                    bool visible = console.visible;
                    console.visible = false;
                    motor.SwitchArea();
                    yield return CompareDisplay("03-pool-panel-idle", motor);
                    motor.SwitchArea();
                    yield return CompareDisplay("04-sea-panel-idle", motor);
                    console.visible = visible;
                }
            }
            else yield return new WaitForSecondsRealtime(9);
            var go = new GameObject("Presence review - offscreen camera");
            go.transform.SetParent(transform);
            observer = go.AddComponent<Camera>();
            observer.CopyFrom(motor.origin.Camera);
            observer.enabled = false;
            observer.stereoTargetEye = StereoTargetEyeMask.None;
            observer.nearClipPlane = .018f;
            observer.cullingMask &= ~(1 << 5);
            observer.GetUniversalAdditionalCameraData().allowXRRendering = false;
            target = new RenderTexture(1440, 900, 24, RenderTextureFormat.ARGB32);
            target.Create();
            observer.targetTexture = target;
            if (!motor.InSeabed) motor.SwitchArea();
            yield return new WaitForSecondsRealtime(1.5f);
            var task = FindObjectsOfType<UnderwaterGraspTask>().First(t => t.arm.SeabedArea);
            var rov = FindObjectsOfType<UnderwaterRovMovement>().First(v => v.seabed);
            var bench = task.GetComponentInChildren<UnderwaterGraspBench>();
            Vector3 hull = rov.transform.TransformPoint(rov.collisionCentre);
            Vector3 palm = task.PalmPoint;
            Vector3 sand = bench.sand.bounds.center;
            Vector3 work = Vector3.Lerp(palm, sand, .56f);
            Vector3 center = Vector3.Lerp(hull, work, .45f);
            File.WriteAllText(Folder + "/views.txt", "Unity Play | staged external camera | " + DateTime.Now.ToString("O") +
                "\nhull=" + hull + " palm=" + palm + " sand=" + sand + "\n");
            foreach (int side in new[] { -1, 1 })
            {
                Shot("survey" + side, center + new Vector3(3.2f * side, 1.2f, -3.1f), center, 49);
                Shot("wrist" + side, work + new Vector3(.62f * side, .39f, -.48f), work, 45);
            }
            var item = task.targets.Where(t => t && t.Body && !t.Held && !t.Delivered)
                .OrderBy(t => Vector3.Distance(t.transform.position, palm)).First();
            // Standardized free drop in this disposable Play session. No human grasp or trial is recorded.
            Vector3 from = item.transform.position + Vector3.up * .22f;
            item.Body.interpolation = RigidbodyInterpolation.None;
            item.transform.position = item.Body.position = from;
            item.Body.velocity = Vector3.zero;
            item.Body.angularVelocity = Vector3.zero;
            item.Body.WakeUp();
            Physics.SyncTransforms();
            Vector3 look = from - Vector3.up * .12f;
            Vector3 pos = look + new Vector3(.37f, .17f, -.44f);
            float initialTime = Time.fixedTime;
            Shot("drop-start", pos, look, 46);
            for (int i = 0; i < 12; i++) yield return new WaitForFixedUpdate();
            File.AppendAllText(Folder + "/views.txt", $"item={item.targetId} start={from:F5} end={item.Body.position:F5} " +
                $"fixed_elapsed={Time.fixedTime - initialTime:F4} simulated_current={model.Current.farCurrent:F4} " +
                $"stage={model.Current.stage} drag={model.applyFreeObjectDrag}\n");
            Shot("drop-end", pos, look, 46);
            File.AppendAllText(Folder + "/views.txt", "complete\n");
            EditorApplication.isPlaying = false;
        }

        static void RotateRig(UnderwaterMotor motor, float degrees)
        {
            motor.origin.RotateAroundCameraUsingOriginUp(degrees);
            var body = motor.GetComponent<Rigidbody>();
            body.position = motor.transform.position;
            body.rotation = motor.transform.rotation;
        }

        IEnumerator CompareDisplay(string phase, UnderwaterMotor motor)
        {
            yield return new WaitForSecondsRealtime(1.2f);
            bool captured = false;
            void CaptureContext(ScriptableRenderContext context, List<Camera> cameras)
            {
                if (captured || !cameras.Contains(motor.origin.Camera)) return;
                captured = true;
                ReadEyes(phase, motor.origin.Camera);
            }
            RenderPipelineManager.endContextRendering += CaptureContext;
            try { yield return new WaitForSecondsRealtime(.35f); }
            finally { RenderPipelineManager.endContextRendering -= CaptureContext; }
            File.WriteAllText(Folder + "/phase.txt", phase);
            var console = FindObjectOfType<UnderwaterTaskConsole>();
            var eye = motor.origin.Camera.transform;
            File.AppendAllText(Folder + "/phase-history.txt", $"{DateTime.Now:O} {phase} eye={eye.position:F3} yaw={eye.eulerAngles.y:F2} panel={console.visible} panel_updates={console.CaptureCount}\n");
            yield return new WaitForSecondsRealtime(4);
        }

        static void ReadEyes(string phase, Camera eye)
        {
            var displays = new List<XRDisplaySubsystem>();
            SubsystemManager.GetInstances(displays);
            var display = displays.Find(d => d.running);
            if (display != null)
            {
                for (int i = 0; i < display.GetRenderPassCount(); i++)
                {
                    XRDisplaySubsystem.XRRenderPass pass;
                    try { display.GetRenderPass(i, out pass); }
                    catch (IndexOutOfRangeException)
                    {
                        File.AppendAllText(Folder + "/phase-history.txt", $"{phase} pass={i} advertised but unreadable\n");
                        continue;
                    }
                    var rt = display.GetRenderTextureForRenderPass(i);
                    pass.GetRenderParameter(eye, 0, out var param);
                    File.AppendAllText(Folder + "/phase-history.txt", $"{phase} pass={i} rt={rt} dim={pass.renderTargetDesc.dimension} view_position={param.view.inverse.GetColumn(3):F3}\n");
                    if (!rt) continue;
                    string path = Folder + "/" + phase + "-eye" + i + ".png";
                    int width = rt.width, height = rt.height;
                    AsyncGPUReadback.Request(rt, 0, TextureFormat.RGBA32, request =>
                    {
                        if (request.hasError) return;
                        var pixels = new Texture2D(width, height, TextureFormat.RGBA32, false);
                        try
                        {
                            pixels.SetPixelData(request.GetData<byte>(0), 0);
                            pixels.Apply();
                            File.WriteAllBytes(path, pixels.EncodeToPNG());
                        }
                        finally { Destroy(pixels); }
                    });
                }
            }
        }

        void Shot(string name, Vector3 position, Vector3 look, float fov)
        {
            observer.transform.SetPositionAndRotation(position, Quaternion.LookRotation(look - position, Vector3.up));
            observer.fieldOfView = fov;
            var old = RenderTexture.active;
            var pixels = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
            try
            {
                RenderPipeline.SubmitRenderRequest(observer, new UniversalRenderPipeline.SingleCameraRequest { destination = target });
                RenderTexture.active = target;
                pixels.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
                pixels.Apply();
                File.WriteAllBytes(Path.Combine(Folder, name + ".png"), pixels.EncodeToPNG());
            }
            finally { RenderTexture.active = old; Destroy(pixels); }
        }

        void OnDestroy()
        {
            if (observer) observer.targetTexture = null;
            if (target) { target.Release(); Destroy(target); }
        }
    }
}
