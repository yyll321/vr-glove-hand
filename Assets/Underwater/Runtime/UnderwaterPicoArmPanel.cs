using System;
using System.Globalization;
using Shenhao;
using UnityEngine;
using UnityEngine.UI;

namespace UnderwaterBaseline
{
    [DefaultExecutionOrder(-5)]
    internal sealed class UnderwaterPicoArmPanel : MonoBehaviour
    {
        const string GatewayKey = "Shenhao.Pico.Gateway";
        const string GripperKey = "Shenhao.Pico.Gripper";
        const int Entries = 7;

        UnderwaterShenhaoPoseBridge bridge;
        UnderwaterMotor motor;
        ShenhaoArmController arm;
        ShenhaoGloveInput glove;
        UnderwaterControllerInput controls;
        RectTransform panel;
        Text display;
        bool menu = true;
        bool pressedA;
        bool stickLatched;
        bool gripperConfigured;
        int selected;
        float nextDisplay;
        string gateway;
        string notice = "";

        internal void Initialize(UnderwaterShenhaoPoseBridge owner, UnderwaterMotor rig, ShenhaoArmController controller,
            ShenhaoGloveInput hand)
        {
            bridge = owner;
            motor = rig;
            arm = controller;
            glove = hand;
        }

        void Start()
        {
            if (!motor || !motor.origin || !motor.origin.Camera || motor.Controllers == null)
            {
                Debug.LogError("Shenhao PICO requires the scene's XR origin and controller inputs.");
                enabled = false;
                return;
            }
            ReadSetupIntent();
            gateway = PlayerPrefs.GetString(GatewayKey, "");
            var calibration = PlayerPrefs.GetString(GripperKey, "").Split(',');
            if (calibration.Length == 2 &&
                float.TryParse(calibration[0], NumberStyles.Float, CultureInfo.InvariantCulture, out float opened) &&
                float.TryParse(calibration[1], NumberStyles.Float, CultureInfo.InvariantCulture, out float closed))
                gripperConfigured = arm.SetGripperTravel(opened, closed);

            controls = motor.Controllers;
            controls.RoutePanelToShenhao = true;
            CreatePanel(motor.origin.Camera);
            SetMenu(true);
            if (gateway.Length != 0 && !arm.ConnectLanRelay(gateway)) notice = "UDP connection failed. Check laptop IP.";
            Debug.Log($"Shenhao PICO link configured={arm.IsListening} gripperConfigured={gripperConfigured}");
        }

        static void ReadSetupIntent()
        {
#if UNITY_ANDROID && !UNITY_EDITOR
            try
            {
                using var unity = new AndroidJavaClass("com.unity3d.player.UnityPlayer");
                using var activity = unity.GetStatic<AndroidJavaObject>("currentActivity");
                using var intent = activity.Call<AndroidJavaObject>("getIntent");
                string address = intent.Call<string>("getStringExtra", "shenhao_gateway");
                if (string.IsNullOrWhiteSpace(address)) return;
                PlayerPrefs.SetString(GatewayKey, address.Trim());
                PlayerPrefs.SetString(GripperKey, intent.Call<string>("getStringExtra", "shenhao_gripper") ?? "");
                PlayerPrefs.Save();
            }
            catch (AndroidJavaException error) { Debug.LogWarning("Shenhao PICO setup: " + error.Message); }
#endif
        }

        void Update()
        {
            if (controls == null) return;
            var state = controls.RawState;
            if (controls.ShenhaoPanelPressed)
            {
                if (!menu) bridge.StopControl();
                SetMenu(!menu);
            }

            bool select = state.a && !pressedA;
            pressedA = state.a;
            float vertical = state.rightStick.y;
            if (Mathf.Abs(vertical) < .35f) stickLatched = false;
            if (menu && !stickLatched && Mathf.Abs(vertical) >= .65f)
            {
                selected = (selected + (vertical > 0 ? Entries - 1 : 1)) % Entries;
                stickLatched = true;
                nextDisplay = 0;
            }
            if (menu && select) SelectEntry();
            if (Time.unscaledTime < nextDisplay) return;
            nextDisplay = Time.unscaledTime + .12f;
            RefreshText();
        }

