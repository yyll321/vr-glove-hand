using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
#if ENABLE_INPUT_SYSTEM
using UnityEngine.InputSystem;
#endif

namespace Shenhao
{
    [RequireComponent(typeof(ShenhaoArmController), typeof(ShenhaoGloveInput), typeof(ShenhaoArmView))]
    public sealed class ShenhaoArmDemo : MonoBehaviour
    {
        const float DisplayPeriod = 0.25f;
        const float DiagnosticPeriod = 1f;

        static readonly Color PanelColor = new Color32(15, 23, 32, 255);
        static readonly Color DividerColor = new Color32(43, 57, 69, 255);
        static readonly Color TextColor = new Color32(232, 239, 245, 255);
        static readonly Color MutedColor = new Color32(163, 181, 195, 255);
        static readonly Color AccentColor = new Color32(109, 219, 190, 255);
        static readonly Color WarningColor = new Color32(247, 185, 108, 255);

        readonly List<Texture2D> surfaces = new List<Texture2D>();
        readonly string[] angles = new string[5];
        readonly string[] currents = new string[5];
        static readonly string[] JointNames = { "J1", "J2", "J3", "J4", "J5" };

        ShenhaoArmController controller;
        ShenhaoGloveInput glove;
        ShenhaoXrJog xrJog;
        Font interfaceFont;
        GUIStyle titleStyle, sectionStyle, labelStyle, hintStyle, feedbackStyle;
        GUIStyle cardStyle, buttonStyle, selectedStyle, primaryStyle, stopStyle;
        Vector2 scroll;
        string csvPath;
        string gripRequestError;
        string shownGrip;
        string shownGlove;
        string diagnosticRx;
        string diagnosticTx;
        float nextDisplay;
        float nextDiagnostic;
        bool cartesian;
        bool showDiagnostics;
        bool keyboardJogActive;
        bool keyboardNeedsNeutral;
        bool xrOwnsAxes;
        bool xrJogActive;

        internal static float SidebarFraction
        {
            get
            {
                float width = Mathf.Max(1, Screen.width);
                return Mathf.Min(width * 0.74f, Mathf.Clamp(width * 0.37f, 326, 510)) / width;
            }
        }

        void Awake()
        {
            controller = GetComponent<ShenhaoArmController>();
            glove = GetComponent<ShenhaoGloveInput>();
            xrJog = new ShenhaoXrJog();
            interfaceFont = Font.CreateDynamicFontFromOSFont(new[] { "Microsoft YaHei UI", "Noto Sans CJK SC", "Arial" }, 15);
            RefreshDisplay();
        }

        void Update()
        {
            UpdateMotion();
            RefreshDisplay();
        }

        void UpdateMotion()
        {
            ReadKeyboard(out Vector3 keyboardAxes, out float keyboardWrist, out bool stop);
            if (stop && controller.IsArmed)
            {
                controller.StopMotion();
                ResetInputOwnership();
                return;
            }

            bool canDrive = controller.IsArmed && controller.HasFreshFeedback && !controller.ProbeActive && Application.isFocused;
            bool xrActive = xrJog.Read(canDrive, out Vector3 xrAxes, out float xrWrist);
            if (!canDrive)
            {
                ResetInputOwnership();
                return;
            }

            if (xrActive)
            {
                if (!xrOwnsAxes)
                {
                    // Even a queued mouse/keyboard tap must end before XR takes the axes.
                    controller.CancelArmJog();
                    keyboardJogActive = false;
                }
                xrOwnsAxes = true;
                keyboardNeedsNeutral = true;
                if (xrAxes == Vector3.zero && xrWrist == 0)
                {
                    if (xrJogActive)
                        controller.CancelArmJog();
                    xrJogActive = false;
                    return;
                }

                xrJogActive = controller.RequestJointVelocity(xrAxes * 6, xrWrist * 4);
                return;
            }

            if (xrOwnsAxes)
            {
                controller.CancelArmJog();
                xrOwnsAxes = xrJogActive = false;
            }
            if (keyboardAxes == Vector3.zero && keyboardWrist == 0)
            {
                keyboardNeedsNeutral = false;
                if (keyboardJogActive)
                    controller.ReleaseArmMotion();
                keyboardJogActive = false;
                return;
            }
            if (keyboardNeedsNeutral)
                return;

            Vector3 keyboardVelocity = cartesian
                ? new Vector3(keyboardAxes.y, keyboardAxes.x, keyboardAxes.z) * 0.012f
                : keyboardAxes * 6;
            bool accepted;
            if (cartesian)
                accepted = keyboardJogActive ? controller.RequestCartesianVelocity(keyboardVelocity, keyboardWrist * 4)
                    : controller.PulseCartesianVelocity(keyboardVelocity, keyboardWrist * 4);
            else
                accepted = keyboardJogActive ? controller.RequestJointVelocity(keyboardVelocity, keyboardWrist * 4)
                    : controller.PulseJointVelocity(keyboardVelocity, keyboardWrist * 4);
            if (!accepted && keyboardJogActive)
                controller.ReleaseArmMotion();
            keyboardJogActive = accepted;
        }

