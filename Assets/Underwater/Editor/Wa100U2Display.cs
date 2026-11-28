using System;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline
{
    sealed class Wa100U2Display : EditorWindow
    {
        Wa100UdexRealArticulationMapper source;
        Wa100U2Link link;
        int port = Wa100U2Link.DefaultPort;
        bool paused;
        string status = "等待启动";

        [MenuItem("Tools/Underwater/U2 Glove MuJoCo Display")]
        static void Open() => GetWindow<Wa100U2Display>("U2 手套闭环");

        void OnEnable()
        {
            source = FindObjectOfType<Wa100UdexRealArticulationMapper>();
            EditorApplication.update += Tick;
        }

        void OnDisable()
        {
            EditorApplication.update -= Tick;
            Stop();
        }

        void OnGUI()
        {
            if (!Application.isPlaying)
                EditorGUILayout.HelpBox("在 A1b 场景进入 Play，选择使用已有 HandDriver 输入的 WA100。", MessageType.Info);
            using (new EditorGUI.DisabledScope(!Application.isPlaying || link != null))
            {
                source = (Wa100UdexRealArticulationMapper)EditorGUILayout.ObjectField(
                    "场景 WA100", source, typeof(Wa100UdexRealArticulationMapper), true);
                port = EditorGUILayout.IntField("MuJoCo 本机 UDP 端口", port);
                using (new EditorGUI.DisabledScope(!source || port < 1 || port > 65535))
                    if (GUILayout.Button("启用手套闭环"))
                    {
                        try { link = new Wa100U2Link(source, port); paused = false; status = "等待首帧手套数据"; }
                        catch (Exception error) { status = error.Message; }
                    }
            }
            if (link != null)
            {
                paused = EditorGUILayout.Toggle("暂停输入并保持", paused);
                if (link.Current != null)
                {
                    EditorGUILayout.LabelField("输入收到至姿态写入", $"{link.LatencyMs:F1} ms");
                    if (GUILayout.Button("打印 11 轴对照")) Debug.Log(link.Compare().Format());
                }
                if (GUILayout.Button("退出 U2")) Stop();
            }
            EditorGUILayout.LabelField("状态", status);
        }

        void Tick()
        {
            if (link == null) return;
            if (!Application.isPlaying || !link.Available) { Stop(); Repaint(); return; }
            if (EditorApplication.isPaused) return;
            try
            {
                if (link.Tick(!paused)) SceneView.RepaintAll();
                if (link.ServerRestarted) status = "MuJoCo 已重启，显示保持，请重新启用";
                else if (link.Current == null) status = "等待手套和 MuJoCo 数据";
                else if (!link.FeedbackFresh) status = "MuJoCo 无回包，保持姿态";
                else if (link.Current.HoldReason == "collision_guard")
                    status = "接触保护，保持姿态";
                else if (link.Current.HoldReason == "input_timeout") status = "手套无新帧，保持姿态";
                else status = "正在显示 MuJoCo 实际关节位置";
            }
            catch (Exception error) { paused = true; status = error.Message; }
            Repaint();
        }

        void Stop()
        {
            link?.Dispose();
            link = null;
            status = "已退出 U2";
        }
    }
}
