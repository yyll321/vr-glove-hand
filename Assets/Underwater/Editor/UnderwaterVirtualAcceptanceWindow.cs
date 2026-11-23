using System;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.XR;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public sealed class UnderwaterVirtualAcceptanceWindow : EditorWindow
    {
        [Serializable] class Assessment
        {
            public string utc, scope = "Wearer-labelled Task 1 engineering acceptance; not a population success-rate estimate.";
            public string area, target, outcome, notes, phase, recordingFolder;
            public int consecutivePasses, samples, staleGloveSamples, lostControllerSamples;
            public bool devicesWorn, mappingCorrect, noUnexpectedMotion, noVisiblePenetration, noObviousJitter, noObviousDrift, resetConfirmed;
            public float maximumSampledTcpError;
        }
        UnderwaterPresenceExperiment recorder;
        UnderwaterGraspTask task;
        UnderwaterGraspTarget previousHeld, movedItem;
        StreamWriter samples;
        bool recording, moved, released;
        bool devicesWorn, mappingCorrect, noUnexpectedMotion, noVisiblePenetration, noObviousJitter, noObviousDrift, resetConfirmed;
        int consecutive, sampleCount, stale, lost;
        float nextSample, maximumError;
        string phase = "未开始", notes = "", message = "", folder = "";
        string originalParticipant, originalTask, originalProfile;
        Vector2 scroll;

        [MenuItem("Tools/Underwater/Task 1/Wearer acceptance - 3 consecutive cycles")]
        public static void Open() { GetWindow<UnderwaterVirtualAcceptanceWindow>("任务一佩戴验收"); }
        void OnEnable() { EditorApplication.update += Observe; EditorApplication.playModeStateChanged += PlayChanged; }
        void OnDisable()
        {
            if (recording) Finish(false, "验收窗口关闭，记录中断");
            EditorApplication.update -= Observe; EditorApplication.playModeStateChanged -= PlayChanged;
        }
        void PlayChanged(PlayModeStateChange state)
        { if (state == PlayModeStateChange.ExitingPlayMode && recording) Finish(false, "退出 Play，记录中断"); }
        void OnGUI()
        {
            scroll = EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.HelpBox("佩戴头显与手套，连续完成抓取—移动—释放—复位。这里记录现场结果；软件回归不会自动填成通过。", MessageType.Info);
            EditorGUILayout.LabelField("连续通过", consecutive + " / 3");
            EditorGUILayout.LabelField("当前阶段", phase);
            using (new EditorGUI.DisabledScope(recording || !Application.isPlaying))
                if (GUILayout.Button("开始本轮（使用当前区域与现有反馈设置）")) Begin();
            devicesWorn = EditorGUILayout.Toggle("本轮实际佩戴头显和手套", devicesWorn);
            mappingCorrect = EditorGUILayout.Toggle("手指与手柄移动映射正确", mappingCorrect);
            noUnexpectedMotion = EditorGUILayout.Toggle("上下及其他移动没有非预期轨迹", noUnexpectedMotion);
            noVisiblePenetration = EditorGUILayout.Toggle("手与目标、硬地面无明显穿透", noVisiblePenetration);
            noObviousJitter = EditorGUILayout.Toggle("没有明显抖动", noObviousJitter);
            noObviousDrift = EditorGUILayout.Toggle("停稳与保持时没有明显漂移", noObviousDrift);
            resetConfirmed = EditorGUILayout.Toggle("物体已落稳，机械臂与手已复位", resetConfirmed);
            EditorGUILayout.LabelField("异常动作、目标物种与观察备注");
            notes = EditorGUILayout.TextArea(notes, GUILayout.MinHeight(60));
            bool ready = recording && moved && released && devicesWorn && mappingCorrect && noUnexpectedMotion &&
                noVisiblePenetration && noObviousJitter && noObviousDrift && resetConfirmed && sampleCount > 0;
            using (new EditorGUI.DisabledScope(!ready))
                if (GUILayout.Button("保存本轮通过")) Finish(true, notes);
            using (new EditorGUI.DisabledScope(!recording))
                if (GUILayout.Button("保存本轮失败（连续计数归零）")) Finish(false, notes);
            EditorGUILayout.HelpBox("自动识别抓住、抬高至少 12 cm 与释放；复位、视觉穿透和手感由佩戴者确认。CSV 以 20 Hz 抽样，不能证明帧间没有瞬时穿透。", MessageType.None);
            if (!string.IsNullOrEmpty(message)) EditorGUILayout.LabelField(message, EditorStyles.wordWrappedLabel);
            if (!string.IsNullOrEmpty(folder)) EditorGUILayout.SelectableLabel(folder, EditorStyles.wordWrappedLabel, GUILayout.Height(48));
            EditorGUILayout.EndScrollView();
        }
        void Begin()
        {
            recorder = Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            task = Object.FindObjectsOfType<UnderwaterGraspTask>().FirstOrDefault(t => t.arm && t.arm.Motor && t.arm.Motor.InSeabed == t.arm.SeabedArea);
            if (!recorder || recorder.Recording || !task || !task.arm.Motor.XrActive || !task.GloveFresh || !task.arm.ControllerTracked || task.Held)
            { message = "需要 Play 中的新鲜 PICO/手套输入、空手状态和空闲记录器。桌面辅助不用于佩戴验收。"; return; }
            originalParticipant = recorder.participantCode; originalTask = recorder.taskCode; originalProfile = recorder.researchProfile;
            recorder.taskCode = "Task1_grasp_move_release_reset"; recorder.researchProfile = "Task1_wearer_current_settings";
            recorder.BeginTrial();
            if (!recorder.Recording) { RestoreMetadata(); message = recorder.Status; return; }
            folder = recorder.OutputDirectory;
            try
            {
                samples = new StreamWriter(Path.Combine(folder, "task1-teleop.csv")) { AutoFlush = true };
                samples.WriteLine("time_s,phase,glove_fresh,controller_tracked,grip,tcp_x,tcp_y,tcp_z,wrist_x,wrist_y,wrist_z,target_x,target_y,target_z,ik_error_m,sigma,contact,held,raw_valid,raw_x,raw_y,raw_z");
                recording = true; previousHeld = movedItem = null; moved = released = false;
                sampleCount = stale = lost = 0; maximumError = 0; nextSample = 0;
                devicesWorn = mappingCorrect = noUnexpectedMotion = noVisiblePenetration = noObviousJitter = noObviousDrift = resetConfirmed = false;
                phase = "接近与抓取"; notes = ""; message = "开始记录。按 Grip 控制掌心位置，手套控制指节。";
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException)
            { samples?.Dispose(); samples=null;recorder.EndTrial();RestoreMetadata();message=e.Message; }
        }
        void Observe()
        {
            if (!recording) return;
            if (!Application.isPlaying || !task || !recorder || !recorder.Recording || task.arm.Motor.InSeabed != task.arm.SeabedArea)
            { Finish(false, "场景、区域或记录状态变化，记录中断"); return; }
            var held = task.Held;
            if (held && held != previousHeld)
            {
                if (released || movedItem && movedItem != held) { Finish(false, "一轮中重复抓取或更换目标；请另起一轮"); return; }
                movedItem = held; phase = "已抓住；抬高至少 12 cm";
            }
            if (held && task.LiftVerified) { moved = true; phase = "已移动；张手释放"; }
            if (previousHeld && !held) { released = true; phase = moved ? "已释放；待落稳与复位确认" : "已释放，但尚未完成 12 cm 抬升"; }
            previousHeld = held;
            if (Time.unscaledTime < nextSample) return;
            nextSample = Time.unscaledTime + .05f;
            var arm = task.arm; sampleCount++; if (!task.GloveFresh) stale++; if (!arm.ControllerTracked) lost++;
            maximumError = Mathf.Max(maximumError, arm.PositionError);
            bool rawValid = InputDevices.GetDeviceAtXRNode(XRNode.RightHand).TryGetFeatureValue(CommonUsages.devicePosition, out Vector3 raw);
            string V(Vector3 v) => string.Format(CultureInfo.InvariantCulture, "{0:F6},{1:F6},{2:F6}", v.x, v.y, v.z);
            try
            {
                samples.WriteLine(string.Join(",", Time.unscaledTime.ToString("F6", CultureInfo.InvariantCulture), released ? "released" : moved ? "moved" : held ? "held" : "approach",
                    task.GloveFresh ? "1" : "0", arm.ControllerTracked ? "1" : "0", arm.GripHeld ? "1" : "0", V(arm.ControlledPosition), V(arm.Wrist.position), V(arm.FilteredTarget),
                    arm.PositionError.ToString("F6", CultureInfo.InvariantCulture), arm.MinimumSingularValue.ToString("F6", CultureInfo.InvariantCulture), arm.SurfaceContact ? "1" : "0", held ? "1" : "0", rawValid ? "1" : "0", V(raw)));
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { Finish(false, "采样写入失败：" + e.Message); }
            Repaint();
        }
        void Finish(bool pass, string detail)
        {
            if (!recording) return;
            recording = false; samples?.Dispose(); samples = null;
            int nextConsecutive = pass ? consecutive + 1 : 0;
            try
            {
                File.WriteAllText(Path.Combine(folder, "task1-wearer.json"), JsonUtility.ToJson(new Assessment {
                    utc=DateTime.UtcNow.ToString("O"), area=task?task.name:"unavailable", target=movedItem?movedItem.targetId:"unavailable", outcome=pass?"wearer_pass":"wearer_failure_or_interrupted",notes=detail,
                    phase=phase,recordingFolder=folder,consecutivePasses=nextConsecutive,samples=sampleCount,staleGloveSamples=stale,lostControllerSamples=lost,
                    devicesWorn=devicesWorn,mappingCorrect=mappingCorrect,noUnexpectedMotion=noUnexpectedMotion,noVisiblePenetration=noVisiblePenetration,
                    noObviousJitter=noObviousJitter,noObviousDrift=noObviousDrift,resetConfirmed=resetConfirmed,maximumSampledTcpError=maximumError
                },true));
                consecutive=nextConsecutive;
                if(recorder && recorder.Recording){if(pass)recorder.Success();else recorder.Failure();}
                message=consecutive>=3?"已保存三次连续佩戴通过记录。请连同场景版本、物种与备注归档。":"本轮已保存；下一次继续，失败会清零连续计数。";
            }
            catch(Exception e) when(e is IOException || e is UnauthorizedAccessException)
            {consecutive=0;if(recorder && recorder.Recording)recorder.EndTrial();message="保存未完成，不计通过："+e.Message;}
            finally {RestoreMetadata();}
        }
        void RestoreMetadata()
        {if(recorder){recorder.participantCode=originalParticipant;recorder.taskCode=originalTask;recorder.researchProfile=originalProfile;}}
    }
}
