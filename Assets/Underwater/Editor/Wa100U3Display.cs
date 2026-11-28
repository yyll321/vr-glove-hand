using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object = UnityEngine.Object;

namespace UnderwaterBaseline
{
    sealed class Wa100U3Preview : IDisposable
    {
        const int Layer = 30;
        readonly GameObject root;
        readonly Camera camera;
        readonly Material[] materials;
        readonly Transform[] cubes;
        readonly Transform handRoot, palm;
        internal RenderTexture Image { get; }

        internal Wa100U3Preview(Wa100UdexRealArticulationMapper source, Wa100U2Link link)
        {
            root = new GameObject("U3 grasp display") { hideFlags = HideFlags.DontSave };
            root.transform.position = new Vector3(0, 6, 0);
            try
            {
                handRoot = link.Visual.DisplayRoot;
                palm = link.Visual.DisplayFor(source.GetComponentsInChildren<ArticulationBody>(true)
                    .Single(body => body.name == "base_link").transform);
                handRoot.SetParent(root.transform, false);
                foreach (var renderer in handRoot.GetComponentsInChildren<Renderer>(true)) renderer.gameObject.layer = Layer;

                var shader = Shader.Find("Universal Render Pipeline/Lit");
                materials = new[] { new Material(shader) { color = new Color(0.96f, 0.43f, 0.10f) },
                    new Material(shader) { color = new Color(0.50f, 0.66f, 0.79f) },
                    new Material(shader) { color = new Color(0.25f, 0.31f, 0.35f) } };
                cubes = new[] { Shape(PrimitiveType.Cube, "ABS 35 mm", 0.035f * Vector3.one, materials[0]),
                    Shape(PrimitiveType.Cube, "Steel 37 mm", 0.037f * Vector3.one, materials[1]) };
                Shape(PrimitiveType.Plane, "Support plane", new Vector3(0.048f, 1, 0.054f), materials[2]);

                var cameraObject = new GameObject("U3 preview camera");
                cameraObject.transform.SetParent(root.transform, false);
                camera = cameraObject.AddComponent<Camera>();
                camera.enabled = false;
                camera.cullingMask = 1 << Layer;
                camera.fieldOfView = 44;
                camera.nearClipPlane = 0.01f;
                camera.farClipPlane = 2;
                camera.stereoTargetEye = StereoTargetEyeMask.None;
                camera.clearFlags = CameraClearFlags.SolidColor;
                camera.backgroundColor = new Color(0.075f, 0.095f, 0.12f);
                var cameraData = camera.GetUniversalAdditionalCameraData();
                cameraData.allowXRRendering = false;
                cameraData.renderPostProcessing = false;
                cameraObject.transform.localPosition = new Vector3(0.42f, 0.33f, -0.27f);
                cameraObject.transform.rotation = Quaternion.LookRotation(root.transform.TransformPoint(0, 0.12f, 0.09f) - camera.transform.position);
                var lightObject = new GameObject("U3 preview light");
                lightObject.transform.SetParent(root.transform, false);
                lightObject.transform.localRotation = Quaternion.Euler(44, -35, 0);
                var light = lightObject.AddComponent<Light>();
                light.type = LightType.Directional;
                light.cullingMask = 1 << Layer;
                light.intensity = 1.0f;
                Image = new RenderTexture(900, 520, 24, RenderTextureFormat.ARGB32);
                Image.Create();
            }
            catch { Dispose(); throw; }
        }

        Transform Shape(PrimitiveType type, string name, Vector3 size, Material material)
        {
            var shape = GameObject.CreatePrimitive(type);
            shape.name = name;
            shape.layer = Layer;
            shape.transform.SetParent(root.transform, false);
            shape.transform.localScale = size;
            var collider = shape.GetComponent<Collider>();
            collider.enabled = false;
            Object.Destroy(collider);
            shape.GetComponent<Renderer>().sharedMaterial = material;
            return shape.transform;
        }

        static Vector3 Position(Wa100U3Pose pose) => new Vector3((float)-pose.pos_m[1], (float)pose.pos_m[2], (float)pose.pos_m[0]);
        static Quaternion Orientation(Wa100U3Pose pose) => new Quaternion((float)pose.quat_wxyz[2],
            (float)-pose.quat_wxyz[3], (float)-pose.quat_wxyz[1], (float)pose.quat_wxyz[0]);

        internal void Apply(Wa100U3State world)
        {
            handRoot.rotation = Orientation(world.palm) * Quaternion.Inverse(palm.rotation) * handRoot.rotation;
            handRoot.position += root.transform.TransformPoint(Position(world.palm)) - palm.position;
            for (int index = 0; index < cubes.Length; index++)
                cubes[index].SetLocalPositionAndRotation(Position(world.blocks[index]), Orientation(world.blocks[index]));
        }

        internal void Render() => RenderPipeline.SubmitRenderRequest(camera,
            new UniversalRenderPipeline.SingleCameraRequest { destination = Image });

