using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;

namespace UnderwaterBaseline.Editor
{
    // Operate on the actual shared-physics mesh in Play. The first three
    // holds train the session only; subsequent holds never update the guide.
    [InitializeOnLoad]
    public sealed class Wa100SessionReview : EditorWindow
    {
        const string Pending = "WA100.SessionReview.Pending";
        const string Scene = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        const string Folder = "Logs/MuJoCo/ObjectBridge/GlovePrecision/UnityPlay";
        static readonly string[] Actions = { "张手放松", "拇食指尖相对，留 1 厘米", "拇食指尖轻触，不用力" };
        static readonly int[] Plan = { 0,1,2, 0,1,2,0, 1,2,0, 1,2,0 };
        static readonly string[] Labels = { "open", "hover", "touch" };
        Wa100MuJoCoObjectBridge bridge;
        Wa100MuJoCoObjectBridge.PinchMode oldGuideMode;
        bool oldContinuous;
        UnderwaterGraspTask task;
        UnderwaterGraspTarget.DriveMode[] oldModes;
        Camera closeup;
        RenderTexture texture;
        Transform palm;
        Renderer[] meshes;
        int[] layers;
        string message = "等待 Unity 场景初始化", directory;
        StreamWriter log;
        double start, nextStatus;
        long lastStep = -1, lastRaw;
        int phase = -1;
        bool saved;
        int HoldSeconds = 7;
        float side = 1;
        static Wa100SessionReview()
        {
            EditorApplication.playModeStateChanged += state => {
                if (state == PlayModeStateChange.EnteredPlayMode && SessionState.GetBool(Pending, false))
                {
                    SessionState.EraseBool(Pending);
                    EditorApplication.delayCall += Open;
                }
                if (state == PlayModeStateChange.EnteredEditMode) SessionState.EraseBool(Pending);
            };
        }

        [MenuItem("Tools/Underwater/WA100/Session Pinch Review")]
        public static void StartReview()
        {
            if (EditorApplication.isPlaying) { Open(); return; }
            if (EditorApplication.isPlayingOrWillChangePlaymode) return;
            if (SceneManager.GetActiveScene().path != Scene)
            {
                if (Enumerable.Range(0, SceneManager.sceneCount).Any(i => SceneManager.GetSceneAt(i).isDirty))
                    throw new InvalidOperationException("请先保存当前场景。");
                EditorSceneManager.OpenScene(Scene);
            }
            Directory.CreateDirectory(Folder);
            SessionState.SetBool(Pending, true);
            UnderwaterPhysicsTestMode.Enter();
        }

        static void Open()
        {
            Directory.CreateDirectory(Folder);
            var win = GetWindow<Wa100SessionReview>(true, "WA100  ·  手套实戴验收", true);
            win.minSize = new Vector2(580, 600);
            win.position = new Rect(80, 65, 640, 650);
            win.ShowUtility();
            win.Focus();
        }

        void Bind()
        {
            var candidate = FindObjectOfType<Wa100MuJoCoObjectBridge>();
            if (!candidate || !candidate.CurrentTask) return;
            if (candidate.SharedHandRequested) { message = "请先结束其他窗口的 MuJoCo 同步。"; return; }
            bridge = candidate;
            task = bridge.CurrentTask;
            oldGuideMode = bridge.GuideMode;
            oldContinuous = bridge.ContinuousRetargetRequested;
            oldModes = task.targets.Select(t => t.Mode).ToArray();
            foreach (var target in task.targets) target.Mode = UnderwaterGraspTarget.DriveMode.MuJoCo;
            bridge.GuideMode = Wa100MuJoCoObjectBridge.PinchMode.Session;
            bridge.ContinuousRetargetRequested = bridge.SharedHandRequested = true;
            message = "张开右手。等校零结束后点开始。";
        }

        bool Fresh => bridge && bridge.SharedHandFeedbackFresh && bridge.TrackingGlove &&
            bridge.SessionGuide.Fresh((DateTime.UtcNow.Ticks - DateTime.UnixEpoch.Ticks) / 10);

