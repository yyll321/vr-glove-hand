using System;
using System.IO;
using System.Threading.Tasks;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline
{
    public sealed class B1RosbridgeDryRunWindow : EditorWindow
    {
        GameObject pivot;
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

        [MenuItem("Tools/Underwater/B1 Single Joint Dry Run")]
        public static void Open() => GetWindow<B1RosbridgeDryRunWindow>("B1 本机联调");

        void OnEnable()
        {
            pivot = new GameObject("B1 offline preview joint") { hideFlags = HideFlags.HideAndDontSave };
            lastUpdate = EditorApplication.timeSinceStartup;
            EditorApplication.update += Tick;
        }

        void OnDisable()
        {
            EditorApplication.update -= Tick;
            Disconnect();
            if (pivot) DestroyImmediate(pivot);
        }

        void OnLostFocus() => EndDrag();

        void OnGUI()
        {
            EditorGUILayout.LabelField("单关节 rosbridge 本机联调", EditorStyles.boldLabel);
            EditorGUILayout.HelpBox("只连接本机模拟接收器。", MessageType.Info);
            EditorGUILayout.SelectableLabel(B1DryRunClient.Endpoint, EditorStyles.textField,
                                            GUILayout.Height(EditorGUIUtility.singleLineHeight));
            using (new EditorGUILayout.HorizontalScope())
            {
                using (new EditorGUI.DisabledScope(client != null))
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
            float angle = PreviewAngle(pivot.transform);
            EditorGUILayout.LabelField("Unity 虚拟关节", angle.ToString("F3") + "°");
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
            client = new B1DryRunClient("manual", LogPath, true);
            status = "连接中";
            pending = client.ConnectAsync();
        }

        void EndDrag()
        {
            if (!dragging) return;
            dragging = false;
            holdPending = true;
            requestedDeg = PreviewAngle(pivot.transform);
        }

        void Tick()
        {
            double now = EditorApplication.timeSinceStartup;
            float dt = (float)Math.Min(0.05, now - lastUpdate);
            lastUpdate = now;
            if (client == null) return;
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
            float angle = PreviewAngle(pivot.transform);
            if (holdPending)
            {
                pending = client.PublishAsync(angle, false);
                holdPending = false;
            }
            else if (dragging)
            {
                angle = Mathf.MoveTowards(angle, requestedDeg, dt); // 1 deg/s in the offline preview
                pivot.transform.localRotation = Quaternion.AngleAxis(angle, Vector3.up);
                if (now >= nextSend)
                {
                    nextSend = now + 0.05;
                    pending = client.PublishAsync(angle, true);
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
            status = "未连接";
        }
    }

    public static class B1RosbridgeDryRunCheck
    {
        // Run with -batchmode -executeMethod UnderwaterBaseline.B1RosbridgeDryRunCheck.Run.
        public static void Run()
        {
            var preview = new GameObject("B1 dry-run joint") { hideFlags = HideFlags.HideAndDontSave };
            try
            {
                preview.transform.localRotation = Quaternion.AngleAxis(8f, Vector3.up);
                B1DryRunClient.RunChecks(B1RosbridgeDryRunWindow.LogPath,
                                         B1RosbridgeDryRunWindow.PreviewAngle(preview.transform), true);
                Debug.Log("B1_LOOPBACK_UNITY_PASS");
            }
            finally { UnityEngine.Object.DestroyImmediate(preview); }
        }
    }
}
