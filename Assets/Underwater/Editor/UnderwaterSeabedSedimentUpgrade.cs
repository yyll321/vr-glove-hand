using System;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public static class UnderwaterSeabedSedimentUpgrade
    {
        const string MeshPath = "Assets/Underwater/SandInteraction/SeabedFineSediment.asset";
        const string MaterialPath = "Assets/Underwater/SandInteraction/SeabedWetSand.mat";
        const int Columns = 100, Rows = 160;

        [MenuItem("Tools/Underwater/Research/43 Apply Full Seabed Fine Sand")]
        public static void Apply()
        {
            var scene = SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open the editable survey scene in Edit Mode first.");

            var task = Object.FindObjectsOfType<UnderwaterGraspTask>().Single(t => t.arm.SeabedArea);
            var bench = task.GetComponentInChildren<UnderwaterGraspBench>();
            var detail = bench.deformable;
            if (detail.sediment) return;

            var terrain = GroundTransform(scene);
            var ground = GroundMesh(terrain);

            var surface = AssetDatabase.LoadAssetAtPath<Mesh>(MeshPath);
            if (!surface)
            {
                surface = Object.Instantiate(ground);
                surface.name = "Seabed Fine Sediment";
                SetRelief(surface, ground, terrain.InverseTransformPoint(detail.transform.position), bench.sandDepth);
                AssetDatabase.CreateAsset(surface, MeshPath);
            }
            var cover = new GameObject("Seabed fine sand - continuous sediment", typeof(MeshFilter), typeof(MeshRenderer));
            cover.transform.SetParent(terrain, false);
            cover.layer = detail.gameObject.layer;
            cover.GetComponent<MeshFilter>().sharedMesh = surface;
            var supportObject = new GameObject("Seabed soft support", typeof(MeshCollider));
            supportObject.layer = cover.layer;
            supportObject.transform.SetParent(cover.transform, false);
            supportObject.transform.localPosition = Vector3.down * bench.visualSurfaceOffset;
            var sediment = cover.AddComponent<UnderwaterSeabedSediment>();
            sediment.bedMesh = surface;
            sediment.columns = Columns;
            sediment.rows = Rows;
            sediment.support = supportObject.GetComponent<MeshCollider>();
            sediment.support.sharedMesh = surface;

            detail.sediment = sediment;
            BindSurfaceMaterial(detail);
            detail.name = "Seabed fine sand - local interaction mesh";
            detail.width = detail.length = 1.5f;
            detail.columns = detail.rows = 180;
            detail.collisionColumns = detail.collisionRows = 90;
            detail.visualTemplate = detail.collisionTemplate = null;
            detail.GetComponent<MeshFilter>().sharedMesh = null;
            detail.GetComponent<MeshRenderer>().enabled = false;
            detail.SurfaceCollider.sharedMesh = null;
            detail.SurfaceCollider.enabled = false;
            terrain.GetComponent<MeshRenderer>().enabled = false;
            bench.sand.GetComponent<MeshRenderer>().enabled = false;
            bench.support.GetComponent<MeshRenderer>().enabled = false;

            EditorSceneManager.MarkSceneDirty(scene);
            EditorSceneManager.SaveScene(scene);
            AssetDatabase.SaveAssets();
        }

        [MenuItem("Tools/Underwater/Research/44 Refresh Seabed Sand Relief")]
        public static void RefreshRelief()
        {
            var scene = SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open the editable survey scene in Edit Mode first.");
            var task = Object.FindObjectsOfType<UnderwaterGraspTask>().Single(t => t.arm.SeabedArea);
            var bench = task.GetComponentInChildren<UnderwaterGraspBench>();
            var detail = bench.deformable;
            var sediment = detail.sediment;
            if (!sediment || !sediment.bedMesh || !sediment.support)
                throw new InvalidOperationException("Apply the full seabed sand setup before refreshing its relief.");
            var terrain = GroundTransform(scene);
            SetRelief(sediment.bedMesh, GroundMesh(terrain), terrain.InverseTransformPoint(detail.transform.position), bench.sandDepth);
            BindSurfaceMaterial(detail);
            AlignBuriedSupport(bench.support, terrain.GetComponent<MeshCollider>());
            sediment.support.sharedMesh = null;
            sediment.support.sharedMesh = sediment.bedMesh;
            EditorUtility.SetDirty(sediment.bedMesh);
            AssetDatabase.SaveAssets();
        }

        public static void RefreshMaterial()
        {
            var scene = SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open the editable survey scene in Edit Mode first.");
            var task = Object.FindObjectsOfType<UnderwaterGraspTask>().Single(t => t.arm.SeabedArea);
            BindSurfaceMaterial(task.GetComponentInChildren<UnderwaterGraspBench>().deformable);
        }

        static void BindSurfaceMaterial(UnderwaterDeformableSand detail)
        {
            var material = AssetDatabase.LoadAssetAtPath<Material>(MaterialPath);
            var coverRenderer = detail && detail.sediment ? detail.sediment.GetComponent<MeshRenderer>() : null;
            var detailRenderer = detail ? detail.GetComponent<MeshRenderer>() : null;
            if (!material || !coverRenderer || !detailRenderer)
                throw new InvalidOperationException("The Seabed material and both sand renderers must be present.");
            if (coverRenderer.sharedMaterial == material && detailRenderer.sharedMaterial == material) return;
            Undo.RecordObjects(new Object[] { coverRenderer, detailRenderer }, "Update the Seabed sand texture");
            coverRenderer.sharedMaterial = material;
            detailRenderer.sharedMaterial = material;
            EditorSceneManager.MarkSceneDirty(detail.gameObject.scene);
        }

        static void AlignBuriedSupport(Collider support, MeshCollider substrate)
        {
            if (!support || !substrate)
                throw new InvalidOperationException("Both the Seabed support and original substrate are required.");
            Vector3 centre = support.bounds.center;
            Vector3 origin = new Vector3(centre.x, substrate.bounds.max.y + 1, centre.z);
            if (!substrate.Raycast(new Ray(origin, Vector3.down), out var rock, substrate.bounds.size.y + 2))
                throw new InvalidOperationException("The Seabed grasp area is outside the solid substrate.");
            // The old small tray had a hard board much higher than the surrounding
            // seabed. Place that board below the sediment at the actual hard layer.
            float displacement = rock.point.y + .012f - support.bounds.max.y;
            if (Mathf.Abs(displacement) < .0005f) return;
            Undo.RecordObject(support.transform, "Align hidden Seabed support with the natural substrate");
            support.transform.position += Vector3.up * displacement;
        }

        static Transform GroundTransform(Scene scene) =>
            scene.GetRootGameObjects().Single(g => g.name == "Sand Terrain - Teleportation Area").transform;

        static Mesh GroundMesh(Transform terrain)
        {
            var mesh = terrain.GetComponent<MeshFilter>().sharedMesh;
            if (!mesh || mesh.vertexCount != (Columns + 1) * (Rows + 1) ||
                mesh.bounds.size.x != 50 || mesh.bounds.size.z != 80)
                throw new InvalidOperationException("The survey terrain no longer matches the regular 50 m by 80 m base mesh.");
            return mesh;
        }

        static void SetRelief(Mesh surface, Mesh substrate, Vector3 station, float sandDepth)
        {
            Vector3[] points = substrate.vertices;
            for (int i = 0; i < points.Length; i++)
            {
                Vector3 p = points[i];
                float distance = new Vector2(p.x - station.x, p.z - station.z).magnitude;
                float stationBlend = 1f - Mathf.SmoothStep(0f, 1f, (distance - 1f) / 3.5f);
                float siltMounds = (Mathf.PerlinNoise(p.x * .24f + 18.2f, p.z * .33f + 29.7f) - .5f) * .09f;
                float rippleFade = .4f + .6f * Mathf.PerlinNoise(p.x * .35f + 8.7f, p.z * .26f + 31.5f);
                float ripple = .016f * rippleFade * Mathf.Sin(p.z * 3.25f + p.x * 1.2f + 1.8f * Mathf.Sin(p.x * .6f));

                // Deposited dune shoulders and curved current ripples follow the original relief.
                // Fade the larger features out near the calibrated manipulator work area and edges.
                float fieldBlend = Mathf.SmoothStep(0f, 1f, (distance - 3f) / 3.5f);
                float edgeBlend = Mathf.SmoothStep(0f, 1f, Mathf.Min(25f - Mathf.Abs(p.x), 40f - Mathf.Abs(p.z)) / 2f);
                float bankNoise = Mathf.PerlinNoise(p.x * .107f + 11.6f, p.z * .086f + 3.7f);
                float banks = .14f * Mathf.SmoothStep(0f, 1f, (bankNoise - .26f) / .55f);
                float currentPhase = p.x * .38f + p.z * 1.27f +
                    2.4f * Mathf.PerlinNoise(p.x * .09f + 21f, p.z * .08f + 8f);
                float rippleCrests = .08f * Mathf.Pow(.5f + .5f * Mathf.Sin(currentPhase), 1.7f) * rippleFade;
                points[i].y += Mathf.Lerp(sandDepth, .271f, stationBlend) + siltMounds + ripple +
                    fieldBlend * edgeBlend * (banks + rippleCrests);
            }
            surface.vertices = points;
            surface.RecalculateNormals();
            surface.RecalculateTangents();
            surface.RecalculateBounds();
        }
    }
}
