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
        const string ContinuousKey = "Underwater.WA100.ContinuousRetarget";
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
        HandDriver previewHand;
        Vector2 scroll;
        static readonly string[] GuideModes = { "自动辅助", "自由控制", "个人标定", "实戴辅助", "本次三步" };
        string status;
        MessageType severity;

        [MenuItem("Tools/Underwater/WA100/Glove Anchor Mapping")]
        static void Open()
        {
            GetWindow<Wa100GloveAnchorWindow>("WA100 手套锚点").Show();
        }

        void OnGUI()
        {
            using (var view = new EditorGUILayout.ScrollViewScope(scroll))
            {
                scroll = view.scrollPosition;
                DrawContents();
            }
        }

        void DrawContents()
        {
            if (!EditorApplication.isPlaying)
            {
                EditorGUILayout.HelpBox("在 UnderwaterRadarSurveyEditable 进入 Play 后选择 WA100。也可在 HandDriver/Scenes/Sample 进入 Play，校正右手预览。", MessageType.Info);
                return;
            }

            var bridge = FindObjectOfType<Wa100MuJoCoObjectBridge>();
            var activeTask = bridge ? bridge.CurrentTask : null;
            var tasks = FindObjectsOfType<UnderwaterGraspTask>()
                .Where(task => task.isActiveAndEnabled && task.glove &&
                    (task.glove.isActiveAndEnabled || task == activeTask && bridge.SharedHandRequested))
                .OrderBy(task => task.name).ToArray();
            if (tasks.Length == 0)
            {
                DrawHumanPreview();
                return;
            }

            int previous = Array.FindIndex(tasks, task => task.glove == selected);
            int choice = EditorGUILayout.Popup("WA100", previous >= 0 ? previous : Mathf.Max(0, Array.IndexOf(tasks, activeTask)),
                tasks.Select(task => task == activeTask ? task.name + "（当前操作区）" : task.name).ToArray());
            selected = tasks[choice].glove;
            bool continuous = SessionState.GetBool(ContinuousKey, false);
            using (new EditorGUI.DisabledScope(bridge && bridge.SharedHandRequested))
                continuous = EditorGUILayout.ToggleLeft("试用连续指垫映射（MuJoCo）", continuous);
            SessionState.SetBool(ContinuousKey, continuous);
            if (continuous)
            {
                EditorGUILayout.HelpBox("先完全放松张开手，同步后约 3 秒自动校零。沿用现有的手套标定数据。", MessageType.Info);
                if (bridge && tasks[choice] == activeTask)
                {
                    if (bridge.SharedHandRequested && bridge.ContinuousRetargetRequested)
                        DrawRetargetStatus(bridge);
                    else
                        EditorGUILayout.HelpBox("可以先标定，收到右手 UDP 即可记录。同步后才会驱动 WA100。", MessageType.Info);
                    bridge.GuideMode = (Wa100MuJoCoObjectBridge.PinchMode)GUILayout.Toolbar((int)bridge.GuideMode, GuideModes);
                    if (bridge.GuideMode == Wa100MuJoCoObjectBridge.PinchMode.Personal)
                    {
                        DrawGuide(bridge.Guide, bridge.ResetGuide, true);
                    }
                    else if (bridge.GuideMode == Wa100MuJoCoObjectBridge.PinchMode.Session)
                        DrawGuide(bridge.SessionGuide, bridge.ResetSessionGuide);
                    else if (bridge.GuideMode == Wa100MuJoCoObjectBridge.PinchMode.Wearing)
                        EditorGUILayout.HelpBox(bridge.SharedHandFeedbackFresh && bridge.WearingReady
                            ? $"实戴样本权重 {bridge.WearingWeight:P0}，其余由自动辅助估计。仅用于空手捏合。"
                            : "等待同步或缺少同角色实戴样本。请重启连续映射服务。样本不可用时回退到自动辅助。", MessageType.Info);
                    else if (bridge.GuideMode == Wa100MuJoCoObjectBridge.PinchMode.Free)
                        EditorGUILayout.HelpBox("关闭捏合引导。先充分对掌再弯拇指，保持拇指根位置。收回拇指根即可退出对掌。", MessageType.Info);
                    else
                        EditorGUILayout.HelpBox("捏合进度由手套角度推算。近距离悬停也可能合拢，建议做个人标定。", MessageType.Info);
                }
            }
            else
                DrawLegacyCalibration();
            if (!string.IsNullOrEmpty(status)) EditorGUILayout.HelpBox(status, severity);

            bool shared = bridge && tasks[choice] == activeTask && bridge.SharedHandVisible;
            DrawAngles(bridge, shared);
            if (!bridge) return;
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
                StartPreview(bridge, activeTask, continuous);
        }

        void DrawHumanPreview()
        {
            var hand = FindObjectsOfType<HandDriver>().FirstOrDefault(h => h.isActiveAndEnabled &&
                h.UsingNetwork && h.NeedRealTransfrom && h.Hand == HandDriver.HandType.Right);
            if (!hand)
            {
                EditorGUILayout.HelpBox("当前区域没有可用的 WA100 或 HandDriver 右手。", MessageType.Warning);
                return;
            }
            EditorGUILayout.LabelField("HandDriver 右手预览", hand.name);
            EditorGUILayout.HelpBox("校正只影响本场景右手骨骼。启用后锁定收到的第一个完整右手角色。", MessageType.Info);
            if (hand.PreviewGuide == null)
            {
                if (GUILayout.Button("本次三步校正"))
                {
                    previewHand = hand;
                    hand.PreviewGuide = new GlovePinchGuide(sessionOnly: true);
                }
                if (GUILayout.Button("启用右手校正（八步）"))
                {
                    previewHand = hand;
                    hand.PreviewGuide = Wa100MuJoCoObjectBridge.NewGuide();
                }
                return;
            }
            DrawGuide(hand.PreviewGuide, () => hand.PreviewGuide = hand.PreviewGuide.SessionOnly
                ? new GlovePinchGuide(sessionOnly: true) : Wa100MuJoCoObjectBridge.NewGuide(false));
            EditorGUILayout.LabelField("校正前骨骼间距", $"{1000f * hand.PreviewRawTipGap:F1} mm");
            EditorGUILayout.LabelField("指尖骨骼间距", hand.PreviewTipGap < 0 ? "缺少指尖节点" :
                $"{1000f * hand.PreviewTipGap:F1} mm");
            if (GUILayout.Button("恢复原预览")) hand.PreviewGuide = null;
        }

        static void DrawGuide(GlovePinchGuide guide, Action reset, bool robot = false)
        {
            long now = (DateTime.UtcNow.Ticks - DateTime.UnixEpoch.Ticks) / 10;
            EditorGUILayout.LabelField("本机右手标定", guide.Fresh(now) ? $"角色 {guide.Role} · {guide.RecentCount} 帧" : "等待 UDP 5555 完整右手帧");
            if (guide.StorageStatus != null) EditorGUILayout.HelpBox(guide.StorageStatus, MessageType.Info);
            if (!guide.Ready)
            {
                EditorGUILayout.HelpBox(guide.SessionOnly ? "单次佩戴。每步稳住 1 秒，完成后独立测试。退出 Play 清除。"
                    : "手腕保持同一角度，每步稳住约 1 秒再点记录。完成 8 步才会覆盖同角色旧标定。", MessageType.Info);
                string step = $"{guide.Count + 1}/{guide.Steps.Length}  {guide.Steps[guide.Count]}";
                if (GUILayout.Button("记录  " + step)) guide.Record(now);
                if (guide.Error != null) EditorGUILayout.HelpBox(guide.Error, MessageType.Warning);
            }
            else
            {
                EditorGUILayout.LabelField("个人捏合引导", guide.Fresh(now) ? $"{guide.Weight:P0}" : "已暂停");
                if (guide.SessionWarning != null) EditorGUILayout.HelpBox(guide.SessionWarning, MessageType.Warning);
            }
            if (robot && guide.Count >= 4)
            {
                if (guide.ThumbReady)
                    EditorGUILayout.LabelField("对掌 / 屈伸 / 个人校正权重",
                        $"{guide.Opposition:P0} / {guide.Flexion:P0} / {guide.ThumbConfidence:P0}");
                else EditorGUILayout.HelpBox("拇指两轴读数难以分开，沿用原对掌和屈伸标定。仍可继续标定捏合。", MessageType.Warning);
            }
            if (!guide.Ready && guide.Count > 0 && GUILayout.Button("退回上一步重录")) guide.UndoHold();
            if (GUILayout.Button("重新标定")) reset();
        }

        void DrawLegacyCalibration()
        {
            EditorGUILayout.LabelField("连续角度", selected.UsesCalibratedGloveAngles ? "本次标定" : "原手套映射");
            EditorGUILayout.LabelField("拇食锚点", selected.CalibratedIndexPinchActive ? "已识别"
                : selected.UsesCalibratedIndexPinch ? "等待动作" : "自动触发未启用");
            EditorGUILayout.LabelField("手套数据", selected.HasFreshFrame ? selected.ResolvedCharacterName : "等待完整数据");
            EditorGUILayout.LabelField("启用后保持五指自然张开，等校零提示消失。");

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
            if (selected.SamplingCalibratedGloveNeutral)
                EditorGUILayout.HelpBox("请保持五指自然张开，正在采集零位。", MessageType.Info);
            else if (selected.UsesCalibratedGloveAngles && !selected.UsesCalibratedIndexPinch)
                EditorGUILayout.HelpBox("连续映射已选。试做只对掌、只弯拇指，观察下面两行。拇食轻触的自动锚点还在试采。", MessageType.Info);

        }

        static void DrawRetargetStatus(Wa100MuJoCoObjectBridge bridge)
        {
            string label;
            switch (bridge.RetargetStatus)
            {
                case "tracking": label = "连续映射正在跟随手套"; break;
                case "calibrating_open": label = "张开手并保持，正在校零"; break;
                case "wrong_role": label = "手套角色与后端加载的标定不同"; break;
                case "profile_missing": label = "请以 -ContinuousRetarget 启动 MuJoCo 服务"; break;
                case "stale_glove": label = "手套数据超时，保持最后姿态"; break;
                case "waiting_glove": label = "等待完整的右手套角度帧"; break;
                default: label = "等待 MuJoCo 确认连续映射"; break;
            }
            EditorGUILayout.LabelField("驱动来源", label);
            if (bridge.RetargetStatus == "tracking" && bridge.SharedHandFeedbackFresh && bridge.TrackingGlove)
            {
                EditorGUILayout.LabelField("捏合进度 / 指垫与网格间隙",
                    $"{bridge.PinchProgress:P0} / {bridge.PadGapMetres * 1000f:F1} mm / {bridge.DistalGapMetres * 1000f:F1} mm");
                if (!bridge.HasPinchTrial)
                    EditorGUILayout.LabelField("虚拟拇食末节", bridge.TipContact ? "已进入模拟接触范围" : "分开");
            }
            if (bridge.HasPinchTrial && bridge.SharedHandFeedbackFresh)
                EditorGUILayout.LabelField("试件拇指 / 食指 / 抬升",
                    $"{bridge.TrialThumbNewtons:F2} N / {bridge.TrialIndexNewtons:F2} N / {bridge.TrialLiftMetres * 1000f:F0} mm");
        }

        void StartPreview(Wa100MuJoCoObjectBridge bridge, UnderwaterGraspTask activeTask, bool continuous)
        {
            if (!continuous &&
                (!selected.UsesCalibratedGloveAngles || !selected.HasFreshFrame || selected.SamplingCalibratedGloveNeutral))
            {
                status = "先启用已选标定，保持自然张开，等校零完成和角色号出现。";
                severity = MessageType.Warning;
                return;
            }
            previewBridge = bridge;
            previewTask = activeTask;
            foreach (var target in activeTask.targets ?? Array.Empty<UnderwaterGraspTarget>())
                if (target && target.isActiveAndEnabled && !previousModes.ContainsKey(target))
                {
                    previousModes.Add(target, target.Mode);
                    target.Mode = UnderwaterGraspTarget.DriveMode.MuJoCo;
                }
            bridge.ContinuousRetargetRequested = continuous && previousModes.Count > 0;
            bridge.SharedHandRequested = previousModes.Count > 0;
            status = previousModes.Count > 0 ? "正在等待本机 5560 的 MuJoCo 服务。" : "当前区没有可同步的物体。";
            severity = previousModes.Count > 0 ? MessageType.Info : MessageType.Warning;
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
            if (previewBridge)
            {
                previewBridge.SharedHandRequested = false;
                previewBridge.ContinuousRetargetRequested = false;
            }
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

        void OnDisable()
        {
            if (previewHand) previewHand.PreviewGuide = null;
            StopPreview();
        }

        void OnInspectorUpdate()
        {
            if (previewBridge && previewBridge.CurrentTask != previewTask) StopPreview();
            Repaint();
        }
    }
}
