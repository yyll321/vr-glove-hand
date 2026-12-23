using System;
using System.Globalization;
using Shenhao;
using UnityEngine;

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
        ShenhaoGloveInput glove;
        UnderwaterControllerInput controls;
        UnderwaterPicoMenuDisplay display;
        bool menu = true;
        bool pressedA;
        bool confirmHeld;
        bool stickLatched;
        bool gripperConfigured;
        bool feedbackAnnounced;
        bool displayAnnounced;
        int selected;
        float nextDisplay;
        float nextSetup;
        string gateway = "";
        string notice = "";

        internal void Initialize(UnderwaterShenhaoPoseBridge owner, UnderwaterMotor rig, ShenhaoGloveInput hand)
        {
            bridge = owner;
            motor = rig;
            glove = hand;
        }

        void TryStart()
        {
            if (Time.unscaledTime < nextSetup) return;
            nextSetup = Time.unscaledTime + .25f;
            if (!motor) motor = FindObjectOfType<UnderwaterMotor>();
            var camera = motor && motor.origin ? motor.origin.Camera : Camera.main;
            if (display == null && camera)
            {
                display = new UnderwaterPicoMenuDisplay(camera);
                SetMenu(true);
                RefreshText();
            }
            if (display == null || !motor || motor.Controllers == null) return;

            controls = motor.Controllers;
            controls.RoutePanelToShenhao = true;
            SetMenu(true);
            if (bridge.UsingRos)
            {
                gateway = bridge.RosHost;
                gripperConfigured = bridge.AbsoluteGripperConfigured;
            }
            else
            {
                ReadSetupIntent();
                gateway = PlayerPrefs.GetString(GatewayKey, "");
                var calibration = PlayerPrefs.GetString(GripperKey, "").Split(',');
                if (calibration.Length == 2 &&
                    float.TryParse(calibration[0], NumberStyles.Float, CultureInfo.InvariantCulture, out float opened) &&
                    float.TryParse(calibration[1], NumberStyles.Float, CultureInfo.InvariantCulture, out float closed))
                    gripperConfigured = bridge.SetGripperTravel(opened, closed);
            }

            if (gateway.Length != 0 && !bridge.ConnectPico(gateway)) notice = "Connection failed. Check laptop IP.";
            Debug.Log($"Shenhao PICO: link configured={bridge.IsListening} gateway={gateway} gripperConfigured={gripperConfigured}");
        }

        static void ReadSetupIntent()
        {
#if UNITY_ANDROID && !UNITY_EDITOR
            try
            {
                using var unity = new AndroidJavaClass("com.unity3d.player.UnityPlayer");
                using var activity = unity.GetStatic<AndroidJavaObject>("currentActivity");
                using var intent = activity?.Call<AndroidJavaObject>("getIntent");
                if (intent == null) return;
                string address = intent.Call<string>("getStringExtra", "shenhao_gateway");
                if (string.IsNullOrWhiteSpace(address)) return;
                PlayerPrefs.SetString(GatewayKey, address.Trim());
                PlayerPrefs.SetString(GripperKey, intent.Call<string>("getStringExtra", "shenhao_gripper") ?? "");
                PlayerPrefs.Save();
            }
            catch (Exception error) { Debug.LogWarning("Shenhao PICO setup: " + error.Message); }
#endif
        }

        void Update()
        {
            if (controls == null) TryStart();
            if (controls == null) return;
            if (!bridge.HasFreshFeedback) feedbackAnnounced = false;
            if (!feedbackAnnounced && bridge.HasFreshFeedback && !bridge.ControlArmed)
            {
                feedbackAnnounced = bridge.ProbeOrCheckFeedback();
                if (feedbackAnnounced)
                    Debug.Log(bridge.UsingRos ? bridge.RosLabel + " feedback live" :
                              bridge.UsingAbsolute ? "Shenhao PICO: fresh joint_abs feedback from ManipulatorUI"
                                                  : "Shenhao PICO: fresh joint feedback and neutral reply");
            }

            var state = controls.RawState;
            bool openMenu = controls.ShenhaoPanelPressed;
            if (openMenu)
            {
                bridge.StopControl();
                selected = 0;
                SetMenu(true);
                Debug.Log("Shenhao PICO: menu opened by controller");
            }

            // Confirm on release so A arriving before B cannot select a row during the open-menu chord.
            bool select = !state.a && confirmHeld && !openMenu && !state.b;
            if (!state.a || openMenu || state.b) confirmHeld = false;
            else if (!pressedA) confirmHeld = menu;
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
            if (!menu || Time.unscaledTime < nextDisplay) return;
            nextDisplay = Time.unscaledTime + .12f;
            RefreshText();
        }

        void LateUpdate()
        {
            if (display == null || !display.RenderIfNeeded() || displayAnnounced) return;
            displayAnnounced = true;
            Debug.Log($"Shenhao PICO {Application.version}: headset menu ready (rendered texture)");
        }

        void SelectEntry()
        {
            nextDisplay = 0;
            notice = "";
            switch (selected)
            {
                case 0:
                    if (bridge.ControlArmed) bridge.StopControl();
                    else if (!bridge.HasFreshFeedback) notice = "Wait for fresh robot feedback from the host.";
                    else if (bridge.ProbeOrCheckFeedback() && bridge.EnableControl())
                    {
                        notice = "Ready. Return, then release and hold right Grip.";
                        Debug.Log("Shenhao PICO: control enabled from headset menu");
                    }
                    else notice = "Enable failed. Activate this app and try again.";
                    break;
                case 1:
                    notice = glove.CalibrateOpen() ? "Open hand saved." : "Waiting for a complete glove sample.";
                    break;
                case 2:
                    notice = glove.CalibrateFist() ? "Fist saved." : "Record open hand first and bend fingers fully.";
                    break;
                case 3:
                    if (bridge.FollowingGlove) bridge.FollowGlove(false);
                    else if (!gripperConfigured || !bridge.ControlArmed || !glove.HasCalibration)
                        notice = "Set J5 limits, calibrate the glove and enable control.";
                    else bridge.FollowGlove(true);
                    break;
                case 4:
                case 5:
                    if (!gripperConfigured) notice = bridge.UsingRos
                        ? "Configure J5 in the Unity scene before building." : "Set J5 limits with the laptop installer.";
                    else if (!bridge.RequestGripper(selected == 5)) notice = "Enable first and turn off glove following.";
                    break;
                case 6:
                    SetMenu(false);
                    break;
            }
        }

        void SetMenu(bool visible)
        {
            menu = visible;
            if (controls != null) controls.ShenhaoPanelVisible = visible;
            bridge.HeadsetMenuOpen = visible;
            nextDisplay = 0;
            display.SetVisible(visible);
        }

        string Row(int index, string label) => selected == index ? $"<color=#71DFFC><b>>  {label}</b></color>" : "    " + label;

        void RefreshText()
        {
            string link = bridge.HasFreshFeedback ? "FEEDBACK LIVE" : "WAITING FOR FEEDBACK";
            if (bridge.UsingRos) link = bridge.RosLabel + " / " + link;
            string state = bridge.ControlArmed ? "ENABLED" : "DISABLED";
            var q = bridge.ActualPosition;
            string positions = bridge.HasFreshFeedback
                ? FormattableString.Invariant($"J1-J5  {q.J1:F1} / {q.J2:F1} / {q.J3:F1} / {q.J4:F1} / {q.J5:F1} deg")
                : bridge.UsingRos ? $"ROS host  {gateway}" :
                    (gateway.Length == 0 ? "Set gateway with Configure-PICO.cmd." : $"Gateway  {gateway}");
            display.SetText($"<b>Shenhao {Application.version}    CONTROL {state}</b>\n{link}\n{positions}\n" +
                Row(0, bridge.ControlArmed ? "Disable control" : "Enable control") + "\n" +
                Row(1, "Record open hand") + "\n" + Row(2, "Record fist") + "\n" +
                Row(3, bridge.FollowingGlove ? "Turn glove follow off" : "Turn glove follow on") + "\n" +
                Row(4, "Open gripper") + "\n" + Row(5, "Close gripper") + "\n" + Row(6, "Return to scene") + "\n" +
                (notice.Length != 0 ? notice : $"J5 limits {(gripperConfigured ? "set" : "unset")} | Glove {(glove.HasCalibration ? "calibrated" : "uncalibrated")}") +
                "\nRight stick: choose     A: confirm");
        }

        void OnDisable()
        {
            if (controls != null)
            {
                controls.RoutePanelToShenhao = false;
                controls.ShenhaoPanelVisible = false;
            }
            if (bridge) bridge.HeadsetMenuOpen = false;
            controls = null;
            display?.Dispose();
            display = null;
        }
    }
}
