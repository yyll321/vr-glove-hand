using UnityEngine;
using UnityEngine.Rendering;

namespace Shenhao
{
    // Lightweight visual for the example scene. Joint origins and axes are from arm5_urdf.
    public sealed class ShenhaoArmView : MonoBehaviour
    {
        [SerializeField] ShenhaoArmController controller;
        readonly Transform[] joints = new Transform[4];
        readonly Quaternion[] rests = new Quaternion[4];
        Material bodyMaterial, jointMaterial, gripMaterial, floorMaterial;
        Transform leftFinger, rightFinger;
        Camera demoCamera;

        void Start()
        {
            if (controller == null)
                controller = GetComponent<ShenhaoArmController>();
            CreateScene();
        }

        void LateUpdate()
        {
            if (demoCamera != null)
            {
                float sidebar = ShenhaoArmDemo.SidebarFraction;
                var viewport = new Rect(sidebar, 0, 1 - sidebar, 1);
                if (demoCamera.rect != viewport)
                    demoCamera.rect = viewport;
            }
            if (controller == null || controller.FeedbackCount == 0 || leftFinger == null)
                return;
            JointValues position = controller.Latest.Position;
            for (int index = 0; index < joints.Length; index++)
                joints[index].localRotation = rests[index] * Quaternion.AngleAxis(-position[index], Vector3.up);
            float opening = Mathf.Lerp(0.062f, 0.024f, Mathf.Clamp01(position.J5 / 400f));
            leftFinger.localPosition = new Vector3(-opening, 0.075f, 0);
            rightFinger.localPosition = new Vector3(opening, 0.075f, 0);
        }

        void CreateScene()
        {
            bodyMaterial = Paint("Anodized blue", new Color(0.13f, 0.48f, 0.72f), 0.32f);
            jointMaterial = Paint("Dark alloy", new Color(0.10f, 0.15f, 0.19f), 0.38f);
            gripMaterial = Paint("Gripper", new Color(0.87f, 0.54f, 0.19f), 0.24f);
            floorMaterial = Paint("Floor", new Color(0.13f, 0.20f, 0.25f), 0.05f);
            Shape("Floor", PrimitiveType.Cube, transform, new Vector3(0, -0.025f, 0), new Vector3(5, 0.05f, 5), floorMaterial);
            Shape("Base", PrimitiveType.Cylinder, transform, new Vector3(0, 0.055f, 0), new Vector3(0.28f, 0.055f, 0.28f), jointMaterial);
            Vector3[] origins = {
                new Vector3(0, 0.128f, 0), new Vector3(0, 0, -0.118f),
                new Vector3(0, -0.119f, 0.414f), new Vector3(0, 0, -0.2667f)
            };
            rests[0] = Quaternion.identity;
            rests[1] = Quaternion.AngleAxis(-90, Vector3.right);
            rests[2] = Quaternion.AngleAxis(-180, Vector3.right);
            rests[3] = Quaternion.AngleAxis(-90.00021f, Vector3.forward) * Quaternion.AngleAxis(-90.00021f, Vector3.right);
            Transform parent = transform;
            for (int index = 0; index < joints.Length; index++)
            {
                Transform joint = new GameObject($"Joint{index + 1}").transform;
                joint.SetParent(parent, false);
                joint.localPosition = origins[index];
                joint.localRotation = rests[index];
                joints[index] = joint;
                Shape("Housing", PrimitiveType.Cylinder, joint, Vector3.zero,
                    new Vector3(0.12f, 0.031f, 0.12f), jointMaterial);
                if (index + 1 < joints.Length)
                {
                    Vector3 next = origins[index + 1];
                    float diameter = index == 0 ? 0.09f : 0.078f;
                    Shape("Link", PrimitiveType.Cylinder, joint, next * 0.5f,
                        new Vector3(diameter, next.magnitude * 0.5f, diameter), bodyMaterial)
                        .localRotation = Quaternion.FromToRotation(Vector3.up, next.normalized);
                }
                parent = joint;
            }
            Shape("Gripper mount", PrimitiveType.Cube, joints[3], new Vector3(0, 0.028f, 0),
                new Vector3(0.15f, 0.045f, 0.062f), gripMaterial);
            leftFinger = Shape("Left finger", PrimitiveType.Cube, joints[3], new Vector3(-0.062f, 0.075f, 0),
                new Vector3(0.019f, 0.075f, 0.044f), gripMaterial);
            rightFinger = Shape("Right finger", PrimitiveType.Cube, joints[3], new Vector3(0.062f, 0.075f, 0),
                new Vector3(0.019f, 0.075f, 0.044f), gripMaterial);

            demoCamera = new GameObject("Shenhao Demo Camera").AddComponent<Camera>();
            demoCamera.transform.SetParent(transform, false);
            demoCamera.transform.localPosition = new Vector3(1.25f, 0.98f, -1.70f);
            demoCamera.transform.LookAt(transform.TransformPoint(new Vector3(0, 0.41f, 0)));
            demoCamera.clearFlags = CameraClearFlags.SolidColor;
            demoCamera.backgroundColor = new Color(0.065f, 0.097f, 0.137f);
            demoCamera.fieldOfView = 35;
            demoCamera.nearClipPlane = 0.05f;
            demoCamera.farClipPlane = 25;

            Light key = new GameObject("Shenhao Key Light").AddComponent<Light>();
            key.transform.SetParent(transform, false);
            key.transform.localRotation = Quaternion.Euler(44, -48, 0);
            key.type = LightType.Directional;
            key.intensity = 1.15f;
            key.shadows = LightShadows.Soft;
            Light fill = new GameObject("Shenhao Fill Light").AddComponent<Light>();
            fill.transform.SetParent(transform, false);
            fill.transform.localRotation = Quaternion.Euler(38, 138, 0);
            fill.type = LightType.Directional;
            fill.intensity = 0.45f;
            fill.color = new Color(0.72f, 0.86f, 1f);
        }

        static Material Paint(string label, Color colour, float gloss)
        {
            Shader shader = GraphicsSettings.currentRenderPipeline == null ? Shader.Find("Standard") :
                Shader.Find("Universal Render Pipeline/Lit");
            var material = new Material(shader == null ? Shader.Find("Unlit/Color") : shader) { name = label, color = colour };
            if (material.HasProperty("_Smoothness"))
                material.SetFloat("_Smoothness", gloss);
            return material;
        }

        static Transform Shape(string label, PrimitiveType kind, Transform parent, Vector3 position, Vector3 scale, Material material)
        {
            GameObject shape = GameObject.CreatePrimitive(kind);
            shape.name = label;
            Transform item = shape.transform;
            item.SetParent(parent, false);
            item.localPosition = position;
            item.localScale = scale;
            shape.GetComponent<Collider>().enabled = false;
            shape.GetComponent<Renderer>().sharedMaterial = material;
            return item;
        }

        void OnDestroy()
        {
            Destroy(bodyMaterial);
            Destroy(jointMaterial);
            Destroy(gripMaterial);
            Destroy(floorMaterial);
        }
    }
}
