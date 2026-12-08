using System;
using UnityEngine;

namespace Shenhao
{
    [RequireComponent(typeof(ShenhaoArmController), typeof(ShenhaoGloveInput), typeof(ShenhaoArmView))]
    public sealed class ShenhaoArmDemo : MonoBehaviour
    {
        ShenhaoArmController controller;
        ShenhaoGloveInput glove;
        Font interfaceFont;
        GUIStyle titleStyle, sectionStyle, statusStyle, tableStyle, hintStyle;
        Vector2 scroll;
        string csvPath;
        bool cartesian;

        internal static float SidebarFraction => Mathf.Clamp(442f / Mathf.Max(1, Screen.width), 0.29f, 0.55f);

        void Awake()
        {
            controller = GetComponent<ShenhaoArmController>();
            glove = GetComponent<ShenhaoGloveInput>();
            interfaceFont = Font.CreateDynamicFontFromOSFont(new[] { "Microsoft YaHei UI", "Noto Sans CJK SC", "Arial" }, 15);
        }

        void Update()
        {
#if ENABLE_LEGACY_INPUT_MANAGER
            if (controller.IsArmed && (Input.GetKeyDown(KeyCode.Escape) || Input.GetKeyDown(KeyCode.Space)))
            {
                controller.StopMotion();
                return;
            }
            if (!controller.IsArmed || controller.ProbeActive || !Application.isFocused)
                return;
            float j1 = Axis(KeyCode.D, KeyCode.A);
            float j2 = Axis(KeyCode.W, KeyCode.S);
            float j3 = Axis(KeyCode.E, KeyCode.Q);
            float wrist = Axis(KeyCode.X, KeyCode.Z);
            if (j1 == 0 && j2 == 0 && j3 == 0 && wrist == 0)
                controller.ReleaseArmMotion();
            else if (cartesian)
                controller.RequestCartesianVelocity(new Vector3(j2, j1, j3) * 0.012f, wrist * 4);
            else
                controller.RequestJointVelocity(new Vector3(j1, j2, j3) * 6, wrist * 4);
#endif
        }

#if ENABLE_LEGACY_INPUT_MANAGER
        static int Axis(KeyCode positive, KeyCode negative) => (Input.GetKey(positive) ? 1 : 0) - (Input.GetKey(negative) ? 1 : 0);
#endif

        void OnGUI()
        {
            if (controller == null)
                return;
            Font previousFont = GUI.skin.font;
            if (interfaceFont != null)
                GUI.skin.font = interfaceFont;
            try
            {
                if (titleStyle == null)
                    CreateStyles();
                float width = Screen.width * SidebarFraction;
                Color previousColor = GUI.color;
                GUI.color = new Color(0.051f, 0.078f, 0.109f);
                GUI.DrawTexture(new Rect(0, 0, width, Screen.height), Texture2D.whiteTexture);
                GUI.color = previousColor;

                GUILayout.BeginArea(new Rect(15, 13, Mathf.Max(120, width - 29), Screen.height - 24));
                scroll = GUILayout.BeginScrollView(scroll);
                DrawLink();
                DrawFeedback();
                DrawGlove();
                DrawLatency();
                GUILayout.EndScrollView();
                GUILayout.EndArea();
            }
            finally
            {
                GUI.skin.font = previousFont;
            }
        }

        void CreateStyles()
        {
            titleStyle = Text(24, new Color(0.92f, 0.96f, 1), true);
            sectionStyle = Text(15, new Color(0.47f, 0.79f, 0.96f), true);
            statusStyle = Text(14, new Color(0.92f, 0.96f, 1), false);
            tableStyle = Text(13, new Color(0.88f, 0.94f, 1), false);
            tableStyle.alignment = TextAnchor.MiddleRight;
            hintStyle = Text(12, new Color(0.67f, 0.76f, 0.84f), false);
        }

        static GUIStyle Text(int size, Color color, bool bold)
        {
            var style = new GUIStyle(GUI.skin.label) { fontSize = size, wordWrap = true, fontStyle = bold ? FontStyle.Bold : FontStyle.Normal };
            style.normal.textColor = color;
            return style;
        }

        void DrawLink()
        {
            GUILayout.Label("Shenhao 机械臂", titleStyle);
            GUILayout.Label(controller.Endpoint, hintStyle);
            GUILayout.Label(controller.Status, statusStyle);
            GUILayout.BeginHorizontal();
            if (GUILayout.Button(controller.IsListening ? "断开" : "开始监听", GUILayout.MinHeight(26)))
            {
                if (controller.IsListening)
                    controller.Disconnect();
                else
                    controller.Connect();
            }
            GUI.enabled = controller.IsListening && !controller.IsArmed;
            if (GUILayout.Button("零指令探测", GUILayout.MinHeight(26)))
                controller.SendNeutralProbe();
            GUI.enabled = controller.HasFreshFeedback || controller.IsArmed;
            if (GUILayout.Button(controller.IsArmed ? "停止并停用" : "使能控制", GUILayout.MinHeight(26)))
            {
                if (controller.IsArmed)
                    controller.StopMotion();
                else
                    controller.ArmMotion();
            }
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            cartesian = GUILayout.Toolbar(cartesian ? 1 : 0, new[] { "关节速度", "末端速度" }) == 1;
            GUILayout.Label(cartesian ? "W/S → X　A/D → Y　Q/E → Z　Z/X → 腕部输入" :
                "A/D → J1　W/S → J2　Q/E → J3　Z/X → J4", hintStyle);
            GUILayout.Label("按住点动，松开归零。Esc / Space 停用。", hintStyle);
        }