        void SelectEntry()
        {
            nextDisplay = 0;
            notice = "";
            switch (selected)
            {
                case 0:
                    if (arm.IsArmed) bridge.StopControl();
                    else if (!arm.HasFreshFeedback) notice = "Wait for fresh robot feedback from the laptop.";
                    else if (arm.SendNeutralProbe() && bridge.EnableControl()) notice = "Ready. Return, then release and hold right Grip.";
                    else notice = "Enable failed. Keep this app active, then retry.";
                    break;
                case 1:
                    notice = glove.CalibrateOpen() ? "Open hand saved." : "Waiting for a complete glove sample.";
                    break;
                case 2:
                    notice = glove.CalibrateFist() ? "Fist saved." : "Record open hand first and bend fingers fully.";
                    break;
                case 3:
                    if (arm.FollowingGlove) arm.FollowGlove(false);
                    else if (!gripperConfigured || !arm.IsArmed || !glove.HasCalibration)
                        notice = "Set J5 limits, calibrate the glove and enable control.";
                    else arm.FollowGlove(true);
                    break;
                case 4:
                case 5:
                    if (!gripperConfigured) notice = "Set J5 limits with the laptop installer.";
                    else if (!arm.RequestGripper(selected == 5)) notice = "Enable first and turn off glove following.";
                    break;
                case 6:
                    SetMenu(false);
                    break;
            }
        }

        void SetMenu(bool visible)
        {
            menu = visible;
            controls.ShenhaoPanelVisible = visible;
            bridge.HeadsetMenuOpen = visible;
            nextDisplay = 0;
            panel.localPosition = visible ? new Vector3(0, -.08f, .92f) : new Vector3(0, .18f, .92f);
            panel.sizeDelta = visible ? new Vector2(520, 334) : new Vector2(520, 72);
        }

        void CreatePanel(Camera camera)
        {
            var root = new GameObject("Shenhao PICO controls", typeof(RectTransform), typeof(Canvas), typeof(Image));
            panel = (RectTransform)root.transform;
            panel.SetParent(camera.transform, false);
            panel.localScale = Vector3.one * .00108f;
            var canvas = root.GetComponent<Canvas>();
            canvas.renderMode = RenderMode.WorldSpace;
            canvas.worldCamera = camera;
            var background = root.GetComponent<Image>();
            background.color = new Color(.025f, .068f, .095f, .94f);
            background.raycastTarget = false;

            var lines = new GameObject("Status and commands", typeof(RectTransform), typeof(Text));
            var body = (RectTransform)lines.transform;
            body.SetParent(panel, false);
            body.anchorMin = Vector2.zero;
            body.anchorMax = Vector2.one;
            body.offsetMin = new Vector2(16, 10);
            body.offsetMax = new Vector2(-16, -10);
            display = lines.GetComponent<Text>();
            display.font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            display.fontSize = 18;
            display.lineSpacing = 1.03f;
            display.color = new Color(.91f, .98f, 1f);
            display.supportRichText = false;
            display.raycastTarget = false;
        }

        string Row(int index, string label) => (selected == index ? "> " : "   ") + label;

        void RefreshText()
        {
            string link = arm.HasFreshFeedback ? "FEEDBACK LIVE" : "WAITING FOR FEEDBACK";
            string state = arm.IsArmed ? "ENABLED" : "DISABLED";
            if (!menu)
            {
                display.text = $"Shenhao | {state} | {link}\nLeft Grip + Y: stop and open controls";
                return;
            }
            var q = arm.Latest.Position;
            string positions = arm.HasFreshFeedback
                ? FormattableString.Invariant($"J1-J5  {q.J1:F1} / {q.J2:F1} / {q.J3:F1} / {q.J4:F1} / {q.J5:F1} deg")
                : (gateway.Length == 0 ? "Set the laptop IP with Install-PICO.cmd." : $"Laptop {gateway}");
            display.text = $"Shenhao | {state} | {link}\n{positions}\n" +
                $"Right stick up/down: choose    A: confirm\n" +
                Row(0, arm.IsArmed ? "Disable control" : "Enable control") + "\n" +
                Row(1, "Record open hand") + "\n" + Row(2, "Record fist") + "\n" +
                Row(3, arm.FollowingGlove ? "Turn glove follow off" : "Turn glove follow on") + "\n" +
                Row(4, "Open gripper") + "\n" + Row(5, "Close gripper") + "\n" + Row(6, "Return to scene") + "\n" +
                (notice.Length != 0 ? notice : $"J5 limits {(gripperConfigured ? "set" : "unset")} | Glove {(glove.HasCalibration ? "calibrated" : "uncalibrated")}") +
                "\nLeft Grip + Y: close menu";
        }

        void OnDisable()
        {
            if (controls != null)
            {
                controls.RoutePanelToShenhao = false;
                controls.ShenhaoPanelVisible = false;
            }
            if (bridge) bridge.HeadsetMenuOpen = false;
            if (panel) Destroy(panel.gameObject);
        }
    }
}
