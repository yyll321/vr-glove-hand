using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace UnderwaterBaseline
{
    public sealed class Wa100U1Display : EditorWindow
    {
        const string ScenePath = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
        static string ProjectRoot => Path.GetDirectoryName(Application.dataPath);
        static string MapPath => Path.Combine(ProjectRoot, "Sim", "MuJoCo", "u1_joint_map.json");
        static string Logs => Path.Combine(ProjectRoot, "Logs", "MuJoCo", "U1");

        Wa100UdexRealArticulationMapper source;
        Wa100U1KinematicHand view;
        Wa100U1Receiver receiver;
        Wa100U1Frame current;
        Wa100U1Frame[] replay;
        double replayStart;
        int replayIndex;
        bool replayPaused;
        int port = 15001;
        double lastReceipt;
        string status = "等待启动";

        [MenuItem("Tools/Underwater/U1 WA100 MuJoCo Display")]
        static void Open() => GetWindow<Wa100U1Display>("U1 WA100 显示");

        void OnEnable()
        {
            if (Application.isPlaying) PickDefaultHand();
            EditorApplication.update += Tick;
            EditorApplication.playModeStateChanged += PlayChanged;
        }

        void OnDisable()
        {
            EditorApplication.update -= Tick;
            EditorApplication.playModeStateChanged -= PlayChanged;
            Stop();
        }

        void PlayChanged(PlayModeStateChange change)
        {
            if (change == PlayModeStateChange.EnteredPlayMode) PickDefaultHand();
            if (change == PlayModeStateChange.ExitingPlayMode) Stop();
            Repaint();
        }

        void PickDefaultHand()
        {
            var hand = Selection.activeGameObject;
            source = hand ? hand.GetComponentInParent<Wa100UdexRealArticulationMapper>() : null;
            if (!source) source = FindObjectOfType<Wa100UdexRealArticulationMapper>();
        }

        void OnGUI()
        {
            if (!Application.isPlaying)
                EditorGUILayout.HelpBox("打开 A1b 场景并进入 Play 模式后选择要显示的 WA100。", MessageType.Info);
            using (new EditorGUI.DisabledScope(!Application.isPlaying))
            {
                using (new EditorGUI.DisabledScope(view != null))
                    source = (Wa100UdexRealArticulationMapper)EditorGUILayout.ObjectField(
                        "场景 WA100", source, typeof(Wa100UdexRealArticulationMapper), true);
                using (new EditorGUI.DisabledScope(receiver != null))
                    port = EditorGUILayout.IntField("本机 UDP 端口", port);
                using (new EditorGUILayout.HorizontalScope())
                {
                    using (new EditorGUI.DisabledScope(!source || receiver != null || replay != null || port < 1 || port > 65535))
                        if (GUILayout.Button("开始接收")) StartReceiving();
                    using (new EditorGUI.DisabledScope(view == null))
                        if (GUILayout.Button("停止显示")) Stop();
                }
                using (new EditorGUILayout.HorizontalScope())
                {
                    using (new EditorGUI.DisabledScope(!source || receiver != null || replay != null))
                        if (GUILayout.Button("加载 full 自检")) ShowFull();
                    using (new EditorGUI.DisabledScope(view == null || current == null))
                        if (GUILayout.Button("打印当前 11 轴")) SaveCurrent("unity_live_report.json");
                }
                using (new EditorGUI.DisabledScope(!source || receiver != null))
                    if (GUILayout.Button("加载手套离线回放（frames.jsonl）")) LoadReplay();
                if (replay != null)
                {
                    if (GUILayout.Button(replayPaused ? "继续回放" : "暂停回放"))
                    {
                        if (replayIndex == replay.Length - 1) Seek(0);
                        replayPaused = !replayPaused;
                        replayStart = EditorApplication.timeSinceStartup - replayIndex * .02;
                    }
                    int position = EditorGUILayout.IntSlider("回放帧", replayIndex, 0, replay.Length - 1);
                    if (position != replayIndex)
                    {
                        replayPaused = true;
                        Seek(position);
                    }
                }
            }
            EditorGUILayout.LabelField("状态", status);
            if (current != null)
                EditorGUILayout.LabelField("MuJoCo 时钟", $"{current.SimTimeSeconds:F3} s，步 {current.Step}");
            if (receiver != null && receiver.Rejected > 0)
                EditorGUILayout.LabelField("丢弃的数据包", receiver.Rejected.ToString());
        }

        void PrepareDisplay()
        {
            if (view == null) view = new Wa100U1KinematicHand(source, Wa100U1JointMap.Load(MapPath));
        }

        void StartReceiving()
        {
            try
            {
                receiver = new Wa100U1Receiver(port);
                PrepareDisplay();
                status = "等待 MuJoCo 数据";
            }
            catch (Exception error) { Stop(); status = error.Message; }
        }

        static Wa100U1Frame FullFrame()
        {
            string path = Path.Combine(Logs, "full_frame.json");
            if (!File.Exists(path)) throw new FileNotFoundException("请先运行 u1_stream.py --verify，生成 MuJoCo full 关键帧。", path);
            var frame = Wa100U1Frame.Decode(File.ReadAllBytes(path));
            if (frame.Pose != "full" || frame.Step != 0) throw new InvalidDataException("Expected the MuJoCo full keyframe at step 0.");
            return frame;
        }

        void ShowFull()
        {
            try
            {
                var frame = FullFrame();
                PrepareDisplay();
                view.Apply(frame);
                current = frame;
                SaveCurrent("unity_full_single.json");
                status = "显示 MuJoCo full 关键帧";
                SceneView.RepaintAll();
            }
            catch (Exception error) { Stop(); status = error.Message; }
        }

        void SaveCurrent(string filename)
        {
            var comparison = view.Compare(current);
            Debug.Log(comparison.Format());
            Directory.CreateDirectory(Logs);
            File.WriteAllText(Path.Combine(Logs, filename), JsonUtility.ToJson(comparison, true) + "\n");
        }

        void LoadReplay()
        {
            string path = EditorUtility.OpenFilePanel("WA100 离线回放", Path.GetDirectoryName(Logs), "jsonl");
            if (string.IsNullOrEmpty(path)) return;
            try
            {
                if (new FileInfo(path).Length > 32 * 1024 * 1024)
                    throw new InvalidDataException("请选择单次回放文件（不超过 32 MB）。");
                var frames = File.ReadLines(path).Select((line, i) =>
                {
                    var frame = Wa100U1Frame.Decode(System.Text.Encoding.UTF8.GetBytes(line));
                    if (frame.Run != 1 || frame.Step != (i + 1L) * 20)
                        throw new InvalidDataException($"第 {i + 1} 帧的时钟不连续。");
                    return frame;
                }).ToArray();
                if (frames.Length == 0) throw new InvalidDataException("回放文件为空。");
                PrepareDisplay();
                replay = frames;
                replayPaused = false;
                Seek(0);
            }
            catch (Exception error) { Stop(); status = error.Message; }
        }

        void Seek(int index)
        {
            replayIndex = index;
            current = replay[index];
            view.Apply(current);
            replayStart = EditorApplication.timeSinceStartup - index * .02;
            status = "离线回放 MuJoCo 实际关节角";
            SceneView.RepaintAll();
        }

        void Tick()
        {
            if (view != null && (!Application.isPlaying || !view.Available)) { Stop(); Repaint(); return; }
            if (replay != null)
            {
                if (replayPaused || EditorApplication.isPaused)
                {
                    replayStart = EditorApplication.timeSinceStartup - replayIndex * .02;
                    return;
                }
                int index = Math.Min(replay.Length - 1, (int)((EditorApplication.timeSinceStartup - replayStart) * 50));
                if (index > replayIndex)
                {
                    double start = replayStart;
                    Seek(index);
                    replayStart = start;
                    Repaint();
                }
                if (replayIndex == replay.Length - 1) replayPaused = true;
                return;
            }
            if (receiver == null || EditorApplication.isPaused) return;
            try
            {
                double now = EditorApplication.timeSinceStartup;
                if (receiver.Poll())
                {
                    current = receiver.Latest;
                    view.Apply(current);
                    lastReceipt = now;
                    status = "接收 MuJoCo 实际关节位置";
                    SceneView.RepaintAll();
                }
                else if (receiver.Latest != null && now - lastReceipt > 0.5)
                {
                    status = "等待新数据，保持上一姿态";
                }
                Repaint();
            }
            catch (Exception error) { Stop(); status = error.Message; Repaint(); }
        }

        void Stop()
        {
            replay = null;
            receiver?.Dispose();
            receiver = null;
            view?.Dispose();
            view = null;
            current = null;
            status = "已停止显示";
        }

        [Serializable]
        sealed class FullReport
        {
            public string source = "unity_scene_transform", status;
            public Wa100U1KinematicHand.Comparison[] hands;
        }

        // Run in a separate editor with -batchmode -executeMethod UnderwaterBaseline.Wa100U1Display.VerifyFull.
        public static void VerifyFull()
        {
            var frame = FullFrame();
            var mapping = Wa100U1JointMap.Load(MapPath);
            EditorSceneManager.OpenScene(ScenePath, OpenSceneMode.Single);
            var sources = FindObjectsOfType<Wa100UdexRealArticulationMapper>(true);
            var report = new FullReport { hands = new Wa100U1KinematicHand.Comparison[sources.Length] };
            for (int i = 0; i < sources.Length; i++)
            {
                using var hand = new Wa100U1KinematicHand(sources[i], mapping);
                hand.Apply(frame);
                report.hands[i] = hand.Compare(frame);
                Debug.Log(report.hands[i].Format());
            }
            report.status = sources.Length == 2 && report.hands.All(hand => hand.status == "pass") ? "pass" : "fail";
            File.WriteAllText(Path.Combine(Logs, "unity_full_report.json"), JsonUtility.ToJson(report, true) + "\n");
            if (report.status != "pass") throw new InvalidOperationException("U1 full verification failed.");
            Debug.Log("U1_UNITY_FULL_PASS");
        }
    }
}