        void ResetInputOwnership()
        {
            if (controller != null && (xrOwnsAxes || keyboardJogActive))
                controller.CancelArmJog();
            if (xrOwnsAxes || keyboardJogActive)
                keyboardNeedsNeutral = true;
            xrOwnsAxes = xrJogActive = keyboardJogActive = false;
        }

        static void ReadKeyboard(out Vector3 axes, out float wrist, out bool stop)
        {
            stop = false;
            axes = Vector3.zero;
            wrist = 0;
#if ENABLE_INPUT_SYSTEM
            var keyboard = Keyboard.current;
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
            // Both inputs can be enabled. Use a single sample with a Game-view fallback.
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
        }

        static int Axis(bool positive, bool negative) => (positive ? 1 : 0) - (negative ? 1 : 0);

#if ENABLE_INPUT_SYSTEM
        static bool Pressed(UnityEngine.InputSystem.Controls.KeyControl key) => key.isPressed || key.wasPressedThisFrame;
#endif
#if ENABLE_LEGACY_INPUT_MANAGER
        static bool Pressed(KeyCode key) => Input.GetKey(key) || Input.GetKeyDown(key);
#endif

        void RefreshDisplay()
        {
            float now = Time.unscaledTime;
            if (now >= nextDisplay)
            {
                nextDisplay = now + DisplayPeriod;
                var feedback = controller.Latest;
                bool hasFeedback = controller.FeedbackCount > 0;
                for (int axis = 0; axis < JointNames.Length; axis++)
                {
                    angles[axis] = hasFeedback ? feedback.Position[axis].ToString("F1", CultureInfo.InvariantCulture) : "—";
                    currents[axis] = hasFeedback ? feedback.Current[axis].ToString("F0", CultureInfo.InvariantCulture) : "—";
                }
                shownGrip = controller.GripStatus;
                shownGlove = glove.ReceiverStatus;
            }

            if (!showDiagnostics || now < nextDiagnostic)
                return;
            nextDiagnostic = now + DiagnosticPeriod;
            diagnosticRx = $"已收 {controller.FeedbackCount} 帧  ·  最近 {FormatMs(controller.FeedbackAgeMs)}  ·  间隔 {FormatMs(controller.FeedbackIntervalMs)}";
            JointValues command = controller.LastMotion;
            string units = controller.LastMotionMode == CommandMode.CartesianVelocity
                ? $"X {command.J1:F3} m/s  ·  J5 Δ{command.J5:F2}°"
                : $"J1 {command.J1:F1}°/s  ·  J5 {command.J5:F1}°/s";
            diagnosticTx = $"已发 {controller.MotionFrameCount} 帧  ·  {units}";
        }

        void OnGUI()
        {
            if (controller == null || Screen.height < 36)
                return;
            if (titleStyle == null)
                CreateStyles();

            float width = Screen.width * SidebarFraction;
            Fill(new Rect(0, 0, width, Screen.height), PanelColor);
            Fill(new Rect(width - 1, 0, 1, Screen.height), DividerColor);
            Fill(new Rect(0, 0, width - 1, 2), AccentColor);
            GUILayout.BeginArea(new Rect(11, 12, Mathf.Max(1, width - 21), Screen.height - 20));
            scroll = GUILayout.BeginScrollView(scroll, false, true);
            GUILayout.Label("Shenhao 机械臂", titleStyle, GUILayout.Height(34));
            DrawConnection();
            DrawMotion();
            DrawFeedback();
            DrawGlove();
            DrawLatency();
            GUILayout.EndScrollView();
            GUILayout.EndArea();
        }