        void DrawFeedback()
        {
            GUILayout.Space(10);
            GUILayout.Label("关节反馈", sectionStyle);
            GUILayout.BeginHorizontal();
            GUILayout.Label("", GUILayout.Width(68));
            for (int index = 1; index <= 5; index++)
                GUILayout.Label($"J{index}", tableStyle, GUILayout.ExpandWidth(true));
            GUILayout.EndHorizontal();
            DrawJointRow("位置 (°)", controller.Latest.Position);
            DrawJointRow("电流 (mA)", controller.Latest.Current);
            GUILayout.Label(controller.HasFreshFeedback
                ? $"已收 {controller.FeedbackCount} 帧　距最近 {FormatMs(controller.FeedbackAgeMs)}　包间隔 {FormatMs(controller.FeedbackIntervalMs)}"
                : controller.FeedbackCount > 0 ? "反馈已过期" : "等待反馈", hintStyle);
        }

        void DrawJointRow(string name, JointValues values)
        {
            GUILayout.BeginHorizontal();
            GUILayout.Label(name, hintStyle, GUILayout.Width(68));
            for (int index = 0; index < 5; index++)
                GUILayout.Label(controller.FeedbackCount > 0 ? values[index].ToString("F1") : "—", tableStyle, GUILayout.ExpandWidth(true));
            GUILayout.EndHorizontal();
        }

        void DrawGlove()
        {
            GUILayout.Space(10);
            GUILayout.Label("夹爪与手套", sectionStyle);
            GUILayout.BeginHorizontal();
            GUI.enabled = controller.IsArmed && !controller.ProbeActive && !controller.FollowingGlove;
            if (GUILayout.Button("打开")) controller.RequestGripper(false);
            if (GUILayout.Button("闭合")) controller.RequestGripper(true);
            GUI.enabled = controller.IsArmed && !controller.ProbeActive && glove.HasCalibration;
            if (GUILayout.Button(controller.FollowingGlove ? "关闭跟手" : "开启跟手"))
                controller.FollowGlove(!controller.FollowingGlove);
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            GUILayout.Label(controller.GripStatus, hintStyle);

            if (glove.Receiver == null && GUILayout.Button("接入手套接收器 · UDP 5555"))
            {
                glove.Receiver = FindObjectOfType<Network>();
                if (glove.Receiver == null)
                    glove.Receiver = gameObject.AddComponent<Network>();
            }

            GUILayout.BeginHorizontal();
            GUI.enabled = glove.Receiver != null && !controller.FollowingGlove;
            if (GUILayout.Button("记录张手")) glove.CalibrateOpen();
            if (GUILayout.Button("记录握拳")) glove.CalibrateFist();
            if (GUILayout.Button("清除标定")) glove.ClearCalibration();
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            if (glove.Receiver != null)
                GUILayout.Label(glove.Status, hintStyle);
        }

        void DrawLatency()
        {
            GUILayout.Space(10);
            GUILayout.Label("J1 指令到运动反馈", sectionStyle);
            GUILayout.Label("稳定后测量，关闭跟手。每次测量都会小幅点动 J1。", hintStyle);
            GUILayout.BeginHorizontal();
            GUI.enabled = controller.IsArmed && !controller.ProbeActive && !controller.FollowingGlove;
            if (GUILayout.Button("测 J1 +")) controller.StartLatencyProbe(1);
            if (GUILayout.Button("测 J1 −")) controller.StartLatencyProbe(-1);
            GUI.enabled = controller.Latency.Samples.Count > 0;
            if (GUILayout.Button("导出 CSV"))
            {
                try { csvPath = controller.SaveLatencyCsv(); }
                catch (Exception error) when (error is System.IO.IOException || error is UnauthorizedAccessException)
                { csvPath = $"导出失败 · {error.Message}"; }
            }
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            GUILayout.Label(controller.Latency.Status, hintStyle);
            GUILayout.Label($"样本 {controller.Latency.Samples.Count}　P50 {FormatMs(controller.Latency.MedianMilliseconds)}　P95 {FormatMs(controller.Latency.P95Milliseconds)}", hintStyle);
            if (!string.IsNullOrEmpty(csvPath))
                GUILayout.Label(csvPath, hintStyle);
        }

        static string FormatMs(double? milliseconds) => milliseconds.HasValue && !double.IsNaN(milliseconds.Value)
            ? $"{milliseconds.Value:F1} ms" : "—";

        void OnDestroy()
        {
            if (interfaceFont != null)
                Destroy(interfaceFont);
        }
    }
}
