using System;
using System.Collections;
using System.IO;
using System.Linq;
using Unity.Collections;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    [InitializeOnLoad]
    public static class UnderwaterRovSedimentUpgrade
    {
        const string TestKey = "Underwater.RovSedimentTest";

        static UnderwaterRovSedimentUpgrade()
        {
            EditorApplication.playModeStateChanged += mode =>
            {
                if (mode != PlayModeStateChange.EnteredPlayMode || !SessionState.GetBool(TestKey, false)) return;
                SessionState.EraseBool(TestKey);
                new GameObject("ROV sediment verification").AddComponent<UnderwaterRovSedimentProbe>();
            };
        }

        [MenuItem("Tools/Underwater/Research/45 Ground Seabed ROV on Sediment")]
        public static void Apply()
        {
            var scene = SceneManager.GetActiveScene();
            if (scene.path != UnderwaterRadarSurveyTools.ScenePath || EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("Open the editable radar survey scene outside Play mode.");
            var mover = Object.FindObjectsOfType<UnderwaterRovMovement>().Single(r => r.seabed);
            var sediment = Object.FindObjectOfType<UnderwaterSeabedSediment>();
            var interaction = Object.FindObjectOfType<UnderwaterInteraction>();
            var frame = mover.transform.Find("ROV框架p");
            var mesh = frame ? frame.GetComponent<MeshFilter>() : null;
            if (!sediment || !sediment.bedMesh || !sediment.support || !interaction || !mesh || !mesh.sharedMesh || mesh.sharedMesh.vertexCount == 0)
                throw new InvalidOperationException("The original ROV frame mesh, sediment, and plume system must be present.");
            if (!sediment.Contains(mover.transform.position))
                throw new InvalidOperationException("The seabed ROV is outside the survey's sediment surface.");

            var forward = Vector3.ProjectOnPlane(mover.transform.rotation * mover.bodyAxesCorrection * Vector3.forward, Vector3.up).normalized;
            var right = Vector3.Cross(Vector3.up, forward);
            Vector3 frameOrigin = mover.transform.position;
            Vector3 ToBody(Vector3 vertex)
            {
                Vector3 offset = frame.TransformPoint(vertex) - frameOrigin;
                return new Vector3(Vector3.Dot(offset, right), offset.y, Vector3.Dot(offset, forward));
            }
            using var meshData = MeshUtility.AcquireReadOnlyMeshData(mesh.sharedMesh);
            using var vertices = new NativeArray<Vector3>(meshData[0].vertexCount, Allocator.Temp);
            meshData[0].GetVertices(vertices);
            float lowest = float.PositiveInfinity;
            foreach (var vertex in vertices) lowest = Mathf.Min(lowest, ToBody(vertex).y);
            Bounds rails = default;
            bool found = false;
            foreach (var vertex in vertices)
            {
                Vector3 p = ToBody(vertex);
                if (p.y > lowest + .065f) continue;
                if (found) rails.Encapsulate(p);
                else { rails = new Bounds(p, Vector3.zero); found = true; }
            }
            if (rails.extents.x < .15f || rails.extents.z < .15f)
                throw new InvalidOperationException("The lowest frame vertices do not form a stable footprint.");

            var contact = mover.GetComponent<UnderwaterRovSedimentContact>();
            if (!contact) contact = Undo.AddComponent<UnderwaterRovSedimentContact>(mover.gameObject);
            Undo.RecordObject(contact, "Set seabed ROV contact footprint");
            contact.sediment = sediment;
            contact.interaction = interaction;
            contact.skidCentreFromOrigin = new Vector3(rails.center.x, lowest, rails.center.z);
            contact.railHalfSpacing = rails.extents.x * .84f;
            contact.railHalfLength = rails.extents.z;
            float bed = contact.SampleBedHeight();
            float clearance = frameOrigin.y + lowest - bed;
            Undo.RecordObject(mover.transform, "Seat seabed ROV on its frame");
            mover.transform.position = new Vector3(frameOrigin.x, bed - lowest, frameOrigin.z);
            EditorUtility.SetDirty(contact);
            EditorSceneManager.MarkSceneDirty(scene);
            Directory.CreateDirectory("Logs/RovSediment");
            File.WriteAllText("Logs/RovSediment/placement.txt",
                $"Original frame clearance: {clearance:F4} m\nBed support: {bed:F4} m\n" +
                $"Saved Y correction: {-clearance:F4} m\nSkid centre in upright body axes: {contact.skidCentreFromOrigin:F3}\n" +
                $"Rails half spacing {contact.railHalfSpacing:F3} m, half length {contact.railHalfLength:F3} m\n");
        }

        [MenuItem("Tools/Underwater/Research/46 Check Grounded ROV Settling and Trails")]
        public static void Run()
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("Exit Play mode before running grounded ROV verification.");
            if (!Object.FindObjectOfType<UnderwaterRovSedimentContact>())
                throw new InvalidOperationException("Bind the seabed ROV to its sediment surface first.");
            SessionState.SetBool(TestKey, true);
            UnderwaterPhysicsTestMode.Enter();
        }
    }

    [DefaultExecutionOrder(55)]
    sealed class UnderwaterRovSedimentProbe : MonoBehaviour
    {
        [Serializable]
        sealed class Report
        {
            public string time, scope;
            public bool passed;
            public float parkedDepth, parkedMark, travelled, trailDepth;
            public int plumeEmissions, grains;
        }

        UnderwaterRovMovement mover;
        bool moving;

        void FixedUpdate()
        {
            if (moving && mover) mover.Move(Vector2.right, Time.fixedDeltaTime);
        }

        IEnumerator Start()
        {
            var contact = FindObjectOfType<UnderwaterRovSedimentContact>();
            mover = contact.GetComponent<UnderwaterRovMovement>();
            if (!mover.motor.InSeabed) mover.motor.SwitchArea();
            Vector3 origin = mover.transform.position;
            yield return new WaitForSeconds(4.5f);
            float parkedDepth = contact.LoadedDepth;
            float parkedMark = FindMark(contact.sediment, origin);
            int beforeEmissions = contact.PlumeEmissions;
            int beforeGrains = contact.interaction.EmittedGrains;
            moving = true;
            yield return new WaitForSeconds(2.2f);
            moving = false;
            Vector3 offset = mover.transform.position - origin;
            float travelled = new Vector2(offset.x, offset.z).magnitude;
            float trailDepth = FindMark(contact.sediment, mover.transform.position);
            int puffs = contact.PlumeEmissions - beforeEmissions;
            int grains = contact.interaction.EmittedGrains - beforeGrains;
            var report = new Report
            {
                time = DateTime.Now.ToString("O"),
                scope = "Unity ROV Move input, frame settlement, persistent bed deformation and existing advected sediment system.",
                passed = parkedDepth > .035f && parkedMark > .02f && travelled > .65f && trailDepth > .02f && puffs > 0 && grains > 0,
                parkedDepth = parkedDepth,
                parkedMark = parkedMark,
                travelled = travelled,
                trailDepth = trailDepth,
                plumeEmissions = puffs,
                grains = grains
            };
            Directory.CreateDirectory("Logs/RovSediment");
            File.WriteAllText("Logs/RovSediment/results.json", JsonUtility.ToJson(report, true));
            EditorApplication.isPlaying = false;
        }

        static float FindMark(UnderwaterSeabedSediment sediment, Vector3 centre)
        {
            float maximum = 0;
            for (int x = -5; x <= 5; x++)
            for (int z = -5; z <= 5; z++)
                maximum = Mathf.Max(maximum, sediment.CompactionAt(centre + new Vector3(x * .20f, 0, z * .20f)));
            return maximum;
        }
    }
}