        void DrawConnection()
        {
            BeginCard();
            GUILayout.BeginHorizontal(GUILayout.Height(25));
            string state = controller.HasFreshFeedback ? "反馈已连接" : !controller.IsListening ? "未连接"
                : controller.FeedbackCount > 0 ? "反馈超时" : "等待反馈";
            Color stateColor = controller.HasFreshFeedback ? AccentColor : controller.IsListening ? WarningColor : MutedColor;
            Rect mark = GUILayoutUtility.GetRect(8, 8, GUILayout.Width(8), GUILayout.Height(25));
            Fill(new Rect(mark.x, mark.y + 9, 8, 8), stateColor);
            GUILayout.Label(state, labelStyle, GUILayout.ExpandWidth(true));
            GUILayout.Label(controller.IsArmed ? "控制已使能" : "控制未使能", hintStyle, GUILayout.ExpandWidth(false));
            GUILayout.EndHorizontal();
            FixedLabel(controller.Endpoint, hintStyle, 19);
            FixedLabel(controller.Status, hintStyle, 33);
            GUILayout.BeginHorizontal();
            if (Button(controller.IsListening ? "断开" : "连接"))
            {
                if (controller.IsListening)
                    controller.Disconnect();
                else
                    controller.Connect();
            }
            if (Button("零指令探测", controller.IsListening && !controller.IsArmed))
                controller.SendNeutralProbe();
            if (Button(controller.IsArmed ? "停止并停用" : "使能控制", controller.IsArmed || controller.HasFreshFeedback,
                controller.IsArmed ? stopStyle : primaryStyle))
            {
                if (controller.IsArmed)
                    controller.StopMotion();
                else
                    controller.ArmMotion();
            }
            GUILayout.EndHorizontal();
            EndCard();
        }

        void DrawMotion()
        {
            BeginCard("点动控制");
            bool free = !xrOwnsAxes && !keyboardJogActive && !controller.ProbeActive;
            GUILayout.BeginHorizontal();
            if (Button("关节速度", free, cartesian ? buttonStyle : selectedStyle))
                cartesian = false;
            if (Button("末端速度", free, cartesian ? selectedStyle : buttonStyle))
                cartesian = true;
            GUILayout.EndHorizontal();
            GUILayout.BeginHorizontal();
            if (Button("点动 J1 −", free && controller.IsArmed))
                controller.PulseJointVelocity(Vector3.left * 6, 0);
            if (Button("点动 J1 +", free && controller.IsArmed))
                controller.PulseJointVelocity(Vector3.right * 6, 0);
            GUILayout.EndHorizontal();
            FixedLabel(cartesian ? "W/S X   A/D Y   Q/E Z   Z/X 腕部" : "A/D J1   W/S J2   Q/E J3   Z/X J4", hintStyle, 19);
            FixedLabel(xrJog.Status, hintStyle, 34);
            FixedLabel("PICO 按住右侧握持键 · 左杆 J1/J2 · 右杆 J3/J4", hintStyle, 34);
            EndCard();
        }

        void DrawFeedback()
        {
            BeginCard("关节反馈");
            DrawJointRow(string.Empty, JointNames);
            DrawJointRow("位置 °", angles);
            DrawJointRow("电流 mA", currents);
            if (Button(showDiagnostics ? "收起链路诊断" : "查看链路诊断"))
            {
                showDiagnostics = !showDiagnostics;
                nextDiagnostic = 0;
            }
            if (showDiagnostics)
            {
                FixedLabel(diagnosticRx, hintStyle, 34);
                FixedLabel(diagnosticTx, hintStyle, 34);
            }
            EndCard();
        }

        void DrawJointRow(string label, string[] values)
        {
            Rect row = GUILayoutUtility.GetRect(1, 22, GUILayout.ExpandWidth(true));
            Fill(new Rect(row.x, row.yMax - 1, row.width, 1), DividerColor);
            float labelWidth = Mathf.Min(55, row.width * 0.23f);
            GUI.Label(new Rect(row.x, row.y, labelWidth, row.height), label, hintStyle);
            float column = (row.width - labelWidth) / JointNames.Length;
            for (int index = 0; index < JointNames.Length; index++)
                GUI.Label(new Rect(row.x + labelWidth + index * column, row.y, column, row.height), values[index] ?? "—", feedbackStyle);
        }

