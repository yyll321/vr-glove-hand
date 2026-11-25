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

            var terrain = scene.GetRootGameObjects().Single(g => g.name == "Sand Terrain - Teleportation Area");
            var ground = terrain.GetComponent<MeshFilter>().sharedMesh;
            const int columns = 100, rows = 160;
            if (!ground || ground.vertexCount != (columns + 1) * (rows + 1) ||
                ground.bounds.size.x != 50 || ground.bounds.size.z != 80)
                throw new InvalidOperationException("The survey terrain no longer matches the regular 50 m by 80 m base mesh.");

            var surface = AssetDatabase.LoadAssetAtPath<Mesh>(MeshPath);
            if (!surface)
            {
                surface = Object.Instantiate(ground);
                surface.name = "Seabed Fine Sediment";
                Vector3[] points = surface.vertices;
                Vector3 station = terrain.transform.InverseTransformPoint(detail.transform.position);
                for (int i = 0; i < points.Length; i++)
                {
                    Vector3 p = points[i];
                    float distance = new Vector2(p.x - station.x, p.z - station.z).magnitude;
                    float stationBlend = 1f - Mathf.SmoothStep(0f, 1f, (distance - 1f) / 3.5f);
                    float siltMounds = (Mathf.PerlinNoise(p.x * .24f + 18.2f, p.z * .33f + 29.7f) - .5f) * .09f;
                    float rippleFade = .4f + .6f * Mathf.PerlinNoise(p.x * .35f + 8.7f, p.z * .26f + 31.5f);
                    float ripple = .016f * rippleFade * Mathf.Sin(p.z * 3.25f + p.x * 1.2f + 1.8f * Mathf.Sin(p.x * .6f));
                    points[i].y += Mathf.Lerp(bench.sandDepth, .271f, stationBlend) + siltMounds + ripple;
                }
                surface.vertices = points;
                surface.RecalculateNormals();
                surface.RecalculateTangents();
                surface.RecalculateBounds();
                AssetDatabase.CreateAsset(surface, MeshPath);
            }
            var cover = new GameObject("Seabed fine sand - continuous sediment", typeof(MeshFilter), typeof(MeshRenderer));
            cover.transform.SetParent(terrain.transform, false);
            cover.layer = detail.gameObject.layer;
            cover.GetComponent<MeshFilter>().sharedMesh = surface;
            cover.GetComponent<MeshRenderer>().sharedMaterial = detail.GetComponent<MeshRenderer>().sharedMaterial;
            var supportObject = new GameObject("Seabed soft support", typeof(MeshCollider));
            supportObject.layer = cover.layer;
            supportObject.transform.SetParent(cover.transform, false);
            supportObject.transform.localPosition = Vector3.down * bench.visualSurfaceOffset;
            var sediment = cover.AddComponent<UnderwaterSeabedSediment>();
            sediment.bedMesh = surface;
            sediment.columns = columns;
            sediment.rows = rows;
            sediment.support = supportObject.GetComponent<MeshCollider>();
            sediment.support.sharedMesh = surface;

            detail.sediment = sediment;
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
    }
}
