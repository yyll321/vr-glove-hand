using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace UnderwaterBaseline
{
    // Observational instrumentation; no joint, camera, physics or input writes.
    [DefaultExecutionOrder(400)]
    public sealed class UnderwaterPresenceExperiment : MonoBehaviour
    {
        public enum CueMode { ExistingFeedbackOnly, VisualAudio, ReliabilityGated }
        public CueMode mode = CueMode.ReliabilityGated;
        public string participantCode = "pilot", taskCode = "sand_pick_lift_release";
        public string researchProfile = "existing_project";
        [Tooltip("Record actual configured condition. This field does not inject delay or change visibility.")]
        public string visibilityCondition = "unchanged", delayCondition = "native_no_injection";
        public bool showContactMarker = false, playContactSound = false;
        [Range(0, .2f)] public float contactSoundVolume = .04f;
        public bool Recording { get; private set; }
        public string OutputDirectory { get; private set; }
        public string Status { get; private set; } = "Not recording; use Inspector context menu Begin trial";
        public UnderwaterGraspTask ActiveTask { get; private set; }
        UnderwaterGraspTask[] tasks;
        UnderwaterHeadTracking head;
        UnderwaterSoundscape soundscape;
        UnderwaterSensoryHydrodynamics sensoryHydrodynamics;
        LineRenderer marker;
        Material markerMaterial;
        AudioSource contactAudio;
        AudioClip clip;
        StreamWriter samples, events;
        readonly List<float> frameMs = new List<float>();
        float started, nextSample, nextDiscovery;
        int contactEntries, attachments, releases, invalidHeadFrames, staleGloveFrames, frames;
        float wristPath, previousWristTime, previousPositionError;
        Vector3 previousWrist;
        UnderwaterGraspTask previousTask;
        UnderwaterGraspTarget previousHeld;
        bool previousContact, cueWasActive, headWasValid;
        string previousMode;
        bool previousSensoryEnabled, previousNaturalDrag, previousFlowFeedback;
        bool previousContactControllerFeedback;
        UnderwaterActionPerceptionLoop recordedLoop;
        bool ownsLoopRecording;
        float lastMeasuredElapsed;
        float nextCueAt;
        readonly CultureInfo invariant = CultureInfo.InvariantCulture;
        static bool hooked;
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetHook() { SceneManager.sceneLoaded -= SceneLoaded; hooked = false; }
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Bootstrap()
        {
            if (!hooked) { SceneManager.sceneLoaded += SceneLoaded; hooked = true; }
            InstallForCurrentScene();
        }
        static void SceneLoaded(Scene scene, LoadSceneMode loadMode) { InstallForCurrentScene(); }
        static void InstallForCurrentScene()
        {
            if (FindObjectOfType<UnderwaterPresenceExperiment>() || !FindObjectOfType<UnderwaterGraspTask>()) return;
            new GameObject("Presence Research - contact cues and trial recorder").AddComponent<UnderwaterPresenceExperiment>();
        }
        void Start() { Discover(); CreateCues(); }
        void Discover()
        {
            tasks = FindObjectsOfType<UnderwaterGraspTask>(); head = FindObjectOfType<UnderwaterHeadTracking>(); soundscape = FindObjectOfType<UnderwaterSoundscape>(); sensoryHydrodynamics = FindObjectOfType<UnderwaterSensoryHydrodynamics>();
            nextDiscovery = Time.unscaledTime + 2;
        }
        void CreateCues()
        {
            var go = new GameObject("Contact event marker (visual proxy, not measured contact position)");
            go.transform.SetParent(transform, false);
            marker = go.AddComponent<LineRenderer>(); marker.useWorldSpace = false; marker.loop = true;
            marker.widthMultiplier = .002f; marker.positionCount = 32;
            var shader = Shader.Find("Universal Render Pipeline/Unlit");
            if (!shader) shader = Shader.Find("Sprites/Default");
            if (shader)
            {
                markerMaterial = new Material(shader); marker.sharedMaterial = markerMaterial;
                if (markerMaterial.HasProperty("_BaseColor")) markerMaterial.SetColor("_BaseColor", new Color(.35f, .95f, .72f));
                if (markerMaterial.HasProperty("_Color")) markerMaterial.color = new Color(.35f, .95f, .72f);
            }
            for (int i = 0; i < 32; i++) { float a = i * Mathf.PI * 2 / 32; marker.SetPosition(i, new Vector3(Mathf.Cos(a), Mathf.Sin(a), 0) * .018f); }
            marker.enabled = false;
            contactAudio = go.AddComponent<AudioSource>(); contactAudio.playOnAwake = false;
            contactAudio.spatialBlend = 1; contactAudio.minDistance = .1f; contactAudio.maxDistance = 3;
            contactAudio.rolloffMode = AudioRolloffMode.Linear;
            const int rate = 24000; var data = new float[1440];
            for (int i = 0; i < data.Length; i++) { float t = (float)i / rate; data[i] = Mathf.Sin(2 * Mathf.PI * 520 * t) * Mathf.Exp(-t * 100) * Mathf.Min(1, t * 1000); }
            clip = AudioClip.Create("Synthetic contact cue - not physical underwater acoustics", data.Length, 1, rate, false); clip.SetData(data, 0);
            contactAudio.clip = clip;
        }
        public static bool CueAllowed(CueMode selected, bool contact, bool fresh, bool controllerTracked, bool headTracked)
        { return selected != CueMode.ExistingFeedbackOnly && contact && (selected != CueMode.ReliabilityGated || fresh && controllerTracked && headTracked); }
        void LateUpdate()
        {
            if (Time.unscaledTime >= nextDiscovery) Discover();
            ActiveTask = null;
            if (tasks != null) foreach (var t in tasks)
                if (t && t.isActiveAndEnabled && t.arm && t.arm.Motor && t.arm.Motor.InSeabed == t.arm.SeabedArea) { ActiveTask = t; break; }
            var arm = ActiveTask ? ActiveTask.arm : null;
            var haptics = arm && arm.Contact ? arm.Contact.Haptics : null;
            if (!haptics && arm) haptics = arm.GetComponentInChildren<Wa100ContactHaptics>();
            bool contact = haptics && haptics.ContactActive;
            bool headValid = head && head.PoseValid;
            bool allowed = CueAllowed(mode, contact, ActiveTask && ActiveTask.GloveFresh, arm && arm.ControllerTracked, headValid);
            if (ActiveTask != previousTask)
            {
                if (Recording) Event("active_task_changed", ActiveTask ? ActiveTask.name : "none");
                previousHeld = ActiveTask ? ActiveTask.Held : null; previousContact = contact; cueWasActive = false;
                previousTask = ActiveTask; previousWristTime = 0;
            }
            if (marker)
            {
                marker.enabled = allowed && showContactMarker;
                if (arm && arm.Wrist) marker.transform.position = arm.Wrist.position + Vector3.up * .055f;
                if (head && head.eye) marker.transform.rotation = head.eye.transform.rotation;
            }
            if (allowed && !cueWasActive && Time.unscaledTime >= nextCueAt)
            {
                nextCueAt = Time.unscaledTime + .2f;
                bool audioAllowed = playContactSound && (!soundscape || !soundscape.muted) && !AudioListener.pause;
                if (audioAllowed && contactAudio) { contactAudio.volume = contactSoundVolume; contactAudio.Play(); }
                if (Recording) Event("cue_requested", "visual=" + showContactMarker + ";audio=" + audioAllowed + "; CPU request time only");
            }
            if ((!allowed || soundscape && soundscape.muted) && contactAudio && contactAudio.isPlaying) contactAudio.Stop();
            cueWasActive = allowed;
            if (!Recording) return;
            float dt = Time.unscaledDeltaTime; frameMs.Add(dt * 1000); frames++;
            lastMeasuredElapsed=Mathf.Max(lastMeasuredElapsed,Time.unscaledTime-started);
            if (!headValid) invalidHeadFrames++;
            if (!ActiveTask || !ActiveTask.GloveFresh) staleGloveFrames++;
            if (mode.ToString() != previousMode) { Event("condition_changed", mode.ToString()); previousMode = mode.ToString(); }
            bool sensoryEnabled = sensoryHydrodynamics && sensoryHydrodynamics.isActiveAndEnabled;
            bool naturalDrag = sensoryEnabled && sensoryHydrodynamics.applyFreeObjectDrag;
            bool flowFeedback = sensoryEnabled && sensoryHydrodynamics.controllerFlowFeedback;
            bool contactControllerFeedback = arm && arm.Contact && arm.Contact.HapticsEnabled;
            if (contactControllerFeedback != previousContactControllerFeedback)
            {
                Event("contact_controller_feedback_changed", "enabled=" + contactControllerFeedback);
                previousContactControllerFeedback = contactControllerFeedback;
            }
            if (sensoryEnabled != previousSensoryEnabled || naturalDrag != previousNaturalDrag || flowFeedback != previousFlowFeedback)
            {
                Event("sensory_condition_changed", "enabled=" + sensoryEnabled + ";object_drag=" + naturalDrag + ";flow_haptics=" + flowFeedback);
                previousSensoryEnabled = sensoryEnabled; previousNaturalDrag = naturalDrag; previousFlowFeedback = flowFeedback;
            }
            if (headValid != headWasValid) { Event("head_tracking", headValid ? "valid" : "invalid"); headWasValid = headValid; }
            if (contact && !previousContact) { contactEntries++; Event("contact_enter", haptics.ContactName); }
            if (!contact && previousContact) Event("contact_exit", "");
            previousContact = contact;
            if (ActiveTask && ActiveTask.Held != previousHeld)
            {
                if (previousHeld) { releases++; Event("release", previousHeld.targetId); }
                if (ActiveTask.Held) { attachments++; Event("attach", ActiveTask.Held.targetId); }
                previousHeld = ActiveTask.Held;
            }
            if (arm && arm.Wrist)
            {
                if (previousWristTime > 0) wristPath += Vector3.Distance(previousWrist, arm.Wrist.position);
                previousWrist = arm.Wrist.position; previousWristTime = Time.unscaledTime;
                previousPositionError = arm.PositionError;
            }
            if (Time.unscaledTime < nextSample) return;
            nextSample = Time.unscaledTime + .1f;
            try
            {
                float age = -1;
                if (ActiveTask && ActiveTask.glove && DateTime.TryParse(ActiveTask.glove.LastInputUtc, out var stamp)) age = Mathf.Max(0, (float)(DateTime.UtcNow - stamp.ToUniversalTime()).TotalMilliseconds);
                Vector3 p = arm && arm.Wrist ? arm.Wrist.position : Vector3.zero;
                var sensory = sensoryHydrodynamics && sensoryHydrodynamics.isActiveAndEnabled ? sensoryHydrodynamics.Current : default;
                samples.WriteLine(string.Join(",", (Time.unscaledTime - started).ToString("F4", invariant), (dt * 1000).ToString("F3", invariant), headValid ? "1" : "0", ActiveTask && ActiveTask.GloveFresh ? "1" : "0", arm && arm.ControllerTracked ? "1" : "0", age.ToString("F2", invariant), p.x.ToString("F5", invariant), p.y.ToString("F5", invariant), p.z.ToString("F5", invariant), previousPositionError.ToString("F5", invariant), contact ? "1" : "0", ActiveTask && ActiveTask.Held ? "1" : "0", mode.ToString(), sensory.valid ? "1" : "0", "simulation_only", sensory.nearLoadNewtons.ToString("F4", invariant), sensory.microLoadNewtons.ToString("F4", invariant), sensory.nearAmplitude.ToString("F4", invariant), sensory.microAmplitude.ToString("F4", invariant), sensory.stage ?? "unavailable",
                    sensory.farCurrent.x.ToString("F4", invariant), sensory.farCurrent.y.ToString("F4", invariant), sensory.farCurrent.z.ToString("F4", invariant),
                    sensory.nearForce.x.ToString("F4", invariant), sensory.nearForce.y.ToString("F4", invariant), sensory.nearForce.z.ToString("F4", invariant),
                    sensory.microForce.x.ToString("F4", invariant), sensory.microForce.y.ToString("F4", invariant), sensory.microForce.z.ToString("F4", invariant)));
            }
            catch (IOException e) { StopAfterIoError(e); }
        }
        [ContextMenu("Begin trial")]
        public void BeginTrial()
        {
            if (!Application.isPlaying || Recording) return;
            Discover();
            try
            {
                string root = Application.isEditor ? Path.GetFullPath("Logs/PresenceResearch") : Path.Combine(Application.persistentDataPath, "PresenceResearch");
                OutputDirectory = Path.Combine(root, DateTime.UtcNow.ToString("yyyyMMddTHHmmssfffZ") + "-" + Guid.NewGuid().ToString("N").Substring(0, 6));
                Directory.CreateDirectory(OutputDirectory);
                samples = new StreamWriter(Path.Combine(OutputDirectory, "samples.csv")) { AutoFlush = true };
                events = new StreamWriter(Path.Combine(OutputDirectory, "events.jsonl")) { AutoFlush = true };
                samples.WriteLine("elapsed_s,app_frame_ms,head_valid,glove_fresh,controller_tracked,glove_receive_age_ms,wrist_x_m,wrist_y_m,wrist_z_m,ik_error_m,contact,held,cue_mode,sensory_valid,sensory_source,near_load_proxy_N,micro_load_proxy_N,near_amplitude,micro_amplitude,sensory_stage,far_current_x_mps,far_current_y_mps,far_current_z_mps,near_force_proxy_x_N,near_force_proxy_y_N,near_force_proxy_z_N,micro_force_proxy_x_N,micro_force_proxy_y_N,micro_force_proxy_z_N");
                frameMs.Clear(); lastMeasuredElapsed=0; contactEntries = attachments = releases = invalidHeadFrames = staleGloveFrames = frames = 0;
                wristPath = previousWristTime = 0; started = Time.unscaledTime; nextSample = started;
                previousMode = mode.ToString(); Recording = true; Status = "Recording: " + OutputDirectory;
                var contacts = FindObjectsOfType<Wa100SurfaceContact>();
                var natural = FindObjectOfType<UnderwaterNaturalPresence>();
                recordedLoop = FindObjectOfType<UnderwaterActionPerceptionLoop>();
                var contactSettings = Array.ConvertAll(contacts, c => new ContactFeedbackCondition {
                    objectName = c.name, seabed = c.Arm && c.Arm.SeabedArea, enabled = c.HapticsEnabled });
                File.WriteAllText(Path.Combine(OutputDirectory, "conditions.json"), JsonUtility.ToJson(new Conditions { schemaVersion = 2, researchProfile = researchProfile,
                    contactControllerFeedback = contactSettings, wearerConfirmedAudible = soundscape && soundscape.wearerConfirmedAudible,
                    audibilityConfirmedUtc = soundscape ? soundscape.audibilityConfirmedUtc : "", actionPerception = recordedLoop ? recordedLoop.Condition : null, naturalContactInstalled = natural,
                    naturalContactEnabled = natural && natural.enhanced, naturalContactAudio = natural && natural.contactAudio,
                    naturalFocusLighting = natural && natural.focusLighting, naturalSiltGain = natural ? natural.siltGain : 0,
                    utc = DateTime.UtcNow.ToString("O"), participant = participantCode, task = taskCode, mode = mode.ToString(), visibility = visibilityCondition, delay = delayCondition, scene = SceneManager.GetActiveScene().name, unity = Application.unityVersion, appVersion = Application.version, marker = showContactMarker, audio = playContactSound, audioVolume = contactSoundVolume,
                    sensoryInstalled = sensoryHydrodynamics, sensoryEnabled = sensoryHydrodynamics && sensoryHydrodynamics.isActiveAndEnabled,
                    naturalObjectDrag = sensoryHydrodynamics && sensoryHydrodynamics.applyFreeObjectDrag, flowControllerFeedback = sensoryHydrodynamics && sensoryHydrodynamics.controllerFlowFeedback,
                    sensoryModel = "simulation_only_surface_pressure_proxy", nearReferenceN = sensoryHydrodynamics ? sensoryHydrodynamics.nearReferenceNewtons : 0, microReferenceN = sensoryHydrodynamics ? sensoryHydrodynamics.microReferenceNewtons : 0,
                    maxObjectAcceleration = sensoryHydrodynamics ? sensoryHydrodynamics.maximumObjectAcceleration : 0 }, true));
                if (recordedLoop && recordedLoop.loopEnabled && !recordedLoop.Recording)
                { recordedLoop.BeginRecording(participantCode, researchProfile, OutputDirectory); ownsLoopRecording = recordedLoop.Recording; }
                Event("trial_begin", "Recordings contain software observations only. No display/audio/haptic physical latency measurement.");
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { StopAfterIoError(e); }
        }
        [ContextMenu("End trial - outcome unlabelled")]
        public void EndTrial() { Finish("unlabelled"); }
        [ContextMenu("End trial - task success (observer labelled)")]
        public void Success() { Finish("observer_success"); }
        [ContextMenu("End trial - task failure (observer labelled)")]
        public void Failure() { Finish("observer_failure"); }
        void Finish(string outcome)
        {
            if (!Recording) return;
            try
            {
                Event("trial_end", outcome); frameMs.Sort();
                File.WriteAllText(Path.Combine(OutputDirectory, "summary.json"), JsonUtility.ToJson(new Summary { outcome = outcome, durationSeconds = Mathf.Max(lastMeasuredElapsed,Mathf.Max(0,Time.unscaledTime-started)), sampledFrames = frames, frameP95Ms = Percentile(frameMs, .95f), frameP99Ms = Percentile(frameMs, .99f), invalidHeadFraction = frames > 0 ? (float)invalidHeadFrames / frames : 0, staleGloveFraction = frames > 0 ? (float)staleGloveFrames / frames : 0, wristPathMetres = wristPath, contactEntries = contactEntries, attachments = attachments, releases = releases }, true));
                Status = "Trial saved: " + OutputDirectory;
            }
            catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { Status = "Save failed: " + e.Message; Debug.LogError(Status); }
            finally { Recording = false; DisposeWriters(); }
        }
        public static float Percentile(List<float> sorted, float q) { return sorted.Count == 0 ? 0 : sorted[Mathf.Clamp(Mathf.CeilToInt(q * sorted.Count) - 1, 0, sorted.Count - 1)]; }
        void Event(string action, string detail)
        {
            try { events?.WriteLine(JsonUtility.ToJson(new EventEntry { utc = DateTime.UtcNow.ToString("O"), elapsed = Time.unscaledTime - started, action = action, detail = detail, mode = mode.ToString() })); }
            catch (IOException e) { StopAfterIoError(e); }
        }
        void StopAfterIoError(Exception e) { Recording = false; DisposeWriters(); Status = "Recording stopped: " + e.Message; Debug.LogError(Status); }
        void DisposeWriters() { samples?.Dispose(); events?.Dispose(); samples = events = null; if (ownsLoopRecording && recordedLoop) recordedLoop.EndRecording(); ownsLoopRecording = false; }
        void OnDisable() { Finish("interrupted"); if (marker) marker.enabled = false; if (contactAudio) contactAudio.Stop(); cueWasActive = false; }
        void OnDestroy() { if (markerMaterial) Destroy(markerMaterial); if (clip) Destroy(clip); }
        [Serializable] class EventEntry { public string utc, action, detail, mode; public float elapsed; }
        [Serializable] class ContactFeedbackCondition { public string objectName; public bool seabed, enabled; }
        [Serializable] class Conditions { public int schemaVersion; public string researchProfile; public ContactFeedbackCondition[] contactControllerFeedback; public UnderwaterActionPerceptionLoop.LoopCondition actionPerception; public string utc, participant, task, mode, visibility, delay, scene, unity, appVersion, sensoryModel,audibilityConfirmedUtc; public bool marker, audio, sensoryInstalled, sensoryEnabled, naturalObjectDrag, flowControllerFeedback, naturalContactInstalled, naturalContactEnabled, naturalContactAudio, naturalFocusLighting,wearerConfirmedAudible; public float audioVolume, nearReferenceN, microReferenceN, maxObjectAcceleration, naturalSiltGain; }
        [Serializable] class Summary { public string outcome; public float durationSeconds, frameP95Ms, frameP99Ms, invalidHeadFraction, staleGloveFraction, wristPathMetres; public int sampledFrames, contactEntries, attachments, releases; }
    }
}