        void DrawGlove()
        {
            BeginCard("夹爪与手套");
            GUILayout.BeginHorizontal();
            bool gripManual = controller.IsArmed && !controller.ProbeActive && !controller.FollowingGlove;
            if (Button("打开", gripManual))
                RequestGripper(false);
            if (Button("闭合", gripManual))
                RequestGripper(true);
            bool canFollow = controller.IsArmed && !controller.ProbeActive &&
                (controller.FollowingGlove || (glove.HasFreshFrame && glove.HasCalibration));
            if (Button(controller.FollowingGlove ? "关闭跟手" : "开启跟手", canFollow,
                controller.FollowingGlove ? selectedStyle : buttonStyle))
            {
                gripRequestError = null;
                controller.FollowGlove(!controller.FollowingGlove);
            }
            GUILayout.EndHorizontal();
            FixedLabel(gripRequestError ?? shownGrip, hintStyle, 34);
            GUILayout.BeginHorizontal();
            if (Button(glove.ReceiverPort == 5555 && glove.HasSource ? "重试 UDP 5555" : "接收 UDP 5555"))
                SelectGlovePort(5555);
            if (Button(glove.ReceiverPort == 15555 && glove.HasSource ? "重试 UDP 15555" : "改用 UDP 15555"))
                SelectGlovePort(15555);
            GUILayout.EndHorizontal();
            FixedLabel(shownGlove, hintStyle, 35);
            GUILayout.BeginHorizontal();
            bool calibrating = !controller.FollowingGlove;
            if (Button("记录张手", calibrating && glove.HasFreshFrame))
                glove.CalibrateOpen();
            if (Button("记录握拳", calibrating && glove.HasFreshFrame && glove.HasOpenCalibration))
                glove.CalibrateFist();
            if (Button("清除标定", calibrating && glove.HasOpenCalibration))
                glove.ClearCalibration();
            GUILayout.EndHorizontal();
            FixedLabel(glove.HasSource ? glove.Status : "HandDriver 输出端口须与接收端一致。", hintStyle, 33);
            EndCard();
        }

        void RequestGripper(bool close)
        {
            gripRequestError = controller.RequestGripper(close) ? null : "指令未接受，确认已使能且反馈正常";
            nextDisplay = 0;
        }

        void SelectGlovePort(int port)
        {
            if (controller.FollowingGlove)
                controller.FollowGlove(false);
            glove.ConnectReceiver(port);
            nextDisplay = 0;
        }

        void DrawLatency()
        {
            BeginCard("J1 运动响应时延");
            FixedLabel("关闭跟手，等 J1 停稳后测量。", hintStyle, 20);
            GUILayout.BeginHorizontal();
            bool canMeasure = controller.IsArmed && !controller.ProbeActive && !controller.FollowingGlove && !xrOwnsAxes;
            if (Button("测 J1 +", canMeasure))
                controller.StartLatencyProbe(1);
            if (Button("测 J1 −", canMeasure))
                controller.StartLatencyProbe(-1);
            if (Button("导出 CSV", controller.Latency.Samples.Count > 0))
            {
                try { csvPath = controller.SaveLatencyCsv(); }
                catch (Exception error) when (error is System.IO.IOException || error is UnauthorizedAccessException)
                { csvPath = $"导出失败 · {error.Message}"; }
            }
            GUILayout.EndHorizontal();
            FixedLabel(controller.Latency.Status, hintStyle, 33);
            FixedLabel($"样本 {controller.Latency.Samples.Count}   P50 {FormatMs(controller.Latency.MedianMilliseconds)}   P95 {FormatMs(controller.Latency.P95Milliseconds)}", hintStyle, 22);
            if (!string.IsNullOrEmpty(csvPath))
                FixedLabel(csvPath, hintStyle, 38);
            EndCard();
        }

        void BeginCard(string title = null)
        {
            GUILayout.BeginVertical(cardStyle);
            if (title != null)
                GUILayout.Label(title, sectionStyle, GUILayout.Height(21));
        }

        static void EndCard()
        {
            GUILayout.EndVertical();
            GUILayout.Space(7);
        }

        bool Button(string label, bool enabled = true, GUIStyle style = null)
        {
            bool wasEnabled = GUI.enabled;
            GUI.enabled = wasEnabled && enabled;
            bool pressed = GUILayout.Button(label, style ?? buttonStyle, GUILayout.Height(31), GUILayout.ExpandWidth(true));
            GUI.enabled = wasEnabled;
            return pressed;
        }

