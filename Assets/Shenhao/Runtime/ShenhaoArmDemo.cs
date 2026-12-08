using System;
using UnityEngine;
#if ENABLE_INPUT_SYSTEM
using UnityEngine.InputSystem;
#endif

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
        bool keyboardJogActive;
        string gripRequestError;

        internal static float SidebarFraction => Mathf.Clamp(442f / Mathf.Max(1, Screen.width), 0.29f, 0.55f);

        void Awake()
        {
            controller = GetComponent<ShenhaoArmController>();
            glove = GetComponent<ShenhaoGloveInput>();
            interfaceFont = Font.CreateDynamicFontFromOSFont(new[] { "Microsoft YaHei UI", "Noto Sans CJK SC", "Arial" }, 15);
        }

        void Update()
        {
#if ENABLE_INPUT_SYSTEM
            var keyboard = Keyboard.current;
#endif
            bool stop = false;
            Vector3 axes = Vector3.zero;
            float wrist = 0;
#if ENABLE_INPUT_SYSTEM
            if (keyboard != null)
            {
                stop = keyboard.escapeKey.wasPressedThisFrame || keyboard.spaceKey.wasPressedThisFrame;
                axes = new Vector3(
                    Axis(Pressed(keyboard.dKey), Pressed(keyboard.aKey)),
                    Axis(Pressed(keyboard.wKey), Pressed(keyboard.sKey)),
                    Axis(Pressed(keyboard.eKey), Pressed(keyboard.qKey)));
                wrist = Axis(Pressed(keyboard.xKey), Pressed(keyboard.zKey));
            }
#endif
#if ENABLE_LEGACY_INPUT_MANAGER
#if ENABLE_INPUT_SYSTEM
            // Both input backends can be enabled. Read one sample, with a fallback for the Game view.
            if (axes == Vector3.zero && wrist == 0)
#endif
            {
                axes = new Vector3(
                    Axis(Pressed(KeyCode.D), Pressed(KeyCode.A)),
                    Axis(Pressed(KeyCode.W), Pressed(KeyCode.S)),
                    Axis(Pressed(KeyCode.E), Pressed(KeyCode.Q)));
                wrist = Axis(Pressed(KeyCode.X), Pressed(KeyCode.Z));
            }
            stop |= Input.GetKeyDown(KeyCode.Escape) || Input.GetKeyDown(KeyCode.Space);
#endif
            if (controller.IsArmed && stop)
            {
                controller.StopMotion();
                ReleaseKeyboardJog();
                return;
            }
            if (!controller.IsArmed || controller.ProbeActive || !Application.isFocused ||
                (axes == Vector3.zero && wrist == 0))
            {
                ReleaseKeyboardJog();
                return;
            }
            Vector3 velocity = cartesian ? new Vector3(axes.y, axes.x, axes.z) * 0.012f : axes * 6;
            bool accepted;
            if (cartesian)
                accepted = keyboardJogActive ? controller.RequestCartesianVelocity(velocity, wrist * 4)
                    : controller.PulseCartesianVelocity(velocity, wrist * 4);
            else
                accepted = keyboardJogActive ? controller.RequestJointVelocity(velocity, wrist * 4)
                    : controller.PulseJointVelocity(velocity, wrist * 4);
            if (accepted)
                keyboardJogActive = true;
            else
                ReleaseKeyboardJog();
        }

        static int Axis(bool positive, bool negative) => (positive ? 1 : 0) - (negative ? 1 : 0);

#if ENABLE_INPUT_SYSTEM
        static bool Pressed(UnityEngine.InputSystem.Controls.KeyControl key) => key.isPressed || key.wasPressedThisFrame;
#endif
#if ENABLE_LEGACY_INPUT_MANAGER
        static bool Pressed(KeyCode key) => Input.GetKey(key) || Input.GetKeyDown(key);
