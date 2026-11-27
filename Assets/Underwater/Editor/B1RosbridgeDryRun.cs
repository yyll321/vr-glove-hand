using System;
using System.IO;
using System.Threading.Tasks;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace UnderwaterBaseline
{
    public sealed class B1RosbridgeDryRunWindow : EditorWindow
    {
        GameObject pivot;
        PicoArmPoseDriver arm;
        B1VirtualArm scenePose;
        B1DryRunClient client;
        Task pending;
        bool dragging;
        bool holdPending;
        float requestedDeg;
        double lastUpdate;
        double nextSend;
        string status = "未连接";

        internal static float PreviewAngle(Transform preview) => Mathf.DeltaAngle(0, preview.localEulerAngles.y);
        internal static string LogPath => Path.GetFullPath(Path.Combine(Application.dataPath, "..", "Logs", "B1", "unity.jsonl"));
        float DisplayedAngle => scenePose != null
            ? (scenePose.IsAvailable ? scenePose.JointOffsetDeg(0) : 0)
            : (pivot ? PreviewAngle(pivot.transform) : 0);

        [MenuItem("Tools/Underwater/B1 Single Joint Dry Run")]
        public static void Open() => GetWindow<B1RosbridgeDryRunWindow>("B1 本机联调");

        void OnEnable()
        {
            pivot = new GameObject("B1 offline preview joint") { hideFlags = HideFlags.HideAndDontSave };
            if (Application.isPlaying) arm = B1VirtualArm.DefaultArm();
            lastUpdate = EditorApplication.timeSinceStartup;
            EditorApplication.update += Tick;
            EditorApplication.playModeStateChanged += OnPlayModeChanged;
        }

        void OnDisable()
        {
            EditorApplication.update -= Tick;
            EditorApplication.playModeStateChanged -= OnPlayModeChanged;
            Disconnect();
            if (pivot) DestroyImmediate(pivot);
        }

        void OnPlayModeChanged(PlayModeStateChange change)
        {
            if (change == PlayModeStateChange.ExitingEditMode || change == PlayModeStateChange.ExitingPlayMode)
                Disconnect();
            if (change == PlayModeStateChange.EnteredPlayMode)
            {
                if (!pivot) pivot = new GameObject("B1 offline preview joint") { hideFlags = HideFlags.HideAndDontSave };
                arm = B1VirtualArm.DefaultArm();
            }
            Repaint();
        }

        void OnLostFocus() => EndDrag();

        void OnGUI()
        {
            EditorGUILayout.LabelField("单关节 rosbridge 本机联调", EditorStyles.boldLabel);
            EditorGUILayout.HelpBox("只连接本机模拟接收器。", MessageType.Info);
            if (Application.isPlaying)
            {
                using (new EditorGUI.DisabledScope(client != null))
                    arm = (PicoArmPoseDriver)EditorGUILayout.ObjectField("场景机械臂", arm, typeof(PicoArmPoseDriver), true);
            }
            EditorGUILayout.SelectableLabel(B1DryRunClient.Endpoint, EditorStyles.textField,
                                            GUILayout.Height(EditorGUIUtility.singleLineHeight));
            using (new EditorGUILayout.HorizontalScope())
            {
                using (new EditorGUI.DisabledScope(client != null || (Application.isPlaying && !B1VirtualArm.CanBind(arm))))
                    if (GUILayout.Button("连接模拟接收器")) Connect();
                using (new EditorGUI.DisabledScope(client == null))
                    if (GUILayout.Button("断开")) Disconnect();
            }
            EditorGUILayout.LabelField("传输状态", status);
            EditorGUILayout.Space();
            EditorGUILayout.LabelField("按住滑块拖动，松手保持");
            Rect slider = EditorGUILayout.GetControlRect();
            bool clicked = Event.current.type == EventType.MouseDown && Event.current.button == 0
                && slider.Contains(Event.current.mousePosition);
            bool released = Event.current.rawType == EventType.MouseUp;
            bool ready = client != null && client.IsOpen && !holdPending && status == "已连接";
            if (clicked && ready) dragging = true;
            using (new EditorGUI.DisabledScope(!ready))
                requestedDeg = GUI.HorizontalSlider(slider, requestedDeg, -B1DryRunClient.LimitDeg, B1DryRunClient.LimitDeg);
            if (released) EndDrag();
            float angle = DisplayedAngle;
            EditorGUILayout.LabelField(scenePose != null ? "场景关节 1 相对角" : "预览关节相对角", angle.ToString("F3") + "°");
            EditorGUILayout.LabelField("当前命令", dragging ? angle.ToString("F3") + "°（相对零位）" : "保持");
            Rect drawing = GUILayoutUtility.GetRect(80, 64, GUILayout.ExpandWidth(true));
            Handles.BeginGUI();
            Handles.color = new Color(0.12f, 0.55f, 0.72f);
            Vector2 origin = new Vector2(drawing.x + drawing.width * 0.28f, drawing.center.y);
            float rad = angle * Mathf.Deg2Rad;
            Vector2 tip = origin + new Vector2(Mathf.Cos(rad), -Mathf.Sin(rad)) * (drawing.width * 0.46f);
            Handles.DrawAAPolyLine(5f, new Vector3(origin.x, origin.y), new Vector3(tip.x, tip.y));
            Handles.EndGUI();
        }

        void Connect()
        {
            if (Application.isPlaying)
            {
                scenePose = new B1VirtualArm(arm);
                requestedDeg = 0;
            }
            client = new B1DryRunClient(scenePose == null ? "manual" : "scene_joint1", LogPath, true);
            status = "连接中";
            pending = client.ConnectAsync();
        }

        void EndDrag()
        {
            if (!dragging) return;
            dragging = false;
            holdPending = true;
            if (scenePose == null || scenePose.IsAvailable) requestedDeg = DisplayedAngle;
        }

        void Tick()
        {
            double now = EditorApplication.timeSinceStartup;
            float dt = (float)Math.Min(0.05, now - lastUpdate);
            lastUpdate = now;
            if (client == null) return;
            if (scenePose != null && (!scenePose.IsAvailable || EditorApplication.isPaused))
            {
                Disconnect();
                status = "场景机械臂暂停或不可用，已断开";
                Repaint();
                return;
            }
            if (pending != null)
            {
                if (!pending.IsCompleted) return;
                try { pending.GetAwaiter().GetResult(); }
                catch (Exception error)
                {
                    Disconnect();
                    status = error.Message;
                    Repaint();
                    return;
                }
                pending = null;
                status = "已连接";
            }
            if (!client.IsOpen) { Disconnect(); Repaint(); return; }
            float angle = DisplayedAngle;
            if (holdPending)
            {
                pending = client.PublishAsync(angle, false);
                holdPending = false;
            }
            else if (dragging)
            {
                angle = Mathf.MoveTowards(angle, requestedDeg, dt); // 1 deg/s in the offline preview
                if (scenePose == null)
                    pivot.transform.localRotation = Quaternion.AngleAxis(angle, Vector3.up);
                else
                {
                    scenePose.SetJointOffsetDeg(0, angle);
                    SceneView.RepaintAll();
                }
                if (now >= nextSend)
                {
                    nextSend = now + 0.05;
                    pending = client.PublishAsync(DisplayedAngle, true);
                }
            }
            Repaint();
        }

        void Disconnect()
        {
            client?.Dispose();
            client = null;
            pending = null;
            dragging = false;
            holdPending = false;
            scenePose?.Dispose();
            scenePose = null;
            status = "未连接";
        }
    }

    public static class B1RosbridgeDryRunCheck
    {
        // Run with -batchmode -executeMethod UnderwaterBaseline.B1RosbridgeDryRunCheck.Run.
        public static void Run()
        {
            EditorSceneManager.OpenScene("Assets/Underwater/Scenes/UnderwaterResearchEditable.unity");
            var arm = B1VirtualArm.DefaultArm();
            using (var pose = new B1VirtualArm(arm))
            {
                Quaternion wrist = arm.Joints[3].localRotation;
                double rightAngle = Math.PI / 2;
                double toRad = Math.PI / 180;
                if (!B1ArmFeedback.TryRead(new[] { -rightAngle, rightAngle, 0, 0 }, out var reference) ||
                    !B1ArmFeedback.TryRead(new[] { -rightAngle - 8 * toRad, rightAngle + 4 * toRad, -7 * toRad, 0 }, out var sample))
                    throw new InvalidOperationException("B1 synthetic feedback could not be parsed.");
                pose.ApplyFeedback(reference, sample);
                if (Mathf.Abs(pose.JointOffsetDeg(0) - 8) > 0.01f ||
                    Mathf.Abs(pose.JointOffsetDeg(1) - 4) > 0.01f ||
                    Mathf.Abs(pose.JointOffsetDeg(2) - 7) > 0.01f ||
                    Quaternion.Angle(wrist, arm.Joints[3].localRotation) > 0.05f)
                    throw new InvalidOperationException("B1 scene joint feedback mapping failed.");
                Debug.Log("B1_FEEDBACK_SCENE_PASS");
                B1DryRunClient.RunChecks(B1RosbridgeDryRunWindow.LogPath, pose.JointOffsetDeg(0), true);
                Debug.Log("B1_LOOPBACK_UNITY_PASS");
            }
        }
    }
}
