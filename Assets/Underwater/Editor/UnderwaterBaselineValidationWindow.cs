using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public sealed class UnderwaterBaselineValidationWindow : EditorWindow
    {
        const string Profile = "P0_visual_audio_no_vibration";
        static readonly string[] TaskNames = { "T1 头动与空间观察", "T2 抓取、抬升与释放" };
        static readonly string[] TaskCodes = { "P0_T1_head_and_space", "P0_T2_pick_lift_release" };
        static readonly string[] CheckNames = {
            "两眼画面持续更新", "转头和平移时空间稳定", "声音实际听到且位置可理解",
            "手套开合与虚拟手一致", "抓取、抬升和释放可完成", "全过程没有手柄振动"
        };
        static readonly string[] Verdicts = { "未测", "通过", "失败", "不适用" };
        static readonly string[] PresenceScores = { "未评", "1", "2", "3", "4", "5", "6", "7" };
        static readonly string[] DiscomfortScores = { "未评", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10" };
        [SerializeField] string participant = "self";
        [SerializeField] int task;
        [SerializeField] int[] results = new int[6];
        [SerializeField] int presenceScore, discomfortScore, outcome;
        [SerializeField] string notes = "";
        [SerializeField] string currentFolder = "";
        [SerializeField] bool hasUnsavedAssessment;
        Vector2 scroll;
        string message = "";

        [MenuItem("Tools/Underwater/Presence Research/基线验收（P0）")]
        public static void Open()
        {
            var window = GetWindow<UnderwaterBaselineValidationWindow>("基线验收 P0");
            window.minSize = new Vector2(440, 550);
            window.Show();
        }

        void OnInspectorUpdate() { Repaint(); }

        public static bool ApplyBaseline(UnderwaterPresenceExperiment recorder)
        {
            if (!Application.isPlaying || !recorder || recorder.Recording) return false;
            foreach (var loop in Object.FindObjectsOfType<UnderwaterActionPerceptionLoop>()) loop.SetLoopEnabled(false);
            foreach (var contact in Object.FindObjectsOfType<Wa100SurfaceContact>())
                contact.HapticsEnabled = false;
            foreach (var model in Object.FindObjectsOfType<UnderwaterSensoryHydrodynamics>())
                model.controllerFlowFeedback = false;
            foreach (var natural in Object.FindObjectsOfType<UnderwaterNaturalPresence>()) natural.SetEnhanced(false);
            recorder.mode = UnderwaterPresenceExperiment.CueMode.ExistingFeedbackOnly;
            recorder.showContactMarker = false;
            recorder.playContactSound = false;
            recorder.researchProfile = Profile;
            return BaselineReady(recorder);
        }

        static bool BaselineReady(UnderwaterPresenceExperiment recorder)
        {
            if (!recorder || recorder.researchProfile != Profile) return false;
            var contacts = Object.FindObjectsOfType<Wa100SurfaceContact>();
            return contacts.Length > 0 && contacts.All(c => !c.HapticsEnabled) &&
                Object.FindObjectsOfType<UnderwaterNaturalPresence>().All(n => !n.enhanced) &&
                Object.FindObjectsOfType<UnderwaterActionPerceptionLoop>().All(n => !n.loopEnabled) &&
                Object.FindObjectsOfType<UnderwaterSensoryHydrodynamics>().All(m => !m.controllerFlowFeedback) &&
                recorder.mode == UnderwaterPresenceExperiment.CueMode.ExistingFeedbackOnly &&
                !recorder.showContactMarker && !recorder.playContactSound;
        }

        void OnGUI()
        {
            scroll = EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.HelpBox("先打开 UnderwaterRadarSurveyEditable 并进入 Play。佩戴 PICO 做实际动作，结束后在下方填写观察结果。", MessageType.Info);
            var recorder = Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            bool playing = EditorApplication.isPlaying && SceneManager.GetActiveScene().name == "UnderwaterRadarSurveyEditable";
            bool recording = recorder && recorder.Recording;
            using (new EditorGUI.DisabledScope(recording || hasUnsavedAssessment))
            {
                participant = EditorGUILayout.TextField("参与者代号", participant);
                task = EditorGUILayout.Popup("本次任务", task, TaskNames);
            }
            EditorGUILayout.LabelField(task == 0 ?
                "T1 顺序：转头 → 左右平移 → 靠近沙台 → X 切区 → 听声音。" :
                "T2 顺序：接近目标 → 手套闭合 → 抬升12cm → 张开放下。", EditorStyles.wordWrappedLabel);
            using (new EditorGUI.DisabledScope(!playing || !recorder || recording || hasUnsavedAssessment))
            {
                if (GUILayout.Button("1. 应用无振动基线"))
                    message = ApplyBaseline(recorder) ? "已设置。接下来开始记录。" : "请确认场景中已有接触与记录组件。";
                using (new EditorGUI.DisabledScope(!BaselineReady(recorder)))
                    if (GUILayout.Button("2. 开始本次记录")) Begin(recorder);
            }
            if (recording)
            {
                EditorGUILayout.HelpBox("正在记录。按任务顺序操作，结束后填写下方结果并保存。", MessageType.Info);
                if (!BaselineReady(recorder))
                    EditorGUILayout.HelpBox("当前设置已偏离无振动基线。请注明变化，并将本次作为排查记录。", MessageType.Warning);
            }
            EditorGUILayout.Space();
            for (int i = 0; i < CheckNames.Length; i++)
                results[i] = EditorGUILayout.Popup(CheckNames[i], results[i], Verdicts);
            presenceScore = EditorGUILayout.Popup("身处水下的感觉 1–7", presenceScore, PresenceScores);
            discomfortScore = EditorGUILayout.Popup("不适程度 0–10", discomfortScore, DiscomfortScores);
            outcome = EditorGUILayout.Popup("任务结果", outcome, new[] { "未标注", "成功", "失败" });
            EditorGUILayout.LabelField("问题发生的动作、看到/听到的现象");
            notes = EditorGUILayout.TextArea(notes, GUILayout.MinHeight(60));
            using (new EditorGUI.DisabledScope(!hasUnsavedAssessment || string.IsNullOrEmpty(currentFolder)))
                if (GUILayout.Button("3. 保存佩戴结果并结束记录")) SaveAssessment(recorder);
            EditorGUILayout.HelpBox("这里的分数用于工程验收。正式实验按冻结的量表和协议进行。", MessageType.Info);
            if (!string.IsNullOrEmpty(message))
                EditorGUILayout.LabelField(message, EditorStyles.wordWrappedLabel);
            if (!string.IsNullOrEmpty(currentFolder))
            {
                EditorGUILayout.SelectableLabel(currentFolder, EditorStyles.wordWrappedLabel, GUILayout.Height(45));
                if (GUILayout.Button("打开本次记录文件夹")) EditorUtility.RevealInFinder(currentFolder);
            }
            EditorGUILayout.EndScrollView();
        }

        void Begin(UnderwaterPresenceExperiment recorder)
        {
            recorder.participantCode = string.IsNullOrWhiteSpace(participant) ? "self" : participant.Trim();
            recorder.taskCode = TaskCodes[task];
            recorder.BeginTrial();
            if (!recorder.Recording) { message = recorder.Status; return; }
            currentFolder = recorder.OutputDirectory;
            results = new int[CheckNames.Length];
            presenceScore = discomfortScore = outcome = 0;
            notes = "";
            hasUnsavedAssessment = true;
            message = "记录已开始。";
        }

        void SaveAssessment(UnderwaterPresenceExperiment recorder)
        {
            try
            {
                var answers = Enumerable.Range(0, CheckNames.Length)
                    .Select(i => new Answer { item = CheckNames[i], result = Verdicts[results[i]] }).ToArray();
                var report = new Assessment {
                    utc = DateTime.UtcNow.ToString("O"), participant = participant, task = TaskCodes[task],
                    profile = Profile, scope = "Wearer-reported engineering validation",
                    baselineConfigurationAtSave = recorder && recorder.Recording && recorder.OutputDirectory == currentFolder
                        ? (BaselineReady(recorder) ? "verified" : "changed") : "unavailable",
                    answers = answers, presence1to7 = presenceScore, discomfort0to10 = discomfortScore - 1,
                    outcome = new[] { "unlabelled", "observer_success", "observer_failure" }[outcome],
                    notes = notes
                };
                File.AppendAllText(Path.Combine(currentFolder, "wearer-assessment.jsonl"), JsonUtility.ToJson(report) + "\n");
                if (recorder && recorder.Recording && recorder.OutputDirectory == currentFolder)
                {
                    if (outcome == 1) recorder.Success();
                    else if (outcome == 2) recorder.Failure();
                    else recorder.EndTrial();
                }
                hasUnsavedAssessment = false;
                message = "佩戴结果已追加保存。可选择下一项任务，再开始记录。";
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException)
            {
                message = "保存失败，可再次保存。 " + e.Message;
            }
        }

        [Serializable] class Answer { public string item, result; }
        [Serializable] class Assessment
        {
            public string utc, participant, task, profile, scope, outcome, notes, baselineConfigurationAtSave;
            public Answer[] answers;
            public int presence1to7, discomfort0to10;
        }
    }
}
