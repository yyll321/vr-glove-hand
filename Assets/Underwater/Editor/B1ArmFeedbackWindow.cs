using System;
using System.Globalization;
using System.IO;
using RosMessageTypes.Std;
using Unity.Robotics.ROSTCPConnector;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline
{
    sealed class B1ArmFeedbackWindow : EditorWindow
    {
        const double StaleSeconds = 0.5;
        static ROSConnection ownedConnection;
        PicoArmPoseDriver arm;
        B1VirtualArm pose;
        ROSConnection live;
        string ip = "127.0.0.1";
        int port = 10000;
        string status = "待机", source, logPath;
        StreamWriter trace;
        B1ArmFeedback.Frame[] replay;
        int replayIndex, accepted, rejected;
        double elapsed, lastTick, lastReceive;
        bool hasReference, hasPending;
        B1ArmFeedback reference, pending, displayed;
        DateTime receivedUtc;

        [MenuItem("Tools/Underwater/B1 Arm Feedback")]
        static void Open() => GetWindow<B1ArmFeedbackWindow>("B1 机械臂跟随");

        void OnEnable()
        {
            if (Application.isPlaying) arm = B1VirtualArm.DefaultArm();
            EditorApplication.update += Tick;
            EditorApplication.playModeStateChanged += OnPlayModeChanged;
        }

        void OnDisable()
        {
            EditorApplication.update -= Tick;
            EditorApplication.playModeStateChanged -= OnPlayModeChanged;
            Stop();
        }

        void OnPlayModeChanged(PlayModeStateChange change)
        {
            if (change == PlayModeStateChange.ExitingPlayMode) { Stop(); status = "待机"; }
            if (change == PlayModeStateChange.EnteredPlayMode) arm = B1VirtualArm.DefaultArm();
            Repaint();
        }

        void OnGUI()
        {
            EditorGUILayout.HelpBox("在 Play 模式中查看场景机械臂。可以离线演示、回放旧 CSV，或只读订阅 /JXB_data。首帧与当前场景姿态对齐。", MessageType.Info);
            using (new EditorGUI.DisabledScope(pose != null || !Application.isPlaying))
            {
                arm = (PicoArmPoseDriver)EditorGUILayout.ObjectField("场景机械臂", arm, typeof(PicoArmPoseDriver), true);
                using (new EditorGUI.DisabledScope(!B1VirtualArm.CanBind(arm) || EditorApplication.isPaused))
                {
                    using (new EditorGUILayout.HorizontalScope())
                    {
                        if (GUILayout.Button("演示 4 秒")) StartReplay(B1ArmFeedback.Demo, "synthetic");
                        if (GUILayout.Button("选择历史 CSV"))
                        {
                            string path = EditorUtility.OpenFilePanel("选择旧 Unity ROS_Data CSV", "", "csv");
                            if (path.Length > 0)
                                StartReplay(() => { using (var reader = File.OpenText(path)) return B1ArmFeedback.ReadCsv(reader); }, "historical_csv");
                        }
                    }
                    ip = EditorGUILayout.TextField("ROS-TCP 主机", ip);
                    port = EditorGUILayout.IntField("端口", port);
                    if (GUILayout.Button("连接并只读跟随")) StartLive();
                }
            }
            using (new EditorGUI.DisabledScope(pose == null))
                if (GUILayout.Button("停止跟随")) { Stop(); status = "已停止"; }
            EditorGUILayout.LabelField("状态", status);
            if (source != null) EditorGUILayout.LabelField("数据来源", source);
            if (hasReference)
                EditorGUILayout.LabelField("收到的角度（旧映射）", $"{displayed.Joint1Deg:F3}°, {displayed.Joint2Deg:F3}°, {displayed.Joint3Deg:F3}°");
            if (accepted > 0 || rejected > 0) EditorGUILayout.LabelField("接收计数", $"{accepted} 有效，{rejected} 无效");
            if (logPath != null) EditorGUILayout.SelectableLabel(logPath, GUILayout.Height(EditorGUIUtility.singleLineHeight));
        }

        void Begin(string label)
        {
            pose = new B1VirtualArm(arm);
            source = label;
            accepted = rejected = 0;
            elapsed = 0;
            replayIndex = 0;
            hasReference = hasPending = false;
            displayed = default;
            lastTick = EditorApplication.timeSinceStartup;
            string directory = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "Logs", "B1"));
            Directory.CreateDirectory(directory);
            logPath = Path.Combine(directory, $"feedback_{DateTime.UtcNow:yyyyMMdd_HHmmssfff}_{label}.csv");
            trace = new StreamWriter(logPath) { AutoFlush = true };
            trace.WriteLine("source,csv_elapsed_s,received_utc,applied_utc,arm1_rad,arm2_rad,arm3_rad,flag1,unity_joint1_offset_deg,unity_joint2_offset_deg,unity_joint3_offset_deg");
        }

        void StartReplay(Func<B1ArmFeedback.Frame[]> load, string label)
        {
            try
            {
                B1ArmFeedback.Frame[] frames = load();
                Begin(label);
                replay = frames;
                reference = frames[0].Feedback;
                hasReference = true;
                status = "正在回放";
            }
            catch (Exception error) { Stop(); status = error.Message; }
        }

        void StartLive()
        {
            string host = ip.Trim();
            if (!ROSConnection.IPFormatIsCorrect(host) || port < 1 || port > 65535)
            {
                status = "请输入有效的 ROS-TCP 主机与端口。";
                return;
            }
            try
            {
                ROSConnection existing = FindObjectOfType<ROSConnection>();
                if (existing && existing != ownedConnection)
                    throw new InvalidOperationException("场景已有 ROSConnection，请在没有其他连接的场景副本中联调。");
                Begin("ros_tcp");
                if (!ownedConnection)
                {
                    var receiver = new GameObject("B1 ROS-TCP 只读接收") { hideFlags = HideFlags.DontSave };
                    ownedConnection = receiver.AddComponent<ROSConnection>();
                    ownedConnection.ConnectOnStart = false;
                    ownedConnection.ShowHud = false;
                    ownedConnection.listenForTFMessages = false;
                }
                live = ownedConnection;
                live.Subscribe<Float64MultiArrayMsg>(B1ArmFeedback.Topic, Receive);
                live.Connect(host, port);
                status = "等待第一帧 /JXB_data";
            }
            catch (Exception error) { Stop(); status = error.Message; }
        }

        void Receive(Float64MultiArrayMsg message)
        {
            if (!live) return;
            if (!B1ArmFeedback.TryRead(message?.data, out var feedback)) { rejected++; return; }
            if (!hasReference) { reference = feedback; hasReference = true; }
            pending = feedback;
            hasPending = true;
            receivedUtc = DateTime.UtcNow;
            lastReceive = EditorApplication.timeSinceStartup;
            accepted++;
        }

        void Tick()
        {
            if (pose == null) return;
            if (!Application.isPlaying || !pose.IsAvailable || (replay == null && !live))
            {
                Stop(); status = "场景关节或接收端不可用，已停止"; Repaint(); return;
            }
            double now = EditorApplication.timeSinceStartup;
            if (!EditorApplication.isPaused) elapsed += now - lastTick;
            lastTick = now;
            if (EditorApplication.isPaused) return;
            try
            {
                if (replay != null)
                {
                    int startIndex = replayIndex;
                    while (replayIndex < replay.Length && replay[replayIndex].Seconds <= elapsed) replayIndex++;
                    if (replayIndex > startIndex)
                    {
                        var frame = replay[replayIndex - 1];
                        Apply(frame.Feedback, frame.Seconds.ToString("F3", CultureInfo.InvariantCulture), "");
                    }
                    if (replayIndex == replay.Length) { Stop(); status = "回放完成"; }
                }
                else if (live.HasConnectionError || (accepted > 0 && now - lastReceive > StaleSeconds))
                {
                    hasPending = false;
                    status = "信号中断，虚拟关节保持";
                }
                else if (hasPending)
                {
                    Apply(pending, "", receivedUtc.ToString("O", CultureInfo.InvariantCulture));
                    hasPending = false;
                    status = "正在跟随 /JXB_data";
                }
            }
            catch (Exception error) { Stop(); status = error.Message; }
            Repaint();
        }

        void Apply(B1ArmFeedback feedback, string csvSeconds, string rxUtc)
        {
            pose.ApplyFeedback(reference, feedback);
            displayed = feedback;
            trace.WriteLine(FormattableString.Invariant($"{source},{csvSeconds},{rxUtc},{DateTime.UtcNow:O},{feedback.Arm1Rad:R},{feedback.Arm2Rad:R},{feedback.Arm3Rad:R},{feedback.Flag:R},{pose.JointOffsetDeg(0):R},{pose.JointOffsetDeg(1):R},{pose.JointOffsetDeg(2):R}"));
            SceneView.RepaintAll();
        }

        void Stop()
        {
            if (live)
            {
                live.Disconnect();
                live.Unsubscribe(B1ArmFeedback.Topic);
            }
            live = null;
            replay = null;
            pose?.Dispose();
            pose = null;
            trace?.Dispose();
            trace = null;
        }
    }
}