        void ShowHand()
        {
            if (!bridge.SharedHandVisible) return;
            if (!palm)
            {
                var root = GameObject.Find("WA100 MuJoCo display");
                if (!root) return;
                palm = root.GetComponentsInChildren<Transform>().First(t => t.name == "base_link");
                meshes = root.GetComponentsInChildren<MeshRenderer>().Where(r => r.enabled).Cast<Renderer>().ToArray();
                layers = meshes.Select(r => r.gameObject.layer).ToArray();
                foreach (var mesh in meshes) mesh.gameObject.layer = 30;
                var go = new GameObject("WA100 Play close-up") { hideFlags = HideFlags.HideAndDontSave };
                closeup = go.AddComponent<Camera>();
                closeup.GetUniversalAdditionalCameraData().allowXRRendering = false;
                closeup.stereoTargetEye = StereoTargetEyeMask.None;
                closeup.cullingMask = 1 << 30;
                closeup.clearFlags = CameraClearFlags.SolidColor;
                closeup.backgroundColor = new Color(.10f, .15f, .20f);
                closeup.nearClipPlane = .01f;
                closeup.fieldOfView = 32;
                texture = new RenderTexture(840, 600, 24);
                texture.Create();
                closeup.targetTexture = texture;
            }
            var bounds = meshes[0].bounds;
            foreach (var mesh in meshes) bounds.Encapsulate(mesh.bounds);
            var direction = palm.TransformDirection(new Vector3(side, .25f, .32f)).normalized;
            closeup.transform.SetPositionAndRotation(bounds.center + direction * bounds.size.magnitude * 1.65f,
                Quaternion.LookRotation(-direction, palm.up));
        }

        void SaveImage(string file)
        {
            if (!texture) return;
            var previous = RenderTexture.active;
            var image = new Texture2D(texture.width, texture.height, TextureFormat.RGB24, false);
            try
            {
                RenderTexture.active = texture;
                image.ReadPixels(new Rect(0, 0, texture.width, texture.height), 0, 0);
                image.Apply();
                File.WriteAllBytes(file, image.EncodeToPNG());
            }
            finally { RenderTexture.active = previous; DestroyImmediate(image); }
        }

        void Begin(int seconds)
        {
            HoldSeconds = seconds;
            lastRaw = bridge.LastGloveUs;
            lastStep = bridge.SimStep;
            bridge.ResetSessionGuide();
            directory = Path.Combine(Folder, DateTime.Now.ToString("yyyyMMdd-HHmmss-fff"));
            Directory.CreateDirectory(directory);
            log = new StreamWriter(Path.Combine(directory, "display.csv"));
            log.WriteLine("phase,pose,elapsed,step,source_us,tracking,progress,gap_mm,contact,display_error_deg,ms,hold_s");
            raw = new StreamWriter(Path.Combine(directory, "glove.csv"));
            raw.WriteLine("phase,pose,source_us,role," + string.Join(",", GlovePinchGuide.RightKeys));
            phase = 0;
            saved = false;
            start = EditorApplication.timeSinceStartup;
            message = "标定时稳住手腕，每个动作保持到倒计时结束";
        }

        StreamWriter raw;
        void StopTest(string reason)
        {
            log?.Dispose(); raw?.Dispose();
            log = raw = null;
            phase = -1;
            message = reason;
        }

        void Update()
        {
            if (!EditorApplication.isPlaying) { Close(); return; }
            if (!bridge) Bind();
            if (!bridge) return;
            if (bridge.CurrentTask != task || bridge.GuideMode != Wa100MuJoCoObjectBridge.PinchMode.Session)
            { Close(); return; }
            ShowHand();
            double now = EditorApplication.timeSinceStartup;
            if (now >= nextStatus)
            {
                File.WriteAllText(Path.Combine(Folder,"status.txt"), $"{message} phase={phase} link={bridge.RetargetStatus} fresh={Fresh} step={bridge.SimStep} gap={1000*bridge.DistalGapMetres:F2} issue={bridge.LastPacketIssue}");
                nextStatus = now + 1;
            }
            Repaint();
            if (phase < 0) return;
            if (EditorApplication.isPaused || bridge.SessionGuide.Count != Math.Min(phase, 3))
            { StopTest("播放暂停、角色变化或推流中断，请重新开始。"); return; }
            double elapsed = now - start;
            string label = Labels[Plan[phase]];
            if (bridge.LastGloveUs > lastRaw && bridge.LastGloveAngles != null && bridge.SessionGuide.Role != null)
            {
                lastRaw = bridge.LastGloveUs;
                string role = bridge.SessionGuide.Role.Replace("\"", "\"\"");
                raw.WriteLine($"{phase},{label},{lastRaw},\"{role}\"," +
                    string.Join(",", bridge.LastGloveAngles.Select(v => v.ToString("R", System.Globalization.CultureInfo.InvariantCulture))));
            }
            if (bridge.SimStep != lastStep)
            {
                lastStep = bridge.SimStep;
                log.WriteLine(FormattableString.Invariant($"{phase},{label},{elapsed:F4},{lastStep},{bridge.DisplayGloveUs},{(Fresh?1:0)},{bridge.PinchProgress:F5},{1000*bridge.DistalGapMetres:F4},{(bridge.TipContact?1:0)},{bridge.MaxDisplayErrorDegrees:F6},{bridge.GloveToDisplayMs:F2},{HoldSeconds}"));
            }
            if (!saved && phase >= 4 && elapsed >= HoldSeconds - .35 && Fresh)
            {
                SaveImage(Path.Combine(directory, $"{phase:D2}-{label}.png"));
                saved = true;
            }
            if (elapsed < HoldSeconds) return;
            log.Flush(); raw.Flush();
            if (phase < 3)
            {
                var guide = bridge.SessionGuide;
                guide.Record((DateTime.UtcNow.Ticks - DateTime.UnixEpoch.Ticks) / 10);
                if (guide.Count != phase + 1)
                {
                    message = guide.Error ?? "角色变化，请重新开始";
                    if (guide.Count != phase) { StopTest(message); return; }
                    start = now;
                    return;
                }
            }
            if (++phase == Plan.Length) { StopTest("验收结束，可自由活动或关闭本窗口。"); return; }
            start = now;
            saved = false;
            message = phase < 3 ? "校正本次佩戴" : "参数已固定，按提示动作";
        }

