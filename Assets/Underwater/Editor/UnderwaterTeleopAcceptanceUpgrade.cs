using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public static class UnderwaterTeleopAcceptanceUpgrade
    {
        [MenuItem("Tools/Underwater/Task 1/Apply palm control and target collision fixes")]
        public static void Apply()
        {
            var scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open the survey scene outside Play.");
            var tasks = Object.FindObjectsOfType<UnderwaterGraspTask>();
            if (tasks.Length != 2 || tasks.Any(t => !t.arm || !t.arm.Contact || !t.arm.Contact.Hand || !t.arm.MasterSlave || !t.arm.WholeArmContact))
                throw new InvalidOperationException("Both regional arm/hand/task bindings are required.");
            string savedSpecular = File.ReadLines(scene.path).FirstOrDefault(line => line.StartsWith("  m_IndirectSpecularColor:"));
            Directory.CreateDirectory("Assets/Underwater/Backups");
            EditorSceneManager.SaveScene(scene, "Assets/Underwater/Backups/Survey-beforeTask1-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".unity", true);
            foreach (var task in tasks)
            {
                var arm = task.arm;
                // Calibrate in the saved mounting pose. Evaluate FK at this same
                // fixed palm point; fingers remain driven by the original glove.
                arm.ControlPointOffset = arm.Wrist.InverseTransformPoint(task.PalmPoint);
                arm.ContactMask = arm.Contact.SurfaceMask = arm.WholeArmContact.surfaceMask = (1 << 8) | (1 << 10);
                arm.MasterSlave.mode = UnderwaterMasterSlaveMapper.Mode.Position;
                EditorUtility.SetDirty(arm); EditorUtility.SetDirty(arm.Contact);
                EditorUtility.SetDirty(arm.WholeArmContact); EditorUtility.SetDirty(arm.MasterSlave);
                Debug.Log($"[Task1 calibration] {arm.name}: palm offset = {arm.ControlPointOffset:F6}");
            }
            EditorSceneManager.MarkSceneDirty(scene); EditorSceneManager.SaveScene(scene);
            // A null graphics device recomputes this cached lighting colour as
            // black during serialization. Keep the saved visual configuration.
            if (Application.isBatchMode && savedSpecular != null)
            {
                var lines = File.ReadAllLines(scene.path);
                for (int i=0;i<lines.Length;i++) if (lines[i].StartsWith("  m_IndirectSpecularColor:")) lines[i]=savedSpecular;
                File.WriteAllLines(scene.path,lines,new System.Text.UTF8Encoding(false));
            }
        }
        public static void ApplyAndRunBatch()
        {
            EditorSceneManager.OpenScene(UnderwaterRadarSurveyTools.ScenePath);
            Apply(); UnderwaterTeleopAcceptanceChecks.RunBatch();
        }
    }
}
