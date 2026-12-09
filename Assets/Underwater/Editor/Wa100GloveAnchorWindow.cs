using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline.Editor
{
    public sealed class Wa100GloveAnchorWindow : EditorWindow
    {
        const string ProfileKey = "Underwater.WA100.GloveAnchorProfile";
        static readonly string[] ActiveNames =
        {
            "Thumb_J1_Yaw", "Thumb_J2", "Index_Finger_J1",
            "Middle_Finger_J1", "Ring_Finger_J1", "Little_Finger_J1"
        };
        static readonly int[] ActiveStateIndices = { 0, 1, 3, 5, 7, 9 };
        static readonly string[] Labels = { "拇指对掌", "拇指屈伸", "食指", "中指", "无名指", "小指" };
        readonly Dictionary<UnderwaterGraspTarget, UnderwaterGraspTarget.DriveMode> previousModes =
            new Dictionary<UnderwaterGraspTarget, UnderwaterGraspTarget.DriveMode>();
        Wa100UdexRealArticulationMapper selected;
        Wa100MuJoCoObjectBridge previewBridge;
        UnderwaterGraspTask previewTask;
        string status;
        MessageType severity;

        [MenuItem("Tools/Underwater/WA100/Glove Anchor Mapping")]
        static void Open()
        {
            GetWindow<Wa100GloveAnchorWindow>("WA100 手套锚点").Show();
        }

        void OnGUI()
        {
            if (!EditorApplication.isPlaying)
            {
                EditorGUILayout.HelpBox("在 UnderwaterRadarSurveyEditable 进入 Play 后选择 WA100。已导入的文件会保留到本次 Unity 编辑器会话结束。", MessageType.Info);
                return;
            }

            var bridge = FindObjectOfType<Wa100MuJoCoObjectBridge>();
            var activeTask = bridge ? bridge.CurrentTask : null;
            var tasks = FindObjectsOfType<UnderwaterGraspTask>()
                .Where(task => task.isActiveAndEnabled && task.glove &&
                    (task.glove.isActiveAndEnabled || task == activeTask && bridge.SharedHandVisible))
                .OrderBy(task => task.name).ToArray();
            if (tasks.Length == 0)
            {
                EditorGUILayout.HelpBox("当前区域没有可用的 WA100 手套映射。", MessageType.Warning);
                return;
            }

            int previous = Array.FindIndex(tasks, task => task.glove == selected);
            int choice = EditorGUILayout.Popup("WA100", previous >= 0 ? previous : Mathf.Max(0, Array.IndexOf(tasks, activeTask)),
                tasks.Select(task => task == activeTask ? task.name + "（当前操作区）" : task.name).ToArray());
            selected = tasks[choice].glove;
            EditorGUILayout.LabelField("连续角度", selected.UsesCalibratedGloveAngles ? "本次标定" : "原手套映射");
            EditorGUILayout.LabelField("拇食锚点", selected.CalibratedIndexPinchActive ? "已识别"
                : selected.UsesCalibratedIndexPinch ? "等待动作" : "自动触发未启用");
            EditorGUILayout.LabelField("手套数据", selected.HasFreshFrame ? selected.ResolvedCharacterName : "等待完整数据");
            EditorGUILayout.LabelField("保持五指张开，启用后约 1 秒完成零位标定。");

            string remembered = SessionState.GetString(ProfileKey, "");
            if (!string.IsNullOrEmpty(remembered))
            {
                EditorGUILayout.LabelField(new GUIContent("已记住的标定"),
                    new GUIContent(Path.GetFileName(remembered), remembered));
                using (new EditorGUI.DisabledScope(!File.Exists(remembered)))
                    if (GUILayout.Button("启用已选标定并校零")) LoadProfile(remembered);
            }

            if (GUILayout.Button("导入手套标定"))
            {
                string root = Path.GetFullPath("Logs/MuJoCo/ObjectBridge/GloveAnchorsLive");
                string path = EditorUtility.OpenFilePanel("选择采集会话中的 profile.json",
                    Directory.Exists(root) ? root : Application.dataPath, "json");
                if (!string.IsNullOrEmpty(path)) LoadProfile(path);
            }
            if (GUILayout.Button("恢复场景映射"))
            {
                selected.ClearGloveAnchorProfile();
                status = "已恢复场景中的手套映射。";
                severity = MessageType.Info;
            }
            if (!string.IsNullOrEmpty(status)) EditorGUILayout.HelpBox(status, severity);
            if (selected.SamplingCalibratedGloveNeutral)
                EditorGUILayout.HelpBox("请保持五指自然张开，正在采集零位。", MessageType.Info);
            else if (selected.UsesCalibratedGloveAngles && !selected.UsesCalibratedIndexPinch)
                EditorGUILayout.HelpBox("连续映射已选。试做只对掌、只弯拇指，观察下面两行。拇食轻触的自动锚点还在试采。", MessageType.Info);

            bool shared = bridge && tasks[choice] == activeTask && bridge.SharedHandVisible;
            DrawAngles(bridge, shared);
            if (bridge)
            {
                EditorGUILayout.Space();
                if (bridge.SharedHandRequested)
                {
                    string link = "等待 5560 的 MuJoCo 手与物体回包";
                    if (bridge.SharedHandVisible)
                        link = bridge.SharedHandFeedbackFresh
                            ? $"MuJoCo 步 {bridge.SimStep}  ·  {(bridge.TrackingGlove ? "手套在线" : "保持手指姿态")}"
                            : "MuJoCo 回传超时，保持最后一帧";
                    EditorGUILayout.LabelField(link);
                    if (shared)
                        EditorGUILayout.LabelField("同帧角度差 / 手套收到至应用",
                            $"{bridge.MaxDisplayErrorDegrees:F6}° / {bridge.GloveToDisplayMs:F1} ms");
                    if (previewBridge && GUILayout.Button("结束 MuJoCo 同步")) StopPreview();
                }
                else if (tasks[choice] == activeTask && GUILayout.Button("同步当前区的 WA100 与物体"))
                {
                    if (!selected.UsesCalibratedGloveAngles || !selected.HasFreshFrame || selected.SamplingCalibratedGloveNeutral)
                    {
                        status = "先启用已选标定，保持自然张开，等校零完成和角色号出现。";
                        severity = MessageType.Warning;
                    }
                    else
                    {
                        previewBridge = bridge;
                        previewTask = activeTask;
                        foreach (var target in activeTask.targets ?? Array.Empty<UnderwaterGraspTarget>())
                            if (target && target.isActiveAndEnabled && !previousModes.ContainsKey(target))
                            {
                                previousModes.Add(target, target.Mode);
                                target.Mode = UnderwaterGraspTarget.DriveMode.MuJoCo;
                            }
                        previewBridge.SharedHandRequested = previousModes.Count > 0;
                        status = previousModes.Count > 0 ? "正在等待本机 5560 的 MuJoCo 服务。" : "当前区没有可同步的物体。";
                        severity = previousModes.Count > 0 ? MessageType.Info : MessageType.Warning;
                    }
                }
            }
        }

        void DrawAngles(Wa100MuJoCoObjectBridge bridge, bool shared)
        {
            EditorGUILayout.Space();
            EditorGUILayout.LabelField("关节", "目标角 / 显示角", EditorStyles.boldLabel);
            for (int i = 0; i < ActiveNames.Length; i++)
            {
                var axis = Array.Find(selected.JointMappings, value => value != null && value.JointName == ActiveNames[i]);
                if (axis == null || !axis.Joint) continue;
                float goal = shared ? bridge.RequestedUnityDegrees[i] : axis.RequestedTarget;
                float actual = shared ? bridge.DisplayedUnityDegrees[ActiveStateIndices[i]] :
                    axis.Joint.dofCount == 1 ? axis.Joint.jointPosition[0] * Mathf.Rad2Deg : float.NaN;
                EditorGUILayout.LabelField(Labels[i], $"{goal:F1}° / {actual:F1}°");
            }
        }

        void StopPreview()
        {
            if (previewBridge) previewBridge.SharedHandRequested = false;
            foreach (var state in previousModes)
                if (state.Key) state.Key.Mode = state.Value;
            previousModes.Clear();
            previewBridge = null;
            previewTask = null;
            status = "本次同步已结束。";
            severity = MessageType.Info;
        }

        void LoadProfile(string path)
        {
            try
            {
                if (selected.TrySetGloveAnchorProfile(File.ReadAllText(path), out var error))
                {
                    SessionState.SetString(ProfileKey, path);
                    status = "标定已加载。等校零完成，再对照关节目标与显示角。";
                    severity = MessageType.Info;
                }
                else
                {
                    status = error;
                    severity = MessageType.Warning;
                }
            }
            catch (IOException e)
            {
                status = e.Message;
                severity = MessageType.Error;
            }
        }

        void OnDisable() => StopPreview();

        void OnInspectorUpdate()
        {
            if (previewBridge && previewBridge.CurrentTask != previewTask) StopPreview();
            Repaint();
        }
    }
}