#endif

        void ReleaseKeyboardJog()
        {
            if (!keyboardJogActive)
                return;
            keyboardJogActive = false;
            if (controller != null)
                controller.ReleaseArmMotion();
        }

        void OnDisable() => ReleaseKeyboardJog();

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

            GUILayout.BeginHorizontal();
            GUI.enabled = controller.IsArmed && !controller.ProbeActive && !keyboardJogActive;
            if (GUILayout.Button("点动 J1 −")) controller.PulseJointVelocity(Vector3.left * 6, 0);
            if (GUILayout.Button("点动 J1 +")) controller.PulseJointVelocity(Vector3.right * 6, 0);
            GUI.enabled = true;
            GUILayout.EndHorizontal();

            GUILayout.Label(cartesian ? "W/S → X　A/D → Y　Q/E → Z　Z/X → 腕部输入" :
                "A/D → J1　W/S → J2　Q/E → J3　Z/X → J4", hintStyle);
            GUILayout.Label("在 Game 内按键。Esc / Space 停用。", hintStyle);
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
            if (controller.MotionFrameCount > 0)
            {
                JointValues last = controller.LastMotion;
                string units = controller.LastMotionMode == CommandMode.CartesianVelocity
                    ? $"末端 X {last.J1:F3} m/s　夹爪增量 {last.J5:F2}°"
                    : $"J1 {last.J1:F1}°/s　J5 {last.J5:F1}°/s";
                GUILayout.Label($"已发 {controller.MotionFrameCount} 帧运动指令 · 最近 {units}", hintStyle);
            }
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
            if (GUILayout.Button("打开")) RequestGripper(false);
            if (GUILayout.Button("闭合")) RequestGripper(true);
            GUI.enabled = controller.IsArmed && !controller.ProbeActive &&
                (controller.FollowingGlove || (glove.HasFreshFrame && glove.HasCalibration));
            if (GUILayout.Button(controller.FollowingGlove ? "关闭跟手" : "开启跟手"))
            {
                gripRequestError = null;
                controller.FollowGlove(!controller.FollowingGlove);
            }
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            string angle = controller.FeedbackCount > 0 ? $"{controller.Latest.Position.J5:F1}°" : "—";
            GUILayout.Label($"J5 实测 {angle} · {gripRequestError ?? controller.GripStatus}", hintStyle);

            GUILayout.BeginHorizontal();
            if (GUILayout.Button(glove.ReceiverPort == 5555 && glove.HasSource ? "重试 UDP 5555" : "接收 UDP 5555"))
                SelectGlovePort(5555);
            if (GUILayout.Button(glove.ReceiverPort == 15555 && glove.HasSource ? "重试 UDP 15555" : "改用 UDP 15555"))
                SelectGlovePort(15555);
            GUILayout.EndHorizontal();
            GUILayout.Label(glove.ReceiverStatus, hintStyle);
            if (glove.ReceiverPort == 15555)
                GUILayout.Label("HandDriver 的输出端口也设为 15555。", hintStyle);

            GUILayout.BeginHorizontal();
            GUI.enabled = glove.HasFreshFrame && !controller.FollowingGlove;
            if (GUILayout.Button("记录张手")) glove.CalibrateOpen();
            GUI.enabled = glove.HasFreshFrame && glove.HasOpenCalibration && !controller.FollowingGlove;
            if (GUILayout.Button("记录握拳")) glove.CalibrateFist();
            GUI.enabled = glove.HasOpenCalibration && !controller.FollowingGlove;
            if (GUILayout.Button("清除标定")) glove.ClearCalibration();
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            if (glove.HasSource || glove.HasOpenCalibration)
                GUILayout.Label(glove.Status, hintStyle);
        }

        void RequestGripper(bool close)
        {
            gripRequestError = controller.RequestGripper(close) ? null : "指令未接受，确认已使能且反馈正常";
        }

        void SelectGlovePort(int port)
        {
            if (controller.FollowingGlove)
                controller.FollowGlove(false);
            glove.ConnectReceiver(port);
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
