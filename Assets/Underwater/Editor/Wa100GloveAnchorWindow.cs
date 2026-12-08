using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline.Editor
{
    public sealed class Wa100GloveAnchorWindow : EditorWindow
    {
        Wa100UdexRealArticulationMapper selected;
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
                EditorGUILayout.HelpBox("进入 Play 后选择场景中的 WA100，再导入本次采样的 profile.json。", MessageType.Info);
                return;
            }

            var tasks = FindObjectsOfType<UnderwaterGraspTask>()
                .Where(task => task.isActiveAndEnabled && task.glove && task.glove.isActiveAndEnabled)
                .OrderBy(task => task.name).ToArray();
            if (tasks.Length == 0)
            {
                EditorGUILayout.HelpBox("当前区域没有可用的 WA100 手套映射。", MessageType.Warning);
                return;
            }

            int previous = Array.FindIndex(tasks, task => task.glove == selected);
            int choice = EditorGUILayout.Popup("WA100", Mathf.Max(previous, 0), tasks.Select(task => task.name).ToArray());
            selected = tasks[choice].glove;
            EditorGUILayout.LabelField("连续角度", selected.UsesCalibratedGloveAngles ? "本次标定" : "原手套映射");
            EditorGUILayout.LabelField("拇食锚点", selected.CalibratedIndexPinchActive ? "已识别"
                : selected.UsesCalibratedIndexPinch ? "等待动作" : "手动预览");
            EditorGUILayout.LabelField("手套数据", selected.HasFreshFrame ? selected.ResolvedCharacterName : "等待完整数据");
            EditorGUILayout.LabelField("导入后保持五指张开约 1 秒，采集本次的零位。");

            if (GUILayout.Button("导入手套标定"))
            {
                string root = Path.GetFullPath("Logs/MuJoCo/ObjectBridge/GloveAnchorsLive");
                string path = EditorUtility.OpenFilePanel("选择采集会话中的 profile.json",
                    Directory.Exists(root) ? root : Application.dataPath, "json");
                if (!string.IsNullOrEmpty(path))
                {
                    try
                    {
                        bool loaded = selected.TrySetGloveAnchorProfile(File.ReadAllText(path), out var error);
                        status = loaded ? "本次 Play 已加载标定。" : error;
                        severity = loaded ? MessageType.Info : MessageType.Warning;
                    }
                    catch (IOException e)
                    {
                        status = e.Message;
                        severity = MessageType.Error;
                    }
                }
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
        }

        void OnInspectorUpdate() => Repaint();
    }
}
