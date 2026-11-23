using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace UnderwaterBaseline.Editor
{
    public static class UnderwaterPresenceResearchTools
    {
        [MenuItem("Tools/Underwater/Presence Research/Select trial recorder (Play mode)")]
        public static void Select()
        {
            var recorder = UnityEngine.Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            if (!recorder) { Debug.LogWarning("Enter an underwater grasp scene in Play mode. Recorder installs at runtime; source scenes remain user-editable."); return; }
            Selection.activeGameObject = recorder.gameObject;
        }
        [MenuItem("Tools/Underwater/Presence Research/Begin trial")]
        public static void Begin() { var r = UnityEngine.Object.FindObjectOfType<UnderwaterPresenceExperiment>(); if (r) r.BeginTrial(); }
        [MenuItem("Tools/Underwater/Presence Research/End trial")]
        public static void End() { var r = UnityEngine.Object.FindObjectOfType<UnderwaterPresenceExperiment>(); if (r) r.EndTrial(); }
        [MenuItem("Tools/Underwater/Presence Research/Check cue gating and percentile")]
        public static void Check()
        {
            int assertions = 0;
            foreach (UnderwaterPresenceExperiment.CueMode mode in Enum.GetValues(typeof(UnderwaterPresenceExperiment.CueMode)))
            for (int bits = 0; bits < 16; bits++)
            {
                bool contact = (bits & 1) != 0, fresh = (bits & 2) != 0, controller = (bits & 4) != 0, head = (bits & 8) != 0;
                bool expected = mode == UnderwaterPresenceExperiment.CueMode.VisualAudio ? contact : mode == UnderwaterPresenceExperiment.CueMode.ReliabilityGated && bits == 15;
                if (UnderwaterPresenceExperiment.CueAllowed(mode, contact, fresh, controller, head) != expected) throw new Exception("Cue gating mismatch: " + mode + " " + bits);
                assertions++;
            }
            var values = new List<float>(); for (int i = 1; i <= 100; i++) values.Add(i);
            if (UnderwaterPresenceExperiment.Percentile(values, .95f) != 95 || UnderwaterPresenceExperiment.Percentile(values, .99f) != 99 || UnderwaterPresenceExperiment.Percentile(new List<float>(), .95f) != 0) throw new Exception("Percentile mismatch");
            Directory.CreateDirectory("Logs/PresenceResearch");
            File.WriteAllText("Logs/PresenceResearch/logic-checks.txt", "PASS " + (assertions + 3) + " deterministic assertions. " + DateTime.UtcNow.ToString("O") + "\nNot a headset, audio or participant validation.");
            Debug.Log("PASS presence research logic checks: " + (assertions + 3));
        }
    }
}