        internal float PositionError(Wa100U3State world) => cubes.Select((cube, index) =>
                Vector3.Distance(cube.localPosition, Position(world.blocks[index])))
            .Concat(new[] { Vector3.Distance(root.transform.TransformPoint(Position(world.palm)), palm.position) }).Max();

        internal bool DisplayOnly => cubes.All(cube => !cube.GetComponent<Rigidbody>() &&
            cube.GetComponents<Collider>().All(collider => !collider.enabled));

        internal void Capture(string path)
        {
            Render();
            var pixels = new Texture2D(Image.width, Image.height, TextureFormat.RGB24, false);
            var previous = RenderTexture.active;
            try
            {
                RenderTexture.active = Image;
                pixels.ReadPixels(new Rect(0, 0, Image.width, Image.height), 0, 0);
                pixels.Apply();
                File.WriteAllBytes(path, pixels.EncodeToPNG());
            }
            finally { RenderTexture.active = previous; Object.Destroy(pixels); }
        }

        public void Dispose()
        {
            if (root) { root.SetActive(false); Object.Destroy(root); }
            if (materials != null) foreach (var material in materials) Object.Destroy(material);
            if (Image) { Image.Release(); Object.Destroy(Image); }
        }
    }

    sealed class Wa100U3Display : EditorWindow
    {
        internal const int Port = 15003;
        internal const double LiftTargetM = 0.124;
        static readonly string[] Fingers = { "拇指", "食指", "中指", "无名指", "小指" };
        Wa100UdexRealArticulationMapper source;
        Wa100U2Link link;
        Wa100U3Preview preview;
        string status = "等待启动";
        int block;
        double x, z = 0.10;
        double nextRender;

        [MenuItem("Tools/Underwater/U3 Grasp Blocks")]
        static void Open() => GetWindow<Wa100U3Display>("U3 抓取台");

        void OnEnable()
        {
            source = FindObjectOfType<Wa100UdexRealArticulationMapper>();
            EditorApplication.update += Tick;
        }

        void OnDisable() { EditorApplication.update -= Tick; Stop(); }

        void OnGUI()
        {
            using (new EditorGUI.DisabledScope(!Application.isPlaying || link != null))
            {
                source = (Wa100UdexRealArticulationMapper)EditorGUILayout.ObjectField("场景 WA100", source,
                    typeof(Wa100UdexRealArticulationMapper), true);
                using (new EditorGUI.DisabledScope(!source))
                    if (GUILayout.Button("接入 U3")) StartLink();
            }
            var state = link?.Current?.World;
            if (state != null)
            {
                block = GUILayout.Toolbar(block, new[] { "ABS 35 mm", "钢块 37 mm" });
                var pick = state.pick_wrist_m[block];
                using (new EditorGUILayout.HorizontalScope())
                {
                    if (GUILayout.Button("在上方")) { x = pick[0]; z = 0.10; }
                    if (GUILayout.Button("接近或放下")) { x = pick[0]; z = pick[1]; }
                    if (GUILayout.Button("抬升 12 cm")) { x = pick[0]; z = pick[1] + LiftTargetM; }
                }
                for (int i = 0; i < Fingers.Length; i++)
                    EditorGUILayout.LabelField(Fingers[i], $"{state.tip_n[i]:F3} N   {state.point_count[i]} 接触点");
                EditorGUILayout.LabelField("法向力之和", $"{state.normal_sum_n:F3} N，{state.loaded_fingers} 指接触");
                var rect = GUILayoutUtility.GetAspectRect(900f / 520, GUILayout.ExpandWidth(true));
                GUI.DrawTexture(rect, preview.Image, ScaleMode.ScaleToFit);
            }
            if (link != null && GUILayout.Button("退出 U3")) Stop();
            EditorGUILayout.LabelField("状态", status);
        }

        void StartLink()
        {
            try
            {
                link = new Wa100U2Link(source, Port);
                preview = new Wa100U3Preview(source, link);
                x = 0;
                z = 0.10;
                status = "等待完整手套帧";
            }
            catch (Exception error) { Stop(); status = error.Message; }
        }

        void Tick()
        {
            if (link == null) return;
            if (!Application.isPlaying || !link.Available) { Stop(); Repaint(); return; }
            if (EditorApplication.isPaused) return;
            try
            {
                link.SetWristTarget(x, z);
                if (link.Tick())
                {
                    preview.Apply(link.Current.World);
                    if (EditorApplication.timeSinceStartup >= nextRender)
                    {
                        nextRender = EditorApplication.timeSinceStartup + 0.04;
                        preview.Render();
                    }
                }
                status = link.ServerRestarted ? "MuJoCo 已重启，显示保持，请重新接入" :
                    !link.FeedbackFresh ? "等待 MuJoCo 世界帧" : link.Current.HoldReason == "input_timeout" ?
                    "手套超时，腕部停止跟踪" : "MuJoCo 抓取物理在线";
            }
            catch (Exception error) { Stop(); status = error.Message; }
            Repaint();
        }

        void Stop()
        {
            link?.Dispose();
            link = null;
            preview?.Dispose();
            preview = null;
            status = "已退出 U3";
        }
    }
}