        static void FixedLabel(string value, GUIStyle style, float height)
        {
            Rect row = GUILayoutUtility.GetRect(1, height, GUILayout.ExpandWidth(true));
            GUI.Label(row, value ?? string.Empty, style);
        }

        void CreateStyles()
        {
            titleStyle = Text(20, TextColor, FontStyle.Bold);
            sectionStyle = Text(15, TextColor, FontStyle.Bold);
            labelStyle = Text(13, TextColor, FontStyle.Bold);
            hintStyle = Text(12, MutedColor, FontStyle.Normal, true);
            feedbackStyle = Text(12, TextColor, FontStyle.Normal);
            feedbackStyle.alignment = TextAnchor.MiddleCenter;
            cardStyle = new GUIStyle { border = new RectOffset(6, 6, 6, 6), padding = new RectOffset(9, 9, 7, 7) };
            cardStyle.normal.background = Surface(new Color32(25, 37, 48, 255));
            buttonStyle = ActionStyle(new Color32(43, 59, 71, 255), new Color32(54, 75, 87, 255), TextColor);
            selectedStyle = ActionStyle(new Color32(39, 82, 81, 255), new Color32(48, 98, 96, 255), TextColor);
            primaryStyle = ActionStyle(new Color32(98, 211, 179, 255), new Color32(129, 229, 198, 255), PanelColor);
            stopStyle = ActionStyle(new Color32(138, 59, 67, 255), new Color32(155, 70, 79, 255), TextColor);
        }

        GUIStyle Text(int size, Color color, FontStyle weight, bool wrap = false)
        {
            var style = new GUIStyle
            {
                font = interfaceFont, fontSize = size, fontStyle = weight,
                alignment = wrap ? TextAnchor.UpperLeft : TextAnchor.MiddleLeft,
                wordWrap = wrap, clipping = TextClipping.Clip, richText = false
            };
            style.normal.textColor = color;
            return style;
        }

        GUIStyle ActionStyle(Color normal, Color hover, Color text)
        {
            var style = Text(12, text, FontStyle.Bold);
            style.alignment = TextAnchor.MiddleCenter;
            style.margin = new RectOffset(2, 2, 2, 2);
            style.padding = new RectOffset(3, 3, 3, 3);
            style.border = new RectOffset(6, 6, 6, 6);
            style.normal.background = Surface(normal);
            style.hover.background = style.active.background = style.focused.background = Surface(hover);
            style.hover.textColor = style.active.textColor = style.focused.textColor = text;
            return style;
        }

        Texture2D Surface(Color32 color)
        {
            const int size = 16;
            const float radius = 5;
            var surface = new Texture2D(size, size, TextureFormat.RGBA32, false)
            {
                hideFlags = HideFlags.HideAndDontSave, wrapMode = TextureWrapMode.Clamp
            };
            var pixels = new Color32[size * size];
            for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                float dx = Mathf.Max(0, radius - Mathf.Min(x + 0.5f, size - x - 0.5f));
                float dy = Mathf.Max(0, radius - Mathf.Min(y + 0.5f, size - y - 0.5f));
                byte alpha = (byte)(255 * Mathf.Clamp01(radius - Mathf.Sqrt(dx * dx + dy * dy)));
                pixels[y * size + x] = new Color32(color.r, color.g, color.b, alpha);
            }
            surface.SetPixels32(pixels);
            surface.Apply(false, true);
            surfaces.Add(surface);
            return surface;
        }

        static void Fill(Rect rect, Color color)
        {
            Color previous = GUI.color;
            GUI.color = color;
            GUI.DrawTexture(rect, Texture2D.whiteTexture);
            GUI.color = previous;
        }

        static string FormatMs(double? milliseconds) => milliseconds.HasValue && !double.IsNaN(milliseconds.Value)
            ? $"{milliseconds.Value:F1} ms" : "—";

        void OnDisable()
        {
            xrJog?.Reset();
            ResetInputOwnership();
        }

        void OnDestroy()
        {
            xrJog?.Dispose();
            foreach (Texture2D surface in surfaces)
                Destroy(surface);
            if (interfaceFont != null)
                Destroy(interfaceFont);
        }
    }
}