        void OnGUI()
        {
            var title = new GUIStyle(EditorStyles.boldLabel) { fontSize = 22, alignment = TextAnchor.MiddleCenter };
            string cue = phase >= 0 ? $"{Actions[Plan[phase]]}    {Math.Max(0, HoldSeconds - (EditorApplication.timeSinceStartup-start)):F1} 秒" : "WA100  ·  本次佩戴";
            if (phase >= 0) title.normal.textColor = Plan[phase] == 2 ? new Color(1f,.64f,.23f) :
                Plan[phase] == 1 ? new Color(.25f,.75f,1f) : new Color(.35f,.82f,.48f);
            GUILayout.Label(cue, title, GUILayout.Height(40));
            if (phase >= 0 && phase+1 < Plan.Length) GUILayout.Label("下一步    " + Actions[Plan[phase+1]]);
            GUILayout.Label(message, EditorStyles.wordWrappedLabel);
            var rect = GUILayoutUtility.GetRect(200, 420, GUILayout.ExpandWidth(true), GUILayout.ExpandHeight(true));
            if (texture) GUI.DrawTexture(rect, texture, ScaleMode.ScaleToFit);
            if (bridge && !string.IsNullOrEmpty(bridge.LastPacketIssue))
                GUILayout.Label("回包异常  " + bridge.LastPacketIssue);
            if (bridge)
                GUILayout.Label($"  {bridge.RetargetStatus}    末节间隙 {1000*bridge.DistalGapMetres:F1} mm    {(Fresh ? bridge.TipContact ? "模拟接触" : "分开" : "等待新帧")}    进度 {phase+1}/{Plan.Length}");
            if (phase < 0)
            {
                if (bridge && bridge.SessionGuide.SessionWarning != null)
                    EditorGUILayout.HelpBox(bridge.SessionGuide.SessionWarning, MessageType.Warning);
                using (new EditorGUI.DisabledScope(!Fresh || !texture))
                using (new EditorGUILayout.HorizontalScope())
                {
                    if (GUILayout.Button("慢速验收  ·  每步 7 秒，共 91 秒", GUILayout.Height(36))) Begin(7);
                    if (GUILayout.Button("常速验收  ·  每步 5 秒，共 65 秒", GUILayout.Height(36))) Begin(5);
                }
            }
            else if (GUILayout.Button("中止本轮")) StopTest("本轮已中止");
            if (GUILayout.Button("切换观察面")) side *= -1;
        }

        void OnDisable()
        {
            StopTest("");
            if (closeup) DestroyImmediate(closeup.gameObject);
            if (texture) { texture.Release(); DestroyImmediate(texture); }
            if (layers != null) for (int i = 0; i < layers.Length; i++)
                if (meshes[i]) meshes[i].gameObject.layer = layers[i];
            if (!bridge) return;
            bridge.SharedHandRequested = false;
            bridge.ContinuousRetargetRequested = oldContinuous;
            if (bridge.GuideMode == Wa100MuJoCoObjectBridge.PinchMode.Session) bridge.GuideMode = oldGuideMode;
            if (task && oldModes != null) for (int i = 0; i < oldModes.Length; i++)
                if (task.targets[i]) task.targets[i].Mode = oldModes[i];
        }
    }
}
