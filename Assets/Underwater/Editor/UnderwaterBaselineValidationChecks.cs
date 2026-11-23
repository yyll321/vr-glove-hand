using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterBaselineValidationChecks
    {
        const string Folder = "Logs/PresenceResearch/R05";
        const string OwnedPlay = "Underwater.P0Checks.OwnedPlay";
        static double nextPoll;
        static UnderwaterBaselineValidationChecks() { EditorApplication.update += Poll; }

        static void Poll()
        {
            if (EditorApplication.timeSinceStartup < nextPoll || EditorApplication.isCompiling || EditorApplication.isUpdating) return;
            nextPoll = EditorApplication.timeSinceStartup + .5;
            string request = Folder + "/tool-check.request";
            if (!File.Exists(request)) return;
            if (!EditorApplication.isPlaying)
            {
                if (EditorApplication.isPlayingOrWillChangePlaymode) return;
                if (SceneManager.GetActiveScene().name != "UnderwaterRadarSurveyEditable") return;
                SessionState.SetBool(OwnedPlay, true);
                EditorApplication.isPlaying = true;
                return;
            }
            if (Time.frameCount < 10) return;
            File.Delete(request);
            try { Verify(); }
            catch (Exception e)
            {
                File.WriteAllText(Folder + "/tool-check-failure.txt", e.ToString());
                Debug.LogException(e);
            }
            finally
            {
                if (SessionState.GetBool(OwnedPlay, false))
                {
                    SessionState.EraseBool(OwnedPlay);
                    EditorApplication.isPlaying = false;
                }
            }
        }

        [MenuItem("Tools/Underwater/Presence Research/Verify P0 switches and recording (Play mode)")]
        public static void Verify()
        {
            if (!Application.isPlaying) throw new InvalidOperationException("Enter Play for the P0 software check.");
            var recorder = Object.FindObjectOfType<UnderwaterPresenceExperiment>();
            if (!recorder || recorder.Recording) throw new InvalidOperationException("An idle recorder is required.");
            var contacts = Object.FindObjectsOfType<Wa100SurfaceContact>();
            var models = Object.FindObjectsOfType<UnderwaterSensoryHydrodynamics>();
            bool[] originalContacts = contacts.Select(c => c.HapticsEnabled).ToArray();
            bool[] originalModels = models.Select(m => m.controllerFlowFeedback).ToArray();
            var mode = recorder.mode;
            var natural = Object.FindObjectOfType<UnderwaterNaturalPresence>();
            bool originalNatural = natural && natural.enhanced;
            var loop = Object.FindObjectOfType<UnderwaterActionPerceptionLoop>();bool originalLoop = loop && loop.loopEnabled;
            bool marker = recorder.showContactMarker, audio = recorder.playContactSound;
            string participant = recorder.participantCode, task = recorder.taskCode, profile = recorder.researchProfile;
            Directory.CreateDirectory(Folder);
            try
            {
                if (contacts.Length < 2 || models.Length == 0) throw new Exception("Expected both regional contacts and the flow module.");
                if (!UnderwaterBaselineValidationWindow.ApplyBaseline(recorder)) throw new Exception("Baseline application failed.");
                if (contacts.Any(c => c.HapticsEnabled) || models.Any(m => m.controllerFlowFeedback))
                    throw new Exception("A vibration switch remains enabled.");
                recorder.participantCode = "software_check";
                recorder.taskCode = "P0_recording_regression";
                recorder.BeginTrial();
                if (!recorder.Recording) throw new Exception(recorder.Status);
                string path = recorder.OutputDirectory;
                var conditions = JsonUtility.FromJson<RecordedConditions>(File.ReadAllText(Path.Combine(path, "conditions.json")));
                if (conditions.schemaVersion != 2 || conditions.researchProfile != "P0_visual_audio_no_vibration")
                    throw new Exception("Recording profile or schema missing.");
                if (conditions.flowControllerFeedback || conditions.marker || conditions.audio)
                    throw new Exception("Recording does not describe the applied condition.");
                if (conditions.contactControllerFeedback == null || conditions.contactControllerFeedback.Length != contacts.Length ||
                    conditions.contactControllerFeedback.Any(c => c.enabled))
                    throw new Exception("Regional contact vibration settings were not captured.");
                recorder.EndTrial();
                string[] files = { "conditions.json", "samples.csv", "events.jsonl", "summary.json" };
                if (files.Any(f => !File.Exists(Path.Combine(path, f)))) throw new Exception("A trial output is missing.");
                File.WriteAllText(Folder + "/tool-check.json", JsonUtility.ToJson(new CheckReport {
                    utc = DateTime.UtcNow.ToString("O"), passed = true, regionalContacts = contacts.Length, trialFolder = path,
                    scope = "Software switches and file serialization. Wearer judgments unmeasured."
                }, true));
                UnderwaterBaselineValidationWindow.Open();
            }
            finally
            {
                if (recorder.Recording) recorder.EndTrial();
                for (int i = 0; i < contacts.Length; i++) if (contacts[i]) contacts[i].HapticsEnabled = originalContacts[i];
                for (int i = 0; i < models.Length; i++) if (models[i]) models[i].controllerFlowFeedback = originalModels[i];
                recorder.mode = mode;
                if (natural) natural.SetEnhanced(originalNatural);
                if (loop) loop.SetLoopEnabled(originalLoop);
                recorder.showContactMarker = marker; recorder.playContactSound = audio;
                recorder.participantCode = participant; recorder.taskCode = task; recorder.researchProfile = profile;
            }
        }

        [Serializable] class ContactSetting { public bool enabled; }
        [Serializable] class RecordedConditions
        {
            public int schemaVersion;
            public string researchProfile;
            public bool flowControllerFeedback, marker, audio;
            public ContactSetting[] contactControllerFeedback;
        }
        [Serializable] class CheckReport { public string utc, scope, trialFolder; public bool passed; public int regionalContacts; }
    }
}
