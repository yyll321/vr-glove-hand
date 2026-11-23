using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterSensoryHydrodynamicsChecks
    {
        static double nextPoll;
        static UnderwaterSensoryHydrodynamicsChecks() { EditorApplication.update += Poll; }
        static void Poll()
        {
            if (EditorApplication.timeSinceStartup < nextPoll || EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.isPlayingOrWillChangePlaymode) return;
            nextPoll = EditorApplication.timeSinceStartup + 1;
            const string request = "Logs/SensoryAugmentation/check.request";
            if (!File.Exists(request)) return;
            File.Delete(request);
            try { Run(); }
            catch (Exception e) { File.WriteAllText("Logs/SensoryAugmentation/check-failure.txt", e.ToString()); Debug.LogException(e); }
        }
        static int passed;
        static readonly List<string> details = new List<string>();
        static void Require(bool condition, string name) { if (!condition) throw new Exception(name); passed++; details.Add("PASS " + name); }
        static void Near(float a, float b, string name, float epsilon = .0001f) { Require(Mathf.Abs(a - b) < epsilon, name + " " + a.ToString("G5") + " vs " + b.ToString("G5")); }
        [MenuItem("Tools/Underwater/Presence Research/Select hidden hydrodynamic sensors (Play mode)")]
        public static void Select()
        {
            var model = Object.FindObjectOfType<UnderwaterSensoryHydrodynamics>();
            if (model) Selection.activeGameObject = model.gameObject;
            else Debug.LogWarning("Enter a water scene with grasp tasks in Play mode first.");
        }
        [MenuItem("Tools/Underwater/Presence Research/Verify hierarchical flow sensors")]
        public static void Run()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode) throw new Exception("Exit Play before isolated checks.");
            passed = 0; details.Clear();
            var previousScene = SceneManager.GetActiveScene();
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Additive);
            SceneManager.SetActiveScene(scene);
            try
            {
                var flow = new Vector3(.2f, 0, 0);
                var f = UnderwaterSensoryHydrodynamics.SurfaceForce(flow, Vector3.left, .5f, 1000);
                Near(f.x, 10, "windward pressure gives 10N for 0.2m/s,0.5m2");
                Near(f.y, 0, "no unrequested vertical force");
                Near(UnderwaterSensoryHydrodynamics.SurfaceForce(flow, Vector3.right, .5f, 1000).magnitude, 0, "leeward face ignored");
                Near(UnderwaterSensoryHydrodynamics.SurfaceForce(flow, Vector3.up, .5f, 1000).magnitude, 0, "tangential flow ignored");
                Near(UnderwaterSensoryHydrodynamics.SurfaceForce(flow * 2, Vector3.left, .5f, 1000).x, 40, "quadratic speed response");
                Near(UnderwaterSensoryHydrodynamics.SurfaceForce(-flow, Vector3.right, .5f, 1000).x, -10, "reverse current reverses force");
                Near(UnderwaterSensoryHydrodynamics.SurfaceForce(flow, Vector3.left, -1, 1000).magnitude, 0, "negative area rejected");
                Near(UnderwaterSensoryHydrodynamics.SurfaceForce(new Vector3(float.NaN, 0, 0), Vector3.left, 1, 1000).magnitude, 0, "NaN input rejected");
                float previous = 0;
                for (int i = 0; i <= 100; i++)
                {
                    float a = UnderwaterSensoryHydrodynamics.MapAmplitude(i, 20, .16f);
                    Require(a >= previous && a <= .16f && float.IsFinite(a), "mapping monotone and bounded " + i); previous = a;
                }
                Near(UnderwaterSensoryHydrodynamics.MapAmplitude(0, 20, .16f), 0, "zero load silent");
                Near(UnderwaterSensoryHydrodynamics.MapAmplitude(-10, 20, .16f), 0, "negative load silent");
                for (int bits = 0; bits < 64; bits++)
                {
                    bool head = (bits & 1) != 0, tracked = (bits & 2) != 0, interaction = (bits & 4) != 0, micro = (bits & 8) != 0, fresh = (bits & 16) != 0, contact = (bits & 32) != 0;
                    bool expected = head && tracked && !contact && (micro ? interaction && fresh : !interaction);
                    Require(UnderwaterSensoryHydrodynamics.FeedbackAllowed(head, tracked, interaction, micro, fresh, contact) == expected, "stage/priority/reliability gate " + bits);
                }
                var presence = new GameObject("test directed ambient flow").AddComponent<UnderwaterPresence>();
                presence.poolCurrent = presence.seaCurrent = Vector3.right * 1.5f; presence.flowStrength = 1;
                var model = new GameObject("test hidden sensors").AddComponent<UnderwaterSensoryHydrodynamics>(); model.presence = presence;
                var force = model.IntegrateBox(new Vector3(0, 5, 0), Quaternion.identity, Vector3.one * .5f, Vector3.zero, Vector3.zero);
                Require(force.x > 0 && Mathf.Abs(force.y) < 1 && Mathf.Abs(force.z) < force.x, "box integrates ambient with no visible sensors");
                Near(model.IntegrateBox(new Vector3(0, 12, 0), Quaternion.identity, Vector3.one * .5f, Vector3.zero, Vector3.zero).magnitude, 0, "out of water sensors silent");
                model.Baseline(); Require(!model.applyFreeObjectDrag && !model.controllerFlowFeedback, "A baseline switches both new effects off");
                model.NaturalOnly(); Require(model.applyFreeObjectDrag && !model.controllerFlowFeedback, "B isolates natural object effect");
                model.NaturalAndHaptics(); Require(model.applyFreeObjectDrag && model.controllerFlowFeedback, "C enables natural plus hierarchical feedback");
                Require(model.GetComponentsInChildren<Renderer>().Length == 0 && model.GetComponentsInChildren<Collider>().Length == 0, "sensor model creates no strength geometry or colliders");
                var targetGo = new GameObject("free-object fixture"); var target = targetGo.AddComponent<UnderwaterGraspTarget>();
                // Awake is not invoked for runtime-only scripts in edit mode.
                typeof(UnderwaterGraspTarget).GetMethod("Awake", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(target, null);
                target.Body.useGravity = false; target.Body.WakeUp(); target.Body.velocity = Vector3.zero;
                // Full scene binding is checked below; physics effects require a Play test.
                Require(target.Body && target.Shape, "free target body and collider remain present");
                int cameras = 0; foreach (var root in scene.GetRootGameObjects()) cameras += root.GetComponentsInChildren<Camera>(true).Length;
                Require(cameras == 0, "no camera added or manipulated");
            }
            finally { SceneManager.SetActiveScene(previousScene); EditorSceneManager.CloseScene(scene, true); }
            const string path = "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity";
            var loaded = SceneManager.GetSceneByPath(path); bool opened = !loaded.isLoaded;
            var survey = opened ? EditorSceneManager.OpenScene(path, OpenSceneMode.Additive) : loaded;
            try
            {
                int count = 0;
                foreach (var root in survey.GetRootGameObjects()) foreach (var task in root.GetComponentsInChildren<UnderwaterGraspTask>(true))
                {
                    Require(task.arm && task.arm.GetComponentInParent<UnderwaterRovMovement>(), "survey task has ROV ancestor: " + task.name); count++;
                }
                Require(count >= 2, "both region tasks bound");
            }
            finally { if (opened) EditorSceneManager.CloseScene(survey, true); }
            Directory.CreateDirectory("Logs/SensoryAugmentation");
            File.WriteAllText("Logs/SensoryAugmentation/checks.txt", string.Join("\n", details) + "\nTOTAL " + passed + "\n" + DateTime.UtcNow.ToString("O") + "\nNot a headset, hydrodynamic calibration or participant validation.");
            Debug.Log("PASS sensory hydrodynamics: " + passed);
        }
    }
}
