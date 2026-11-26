using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline.Editor
{
    public static class UnderwaterSubseaValveUpgrade
    {
        const string RootName = "Seabed inspection pipeline and gate valve";
        const string AssetFolder = "Assets/Underwater/RadarSurvey/";
        const string MaterialFolder = "Assets/Underwater/Materials/";
        const string WheelPath = AssetFolder + "SubseaValveWheel.asset";
        const float RimScale = .58f;

        sealed class Run
        {
            public readonly string name;
            public readonly float diameter;
            public readonly Vector2 wheel;
            public readonly Vector2 bearing;
            public readonly Vector2[] bends;

            public Run(string name, float diameter, Vector2 wheel, Vector2 bearing, params Vector2[] bends)
            {
                this.name = name;
                this.diameter = diameter;
                this.wheel = wheel;
                this.bearing = bearing;
                this.bends = bends;
            }
        }

        static readonly Run[] Pipeline =
        {
            new Run("Longitudinal Line", .104f, new Vector2(66.42f, -6.24f), Vector2.up,
                new Vector2(65.65f, -9.72f), new Vector2(65.65f, -8.22f), new Vector2(66.42f, -7.68f),
                new Vector2(66.42f, -5.09f), new Vector2(65.81f, -4.53f), new Vector2(65.81f, -3.19f)),
            new Run("Transverse Line", .087f, new Vector2(67.55f, -9.22f), Vector2.right,
                new Vector2(66.93f, -9.75f), new Vector2(66.93f, -9.22f), new Vector2(68.77f, -9.22f),
                new Vector2(69.18f, -8.8f), new Vector2(69.18f, -7.65f)),
            new Run("Diagonal Line", .080f, new Vector2(67.92f, -3.63f), new Vector2(1f, .64f),
                new Vector2(67.11f, -5.04f), new Vector2(67.11f, -4.15f), new Vector2(68.98f, -2.95f),
                new Vector2(69.55f, -3.43f), new Vector2(69.55f, -4.24f)),
        };

        [MenuItem("Tools/Underwater/Research/46 Add Seabed Handwheel")]
        public static void Apply()
        {
            var scene = SceneManager.GetActiveScene();
            if (EditorApplication.isPlayingOrWillChangePlaymode || scene.path != UnderwaterRadarSurveyTools.ScenePath)
                throw new InvalidOperationException("Open the editable survey scene in Edit Mode before adding the pipeline.");
            var old = scene.GetRootGameObjects().SingleOrDefault(root => root.name == RootName);
            if (old && HasCurrentLayout(old.transform))
                return;
            if (old && (old.transform.childCount != 2 ||
                        !old.transform.Find("Bent steel inspection line") ||
                        !old.transform.Find("Rising-stem gate valve")?.GetComponent<UnderwaterSubseaValve>()))
                throw new InvalidOperationException("The previous pipeline group has unexpected edits. Preserve it under a different name before replacing the generated group.");

            var terrain = Object.FindObjectOfType<UnderwaterSeabedSediment>();
            var motor = Object.FindObjectOfType<UnderwaterMotor>();
            var fluid = GameObject.Find("Seabed Fluid Volume")?.GetComponent<UnderwaterFluidVolume>();
            var steel = AssetDatabase.LoadAssetAtPath<Material>(MaterialFolder + "LadderSteel.mat");
            var polished = AssetDatabase.LoadAssetAtPath<Material>(MaterialFolder + "BrushedMetal.mat");
            if (!terrain || !motor || !fluid || !steel || !polished)
                throw new InvalidOperationException("The survey sediment, fluid volume, controller or shared metal materials are missing.");
            foreach (var route in Pipeline)
                if (route.bends.Any(p => !terrain.Contains(new Vector3(p.x, 0, p.y))))
                    throw new InvalidOperationException(route.name + " falls outside the survey sediment.");
            var pipeMetal = Finish("SubseaCharcoalSteel", steel, new Color(.17f, .19f, .17f), .23f);
            var wheelPaint = Finish("SubseaOxidisedIron", steel, new Color(.30f, .17f, .105f), .27f);

            var rimMesh = AssetDatabase.LoadAssetAtPath<Mesh>(WheelPath);
            if (!rimMesh)
            {
                rimMesh = BuildRim();
                AssetDatabase.CreateAsset(rimMesh, WheelPath);
            }

            var obsolete = old ? new HashSet<Collider>(old.GetComponentsInChildren<Collider>(true)) : new HashSet<Collider>();
            var obstacles = new List<Collider>();
            Undo.IncrementCurrentGroup();
            int undoGroup = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("Install thin Seabed valve lines");
            try
            {
                var root = new GameObject(RootName);
                Undo.RegisterCreatedObjectUndo(root, "Install thin Seabed valve lines");
                root.transform.position = new Vector3(65.5f, 0, -7f);
                foreach (var route in Pipeline)
                    AddRun(root.transform, terrain, motor, route, rimMesh, pipeMetal, polished, wheelPaint, obstacles);
                Undo.RecordObject(fluid, "Register pipeline flow obstacles");
                fluid.obstacles = (fluid.obstacles ?? Array.Empty<Collider>())
                    .Where(collider => collider && !obsolete.Contains(collider)).Concat(obstacles).Distinct().ToArray();
                EditorUtility.SetDirty(fluid);
                if (old)
                    Undo.DestroyObjectImmediate(old);
                AssetDatabase.SaveAssets();
                EditorSceneManager.MarkSceneDirty(scene);
                Undo.CollapseUndoOperations(undoGroup);
            }
            catch
            {
                Undo.RevertAllDownToGroup(undoGroup);
                throw;
            }
        }

        static bool HasCurrentLayout(Transform root) =>
            root.childCount == Pipeline.Length && Pipeline.All(route =>
            {
                var part = root.Find(route.name);
                return part && part.GetComponent<MeshCollider>() && part.GetComponentInChildren<UnderwaterSubseaValve>();
            });

        static Material Finish(string name, Material source, Color color, float smoothness)
        {
            string path = AssetFolder + name + ".mat";
            var finish = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (finish) return finish;
            finish = new Material(source) { name = name };
            finish.SetColor("_BaseColor", color);
            finish.SetFloat("_Smoothness", smoothness);
            finish.SetFloat("_Metallic", .55f);
            AssetDatabase.CreateAsset(finish, path);
            return finish;
        }

        static void AddRun(Transform root, UnderwaterSeabedSediment terrain, UnderwaterMotor motor,
            Run route, Mesh rim, Material metal, Material bolts, Material wheelPaint, List<Collider> obstacles)
        {
            string path = AssetFolder + "Subsea" + route.name.Replace(" ", "") + ".asset";
            var mesh = AssetDatabase.LoadAssetAtPath<Mesh>(path);
            if (!mesh)
            {
                var points = RoundCorners(route.bends).Select(point => SeatOnBed(terrain, point, route.diameter) - root.position).ToArray();
                mesh = BuildPipe(route.name, points, route.diameter * .5f);
                AssetDatabase.CreateAsset(mesh, path);
            }
            var pipe = MeshPart(root, route.name, mesh, metal);
            pipe.gameObject.layer = 8;
            var solidPipe = pipe.gameObject.AddComponent<MeshCollider>();
            solidPipe.sharedMesh = mesh;
            obstacles.Add(solidPipe);

            // Low footing and capped flanges keep the exposed tubes seated on the sand.
            for (int end = 0; end < 2; end++)
            {
                int point = end == 0 ? 0 : route.bends.Length - 1;
                int neighbour = end == 0 ? 1 : point - 1;
                Vector3 join = SeatOnBed(terrain, route.bends[point], route.diameter) - root.position;
                Vector3 direction = SeatOnBed(terrain, route.bends[neighbour], route.diameter) - root.position - join;
                Cylinder(pipe, "Blind end flange", join, direction.normalized, route.diameter * 1.55f, .032f, metal);
                Stand(pipe, terrain, SeatOnBed(terrain, Vector2.Lerp(route.bends[point], route.bends[neighbour], .32f), route.diameter), metal);
            }

            var valve = new GameObject("Rising-stem gate valve").transform;
            valve.SetParent(pipe, false);
            valve.position = SeatOnBed(terrain, route.wheel, route.diameter);
            valve.rotation = Quaternion.LookRotation(new Vector3(route.bearing.x, 0, route.bearing.y), Vector3.up);
            var body = Cylinder(valve, "Cast gate valve body", Vector3.zero, Vector3.forward, .185f, .226f, metal, true);
            obstacles.Add(body.GetComponent<Collider>());
            Cylinder(valve, "Bolted bonnet", Vector3.up * .101f, Vector3.up, .142f, .082f, metal);
            Cylinder(valve, "Bonnet gasket lip", Vector3.up * .073f, Vector3.up, .164f, .018f, metal);
            Cylinder(valve, "Stem sleeve", Vector3.up * .181f, Vector3.up, .061f, .12f, metal);
            for (int side = -1; side <= 1; side += 2)
            {
                var face = Vector3.forward * (.128f * side);
                Cylinder(valve, "Flange bolting ring", face, Vector3.forward, .205f, .032f, metal);
                for (int bolt = 0; bolt < 6; bolt++)
                {
                    float a = bolt * Mathf.PI / 3;
                    var centre = face + new Vector3(Mathf.Cos(a) * .081f, Mathf.Sin(a) * .081f, .019f * side);
                    Cylinder(valve, "Flange bolt", centre, Vector3.forward, .023f, .015f, bolts);
                }
            }

            var handwheel = MeshPart(valve, "Turnable handwheel", rim, wheelPaint);
            handwheel.localPosition = Vector3.up * .248f;
            handwheel.localScale = Vector3.one * RimScale;
            Cylinder(handwheel, "Keyed handwheel hub", Vector3.zero, Vector3.up, .113f, .061f, metal);
            for (int spoke = 0; spoke < 3; spoke++)
            {
                float a = spoke * 2 * Mathf.PI / 3;
                var ray = new Vector3(Mathf.Cos(a), 0, Mathf.Sin(a));
                Cylinder(handwheel, "Cast spoke", ray * .124f, ray, .032f, .174f, wheelPaint);
            }
            var stem = Cylinder(valve, "Moving polished stem", Vector3.up * .22f, Vector3.up, .026f, .125f, bolts);
            valve.gameObject.AddComponent<UnderwaterSubseaValve>().Configure(motor, handwheel, stem, .22f * RimScale, .063f);
        }

        static Vector3 SeatOnBed(UnderwaterSeabedSediment terrain, Vector2 point, float diameter)
        {
            var position = new Vector3(point.x, 0, point.y);
            position.y = terrain.RestHeightAt(position) + diameter * .5f + .038f;
            return position;
        }

        static void Stand(Transform pipe, UnderwaterSeabedSediment terrain, Vector3 attach, Material material)
        {
            var foot = GameObject.CreatePrimitive(PrimitiveType.Cube);
            foot.name = "Low seabed saddle";
            Object.DestroyImmediate(foot.GetComponent<Collider>());
            foot.transform.SetParent(pipe, false);
            float ground = terrain.RestHeightAt(attach);
            foot.transform.position = new Vector3(attach.x, (ground + attach.y) * .5f, attach.z);
            foot.transform.localScale = new Vector3(.18f, attach.y - ground + .015f, .112f);
            foot.GetComponent<MeshRenderer>().sharedMaterial = material;
        }

        static IEnumerable<Vector2> RoundCorners(Vector2[] bends)
        {
            var path = new List<Vector2> { bends[0] };
            for (int i = 1; i < bends.Length - 1; i++)
            {
                Vector2 corner = bends[i];
                Vector2 entry = bends[i - 1] - corner, exit = bends[i + 1] - corner;
                float rounding = Mathf.Min(.24f, Mathf.Min(entry.magnitude, exit.magnitude) * .39f);
                Vector2 from = corner + entry.normalized * rounding, to = corner + exit.normalized * rounding;
                AppendLine(path, from);
                for (int slice = 1; slice <= 6; slice++)
                {
                    float t = slice / 6f;
                    path.Add(Vector2.Lerp(Vector2.Lerp(from, corner, t), Vector2.Lerp(corner, to, t), t));
                }
            }
            AppendLine(path, bends[bends.Length - 1]);
            return path;
        }

        static void AppendLine(List<Vector2> points, Vector2 end)
        {
            Vector2 start = points[points.Count - 1];
            int pieces = Mathf.CeilToInt(Vector2.Distance(start, end) / .22f);
            for (int piece = 1; piece <= pieces; piece++)
                points.Add(Vector2.Lerp(start, end, (float)piece / pieces));
        }

        static Mesh BuildPipe(string name, Vector3[] path, float radius)
        {
            const int sides = 12, ringSize = sides + 1;
            var vertices = new Vector3[path.Length * ringSize];
            var normals = new Vector3[vertices.Length];
            var uv = new Vector2[vertices.Length];
            var indices = new int[(path.Length - 1) * sides * 6 + (sides - 2) * 6];
            int next = 0;
            float distance = 0;
            for (int ring = 0; ring < path.Length; ring++)
            {
                if (ring > 0) distance += Vector3.Distance(path[ring - 1], path[ring]);
                Vector3 tangent = (path[Mathf.Min(ring + 1, path.Length - 1)] - path[Mathf.Max(0, ring - 1)]).normalized;
                Vector3 right = Vector3.Cross(Vector3.up, tangent).normalized;
                Vector3 up = Vector3.Cross(tangent, right).normalized;
                for (int side = 0; side <= sides; side++)
                {
                    float angle = side * Mathf.PI * 2 / sides;
                    int at = ring * ringSize + side;
                    Vector3 normal = right * Mathf.Cos(angle) + up * Mathf.Sin(angle);
                    vertices[at] = path[ring] + normal * radius;
                    normals[at] = normal;
                    uv[at] = new Vector2(distance, (float)side / sides);
                    if (ring == path.Length - 1 || side == sides) continue;
                    int adjacent = at + ringSize;
                    indices[next++] = at;
                    indices[next++] = at + 1;
                    indices[next++] = adjacent;
                    indices[next++] = at + 1;
                    indices[next++] = adjacent + 1;
                    indices[next++] = adjacent;
                }
            }
            int last = (path.Length - 1) * ringSize;
            for (int side = 1; side < sides - 1; side++)
            {
                indices[next++] = 0; indices[next++] = side + 1; indices[next++] = side;
                indices[next++] = last; indices[next++] = last + side; indices[next++] = last + side + 1;
            }
            var mesh = new Mesh { name = name, vertices = vertices, normals = normals, uv = uv, triangles = indices };
            mesh.RecalculateBounds();
            return mesh;
        }

        static Transform MeshPart(Transform parent, string name, Mesh mesh, Material material)
        {
            var part = new GameObject(name, typeof(MeshFilter), typeof(MeshRenderer));
            part.transform.SetParent(parent, false);
            part.GetComponent<MeshFilter>().sharedMesh = mesh;
            part.GetComponent<MeshRenderer>().sharedMaterial = material;
            return part.transform;
        }

        static Transform Cylinder(Transform parent, string name, Vector3 position, Vector3 axis,
            float diameter, float length, Material material, bool solid = false)
        {
            var part = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
            part.name = name;
            part.transform.SetParent(parent, false);
            part.transform.localPosition = position;
            part.transform.localRotation = Quaternion.FromToRotation(Vector3.up, axis);
            part.transform.localScale = new Vector3(diameter, length * .5f, diameter);
            part.GetComponent<MeshRenderer>().sharedMaterial = material;
            if (solid)
                part.layer = 8;
            else
                Object.DestroyImmediate(part.GetComponent<Collider>());
            return part.transform;
        }

        static Mesh BuildRim()
        {
            const int steps = 40, sides = 10;
            const float radius = .22f, tube = .022f;
            var vertices = new Vector3[(steps + 1) * (sides + 1)];
            var normals = new Vector3[vertices.Length];
            var uv = new Vector2[vertices.Length];
            var indices = new int[steps * sides * 6];
            int next = 0;
            for (int i = 0; i <= steps; i++)
            {
                float a = i * 2 * Mathf.PI / steps;
                var outward = new Vector3(Mathf.Cos(a), 0, Mathf.Sin(a));
                for (int j = 0; j <= sides; j++)
                {
                    float b = j * 2 * Mathf.PI / sides;
                    int at = i * (sides + 1) + j;
                    normals[at] = outward * Mathf.Cos(b) + Vector3.up * Mathf.Sin(b);
                    vertices[at] = outward * radius + normals[at] * tube;
                    uv[at] = new Vector2((float)i / steps, (float)j / sides);
                    if (i == steps || j == sides) continue;
                    int adjacent = at + sides + 1;
                    indices[next++] = at;
                    indices[next++] = at + 1;
                    indices[next++] = adjacent;
                    indices[next++] = at + 1;
                    indices[next++] = adjacent + 1;
                    indices[next++] = adjacent;
                }
            }
            var mesh = new Mesh { name = "Subsea valve cast handwheel", vertices = vertices, normals = normals, uv = uv, triangles = indices };
            mesh.RecalculateBounds();
            mesh.RecalculateTangents();
            return mesh;
        }

        [MenuItem("Tools/Underwater/Research/47 Check Seabed Handwheel")]
        public static void Validate()
        {
            var root = SceneManager.GetActiveScene().GetRootGameObjects().SingleOrDefault(group => group.name == RootName);
            var wheels = AssetDatabase.LoadAssetAtPath<Mesh>(WheelPath);
            var fluid = GameObject.Find("Seabed Fluid Volume")?.GetComponent<UnderwaterFluidVolume>();
            if (!root || !HasCurrentLayout(root.transform) || !wheels || wheels.vertexCount != 451 || !fluid)
                throw new InvalidOperationException("The three pipeline assemblies have not installed correctly.");
            foreach (var route in Pipeline)
            {
                var run = root.transform.Find(route.name);
                var pipe = run.GetComponent<MeshCollider>();
                var valve = run.GetComponentInChildren<UnderwaterSubseaValve>();
                Vector3 expected = new Vector3(route.bearing.x, 0, route.bearing.y).normalized;
                var wheel = valve.Wheel;
                var wheelMesh = wheel ? wheel.GetComponent<MeshFilter>() : null;
                var body = valve.GetComponentInChildren<CapsuleCollider>();
                if (!pipe.sharedMesh || pipe.bounds.min.x < 65.4f || !wheelMesh || wheelMesh.sharedMesh != wheels ||
                    Mathf.Abs(wheel.lossyScale.x * wheels.bounds.size.x - .281f) > .004f ||
                    Vector3.Dot(valve.transform.forward, expected) < .999f ||
                    !body || !fluid.obstacles.Contains(pipe) || !fluid.obstacles.Contains(body))
                    throw new InvalidOperationException(route.name + " has a missing or incorrectly seated valve.");
            }

            var test = new GameObject("Temporary valve motion check") { hideFlags = HideFlags.HideAndDontSave };
            try
            {
                var handwheel = new GameObject("Wheel pose").transform;
                var stem = new GameObject("Stem pose").transform;
                handwheel.SetParent(test.transform, false);
                stem.SetParent(test.transform, false);
                var control = test.AddComponent<UnderwaterSubseaValve>();
                control.Configure(null, handwheel, stem, .22f * RimScale, .063f);
                float start = stem.localPosition.y;
                control.Turn(90);
                if (Mathf.Abs(control.OpeningFraction - .625f) > .0001f ||
                    Quaternion.Angle(handwheel.localRotation, Quaternion.Euler(0, -90, 0)) > .01f ||
                    !Mathf.Approximately(stem.localPosition.y, start + .007875f))
                    throw new InvalidOperationException("The handwheel and stem did not move together.");
                control.Turn(900);
                if (!Mathf.Approximately(control.OpeningFraction, 1)) throw new InvalidOperationException("The open mechanical stop failed.");
                control.Turn(-900);
                if (!Mathf.Approximately(control.OpeningFraction, 0)) throw new InvalidOperationException("The shut mechanical stop failed.");
                control.Turn(float.NaN);
                if (!Mathf.Approximately(control.OpeningFraction, 0)) throw new InvalidOperationException("Bad tracking must not rotate the valve.");
            }
            finally
            {
                Object.DestroyImmediate(test);
            }
            Directory.CreateDirectory("Logs/SeabedValve");
            File.WriteAllText("Logs/SeabedValve/results.txt",
                "PASS three thin lines with different valve bearings, visible handwheels, six registered pipeline/body colliders, turn, stem travel, open/closed limits and tracking input rejection.");
            Debug.Log("Three Seabed valve geometry and motion checks passed.");
        }
    }
}
