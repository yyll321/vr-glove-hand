using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public static class UnderwaterBedrockReefUpgrade
    {
        const string RootName = "Layered bedrock reefs";
        const string Folder = "Assets/Underwater/RadarSurvey";
        const int Segments = 36;

        [MenuItem("Tools/Underwater/Research/47 Apply Layered Bedrock Reefs")]
        public static void Apply()
        {
            var scene = SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open the editable survey scene in Edit Mode.");

            var sediment = Object.FindObjectOfType<UnderwaterSeabedSediment>();
            var limestone = AssetDatabase.LoadAssetAtPath<Material>("Assets/Underwater/Materials/ReefLimestone.mat");
            var weathered = AssetDatabase.LoadAssetAtPath<Material>(Folder + "/ReefTone1.mat");
            if (!sediment || !limestone || !weathered)
                throw new InvalidOperationException("The seabed and both rock materials are required.");

            var root = GameObject.Find(RootName);
            if (!root)
            {
                root = new GameObject(RootName);
                Undo.RegisterCreatedObjectUndo(root, "Place the three approved bedrock formations");
            }
            CreateFormation(root.transform, sediment, "East ledge", new Vector2(70f, .4f),
                new Vector3(6.65f, 3.25f, 4.5f), 8, 47, true, limestone);
            CreateFormation(root.transform, sediment, "West tilted block", new Vector2(55.62f, .25f),
                new Vector3(2.86f, 1.21f, 2.13f), -24, 112, false, weathered);
            CreateFormation(root.transform, sediment, "West buried slab", new Vector2(57.35f, 3.27f),
                new Vector3(2.13f, .86f, 1.62f), 24, 193, false, limestone);
            Validate(root.transform);
            EditorSceneManager.MarkSceneDirty(scene);
            AssetDatabase.SaveAssets();
        }

        static void CreateFormation(Transform root, UnderwaterSeabedSediment sediment, string name, Vector2 location,
            Vector3 dimensions, float yaw, int seed, bool ledge, Material material)
        {
            string path = Folder + "/Bedrock" + name.Replace(" ", "") + ".asset";
            var mesh = AssetDatabase.LoadAssetAtPath<Mesh>(path);
            var generated = CreateMesh(name, dimensions, seed, ledge);
            if (!mesh)
            {
                mesh = generated;
                AssetDatabase.CreateAsset(mesh, path);
            }
            else
            {
                EditorUtility.CopySerialized(generated, mesh);
                EditorUtility.SetDirty(mesh);
                Object.DestroyImmediate(generated);
            }
            var site = new Vector3(location.x, 0, location.y);
            site.y = sediment.RestHeightAt(site);
            var existing = root.Find(name);
            var go = existing ? existing.gameObject : new GameObject(name, typeof(MeshFilter), typeof(MeshRenderer), typeof(MeshCollider)) { layer = 8 };
            go.transform.SetParent(root, false);
            go.transform.SetPositionAndRotation(site, Quaternion.Euler(0, yaw, 0));
            go.GetComponent<MeshFilter>().sharedMesh = mesh;
            go.GetComponent<MeshRenderer>().sharedMaterial = material;
            var collider = go.GetComponent<MeshCollider>();
            collider.sharedMesh = null;
            collider.sharedMesh = mesh;
        }

        static Mesh CreateMesh(string name, Vector3 dimensions, int seed, bool ledge)
        {
            // Each change in radius describes an eroded band or the lip of a bed.
            var heights = new[] { -.18f, -.08f, .02f, .13f, .19f, .22f, .31f, .40f, .43f, .56f, .65f, .69f, .75f, .83f, .87f, .95f, 1f };
            var profile = ledge
                ? new[] { .84f, .92f, .95f, .92f, .93f, .84f, .80f, .77f, .80f, .74f, .77f, .74f, .79f, .98f, 1f, .95f, .75f }
                : new[] { .90f, .96f, .97f, .95f, 1f, .96f, .93f, .95f, .92f, .81f, .83f, .79f, .76f, .73f, .70f, .62f, .51f };
            var points = new List<Vector3>((Segments + 1) * heights.Length + 2);
            var uv = new List<Vector2>(points.Capacity);
            var triangles = new List<int>();
            for (int ring = 0; ring < heights.Length; ring++)
            {
                float t = heights[ring];
                for (int slice = 0; slice <= Segments; slice++)
                {
                    float angle = (slice % Segments) * (2 * Mathf.PI / Segments);
                    float rx = Mathf.Cos(angle), rz = Mathf.Sin(angle);
                    float outcrop = 1 + .088f * Mathf.Sin(angle * 3 + seed) +
                        .062f * Mathf.Cos(angle * 5 + seed * .21f) + .035f * Mathf.Sin(angle * 11 + 1.7f);
                    float weathering = 1 + .19f * (Mathf.PerlinNoise(seed * .07f + rx * 1.8f + t * 2.9f, rz * 1.4f + 4) - .5f);
                    float fault = Mathf.Pow(.5f + .5f * Mathf.Cos(angle * 9 + seed * .31f + .6f * t), 7);
                    float radius = profile[ring] * outcrop * weathering * (1 - .09f * fault);
                    if (ledge)
                    {
                        // The corridor-facing section is undercut. Its far face and
                        // lower buttress are broader where the bedrock enters the sand.
                        float supportedSide = Mathf.Clamp01(.47f + .58f * rx - .22f * rz);
                        float skirt = Mathf.Pow(1 - Mathf.Clamp01(t), 2);
                        radius += supportedSide * .30f * skirt;
                    }
                    float shift = ledge ? -.48f * Mathf.SmoothStep(0, 1, (t - .66f) / .21f) : dimensions.x * .12f * t;
                    float x = shift + dimensions.x * .5f * Mathf.Sign(rx) * Mathf.Pow(Mathf.Abs(rx), .63f) * radius;
                    float z = dimensions.z * .5f * Mathf.Sign(rz) * Mathf.Pow(Mathf.Abs(rz), .72f) * radius;
                    float slant = (ledge ? .07f : .17f) * x + .035f * z;
                    float relief = dimensions.y * .032f * Mathf.Sin(angle * 4 + seed * .12f + t) +
                        dimensions.y * .013f * Mathf.Sin(angle * 13 - t * 2);
                    points.Add(new Vector3(x, dimensions.y * t + slant + relief, z));
                    uv.Add(new Vector2(slice / (float)Segments * dimensions.x * 1.65f, (t + .18f) * dimensions.y * .82f));
                    if (ring == 0 || slice == Segments) continue;
                    int a = (ring - 1) * (Segments + 1) + slice;
                    int b = a + 1, c = a + Segments + 1, d = c + 1;
                    triangles.Add(a); triangles.Add(c); triangles.Add(b);
                    triangles.Add(b); triangles.Add(c); triangles.Add(d);
                }
            }

            int top = points.Count, bottom = top + 1;
            points.Add(new Vector3(ledge ? -.5f : .1f, dimensions.y * .996f, -.06f));
            points.Add(new Vector3(0, -dimensions.y * .20f, 0));
            uv.Add(new Vector2(dimensions.x * .25f, dimensions.y)); uv.Add(Vector2.zero);
            int last = (heights.Length - 1) * (Segments + 1);
            for (int i = 0; i < Segments; i++)
            {
                triangles.Add(top); triangles.Add(last + i + 1); triangles.Add(last + i);
                triangles.Add(bottom); triangles.Add(i); triangles.Add(i + 1);
            }
            var mesh = new Mesh { name = name };
            mesh.SetVertices(points);
            mesh.SetTriangles(triangles, 0);
            mesh.SetUVs(0, uv);
            mesh.RecalculateNormals();
            mesh.RecalculateTangents();
            mesh.RecalculateBounds();
            return mesh;
        }

        static void Validate(Transform root)
        {
            if (root.childCount != 3) throw new InvalidOperationException("Exactly three approved rock formations are required.");
            foreach (Transform rock in root)
            {
                var bounds = rock.GetComponent<MeshRenderer>().bounds;
                if (rock.position.x < 62 && bounds.max.x > 59.5f || rock.position.x > 62 && bounds.min.x < 65.5f)
                    throw new InvalidOperationException(rock.name + " enters the reserved six metre sandy corridor.");
                if (!rock.GetComponent<MeshCollider>().sharedMesh)
                    throw new InvalidOperationException(rock.name + " has no collision mesh.");
            }
        }

        public static void Capture()
        {
            var root = GameObject.Find(RootName);
            if (!root) throw new InvalidOperationException("The approved bedrock forms must be placed first.");
            Validate(root.transform);
            Directory.CreateDirectory("Logs/SeabedDesign");
            var go = new GameObject("Temporary reef overview camera") { hideFlags = HideFlags.HideAndDontSave };
            var camera = go.AddComponent<Camera>();
            camera.enabled = false;
            camera.fieldOfView = 76;
            camera.farClipPlane = 60;
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(.045f, .21f, .26f);
            var data = camera.GetUniversalAdditionalCameraData();
            data.allowXRRendering = false;
            var previous = RenderTexture.active;
            var target = RenderTexture.GetTemporary(1280, 720, 24, RenderTextureFormat.ARGB32);
            var pixels = new Texture2D(1280, 720, TextureFormat.RGB24, false);
            try
            {
                Shot(new Vector3(62.65f, 2.7f, -9.65f), new Vector3(62.8f, 1.22f, 1.6f), "bedrock-in-unity.png");
                Shot(new Vector3(64.9f, 2.65f, -2.25f), new Vector3(69.25f, 1.92f, .25f), "bedrock-east-ledge.png");
                Shot(new Vector3(61.8f, 1.25f, -6.5f), new Vector3(62.85f, .28f, -4.66f), "seabed-sand-detail.png");
                Shot(new Vector3(67.4f, 2.7f, -11.3f), new Vector3(67.45f, .88f, -6.5f), "inspection-pipelines.png");

                void Shot(Vector3 position, Vector3 lookAt, string file)
                {
                    go.transform.position = position;
                    go.transform.LookAt(lookAt);
                    RenderPipeline.SubmitRenderRequest(camera, new UniversalRenderPipeline.SingleCameraRequest { destination = target });
                    RenderTexture.active = target;
                    pixels.ReadPixels(new Rect(0, 0, 1280, 720), 0, 0);
                    pixels.Apply();
                    File.WriteAllBytes("Logs/SeabedDesign/" + file, pixels.EncodeToPNG());
                }
            }
            finally
            {
                RenderTexture.active = previous;
                RenderTexture.ReleaseTemporary(target);
                Object.DestroyImmediate(pixels);
                Object.DestroyImmediate(go);
            }
        }
    }
}
