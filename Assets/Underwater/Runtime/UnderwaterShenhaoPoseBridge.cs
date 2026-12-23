using Shenhao;
using UnityEngine;
using UnityEngine.XR;

namespace UnderwaterBaseline
{
    [DisallowMultipleComponent]
    [RequireComponent(typeof(ShenhaoArmController), typeof(ShenhaoGloveInput))]
    [DefaultExecutionOrder(-10)]
    public sealed class UnderwaterShenhaoPoseBridge : MonoBehaviour
    {
        [SerializeField] UnderwaterMotor motor;
        [SerializeField] PicoArmPoseDriver poolArm;
        [SerializeField] PicoArmPoseDriver seabedArm;
        [SerializeField, Range(0.005f, 1.5f)] float positionScale = 0.065f;
        [SerializeField, Range(0.001f, 0.25f)] float maximumOffsetMetres = 0.012f;
        [SerializeField, Range(0.25f, 4f)] float lateralVerticalScale = 2f;
        [SerializeField, Range(0.5f, 180f)] float maximumTranslationJointOffset = 4f;
        [SerializeField, Range(-180f, 180f)] float trackingYaw;
        [SerializeField] bool invertWrist;
        [SerializeField] Vector4 previewJointSigns = Vector4.one;
        [Header("ManipulatorUI joint_abs")]
        [SerializeField] bool useManipulatorAbsolute;
        [SerializeField] string manipulatorGateway = "127.0.0.1";
        [SerializeField] int manipulatorCommandPort = ShenhaoJointAbsoluteInput.DefaultPort;
        [SerializeField] int manipulatorFeedbackPort = ShenhaoJointFeedbackReceiver.DefaultPort;
        [Header("ROS1 (overrides ManipulatorUI and legacy UDP)")]
        [SerializeField] bool useRosTcp;
        [SerializeField] string rosHost = "127.0.0.1";
        [SerializeField] int rosPort = 10000;
        [SerializeField] ShenhaoJointFeedbackReceiver.RosMode rosMode;
        [Header("Absolute gripper calibration (degrees)")]
        [SerializeField] bool configureAbsoluteGripper;
        [SerializeField] float absoluteGripperOpenDegrees;
        [SerializeField] float absoluteGripperClosedDegrees;

        readonly ShenhaoSpatialPose pose = new ShenhaoSpatialPose();
        ShenhaoArmController arm;
        ShenhaoGloveInput glove;
        ShenhaoJointAbsoluteInput absolute;
        PicoArmPoseDriver preview;
        JointValues previewFeedbackAnchor;
        Vector4 previewLocalAnchor;
        long previewFrame;
        bool wasDriving;
        bool panelOpen = true;
        bool gloveControls;
        internal bool HeadsetMenuOpen { get; set; }
        internal bool UsingAbsolute => absolute != null;
        internal bool UsingRos => useRosTcp;
        internal string RosHost => rosHost;
        internal string RosLabel => $"ROS-TCP {rosMode}";
        internal bool AbsoluteGripperConfigured { get; private set; }
        internal bool IsListening => absolute ? absolute.IsListening : arm.IsListening;
        internal bool HasFreshFeedback => absolute ? absolute.HasFreshFeedback : arm.HasFreshFeedback;
        internal bool ControlArmed => absolute ? absolute.IsArmed : arm.IsArmed;
        internal bool FollowingGlove => absolute ? absolute.FollowingGlove : arm.FollowingGlove;
        internal JointValues ActualPosition => absolute
            ? absolute.TryGetFeedback(out var sample) ? sample.Position : default
            : arm.Latest.Position;
        UnderwaterPicoArmPanel headsetPanel;
        string poseStatus = "等待使能";

        void Awake()
        {
            arm = GetComponent<ShenhaoArmController>();
            glove = GetComponent<ShenhaoGloveInput>();
            if (useRosTcp || useManipulatorAbsolute)
            {
                arm.enabled = false;
                absolute = GetComponent<ShenhaoJointAbsoluteInput>();
                if (!absolute) absolute = gameObject.AddComponent<ShenhaoJointAbsoluteInput>();
                if (configureAbsoluteGripper)
                    AbsoluteGripperConfigured = absolute.SetGripperTravel(absoluteGripperOpenDegrees, absoluteGripperClosedDegrees);
            }
#if UNITY_ANDROID && !UNITY_EDITOR
            headsetPanel = gameObject.AddComponent<UnderwaterPicoArmPanel>();
            headsetPanel.Initialize(this, motor, glove);
#endif
        }

        void Update()
        {
            if (absolute)
            {
                UpdateAbsolute();
                return;
            }
            if (!arm.IsArmed || !arm.HasFreshFeedback)
            {
                ReleasePreview();
                poseStatus = "等待使能 · 场景机械臂使用本地控制";
                return;
            }

            var activeArm = CurrentPreview();
            if (!activeArm || (preview && preview != activeArm))
            {
                StopControl();
                return;
            }
            UpdatePreview(activeArm, arm.Latest.Position, arm.FeedbackCount);

            if (HeadsetMenuOpen)
            {
                CancelPose();
                return;
            }

            if (UnderwaterSubseaValve.CapturesArmGrip(motor))
            {
                CancelPose();
                poseStatus = "右手正在操作阀门 · 松开握持键后重新接管";
                return;
            }
            bool tracked = TryReadRightHand(out Vector3 position, out Quaternion rotation, out bool grip);
            ApplyTrackedPose(tracked, position, rotation, grip);
        }

        void UpdateAbsolute()
        {
            var activeArm = CurrentPreview();
            if (!activeArm || (preview && preview != activeArm))
            {
                StopControl();
                ReleasePreview();
                return;
            }
            if (absolute.TryGetFeedback(out var sample))
                UpdatePreview(activeArm, sample.Position, sample.Sequence);
            if (!absolute.IsArmed) return;

            bool armAllowed = !HeadsetMenuOpen && !UnderwaterSubseaValve.CapturesArmGrip(motor);
            bool tracked = TryReadRightHand(out Vector3 position, out Quaternion rotation, out bool grip);
            ConfigurePose();
            absolute.ApplyPose(pose, glove, tracked, position, rotation, grip, armAllowed);
            poseStatus = absolute.Status;
        }

        void UpdatePreview(PicoArmPoseDriver selected, JointValues feedback, long feedbackSequence)
        {
            if (!preview)
            {
                preview = selected;
                preview.ResolveBindings();
                previewLocalAnchor = preview.CurrentJointAngles;
                previewFeedbackAnchor = feedback;
                preview.SetExternalFeedbackMode(true);
            }
            if (previewFrame == feedbackSequence) return;
            previewFrame = feedbackSequence;
            var angles = previewLocalAnchor;
            for (int i = 0; i < 4; i++)
                angles[i] += Mathf.DeltaAngle(previewFeedbackAnchor[i], feedback[i]) * previewJointSigns[i];
            preview.ApplyExternalJointFeedback(angles);
        }

        void ConfigurePose()
        {
            pose.PositionScale = positionScale;
            pose.MaximumOffsetMetres = maximumOffsetMetres;
            pose.LateralVerticalScale = lateralVerticalScale;
            pose.MaximumTranslationJointOffset = maximumTranslationJointOffset;
            pose.ControllerYaw = trackingYaw;
            pose.RollSign = invertWrist ? -1f : 1f;
            pose.ControllerAnchorFrame = useRosTcp;
        }

        void ApplyTrackedPose(bool tracked, Vector3 position, Quaternion rotation, bool grip)
        {
            ConfigurePose();
            bool valid = pose.Read(tracked, position, rotation, grip, arm.Latest.Position,
                out Vector3 axes, out float wrist);
            poseStatus = pose.Status;
            bool request = valid && (axes.sqrMagnitude > 0 || wrist != 0);
            if (request)
                wasDriving = arm.RequestJointVelocity(axes, wrist);
            else if (wasDriving)
            {
                arm.CancelArmJog();
                wasDriving = false;
            }
        }

        PicoArmPoseDriver CurrentPreview() => !motor ? null : motor.InSeabed ? seabedArm : poolArm;

        void CancelPose()
        {
            pose.Invalidate();
            if (wasDriving) arm.CancelArmJog();
            wasDriving = false;
        }

        void ReleasePreview()
        {
            CancelPose();
            if (preview) preview.SetExternalFeedbackMode(false);
            preview = null;
            previewFrame = 0;
        }

        internal bool EnableControl()
        {
            if (!CurrentPreview()) return false;
            pose.Invalidate();
            return absolute ? absolute.Arm() : arm.ArmMotion();
        }

        internal bool ConnectPico(string gateway)
        {
            if (useRosTcp) return absolute.ConnectRos(rosHost, rosPort, rosMode);
            return absolute ? absolute.Connect(gateway, manipulatorCommandPort, manipulatorFeedbackPort)
                            : arm.ConnectLanRelay(gateway);
        }

        internal bool ProbeOrCheckFeedback() => absolute ? absolute.HasFreshFeedback : arm.SendNeutralProbe();

        internal bool SetGripperTravel(float opened, float closed) => absolute
            ? absolute.SetGripperTravel(opened, closed)
            : arm.SetGripperTravel(opened, closed);

        internal void FollowGlove(bool enable)
        {
            if (absolute) absolute.FollowGlove(enable);
            else arm.FollowGlove(enable);
        }

        internal bool RequestGripper(bool close) => absolute ? absolute.RequestGripper(close) : arm.RequestGripper(close);

        internal void StopControl()
        {
            if (absolute)
            {
                pose.Invalidate();
                if (absolute.IsArmed) absolute.Disarm();
                return;
            }
            arm.StopMotion();
            ReleasePreview();
        }

        void OnDisable()
        {
            if (!arm) return;
            ReleasePreview();
            if (absolute) absolute.Disconnect();
            else arm.Disconnect();
        }

        static bool TryReadRightHand(out Vector3 position, out Quaternion rotation, out bool grip)
        {
            var xr = InputDevices.GetDeviceAtXRNode(XRNode.RightHand);
            position = default;
            rotation = default;
            grip = false;
            if (xr.isValid && xr.TryGetFeatureValue(CommonUsages.isTracked, out bool tracked) && tracked &&
                xr.TryGetFeatureValue(CommonUsages.devicePosition, out position) &&
                xr.TryGetFeatureValue(CommonUsages.deviceRotation, out rotation))
            {
                if (xr.TryGetFeatureValue(CommonUsages.gripButton, out grip) && grip) return true;
                if (xr.TryGetFeatureValue(CommonUsages.grip, out float amount))
                {
                    grip = amount >= 0.60f;
                    return true;
                }
                if (xr.TryGetFeatureValue(CommonUsages.gripButton, out grip)) return true;
            }

#if ENABLE_INPUT_SYSTEM
            var action = UnityEngine.InputSystem.XR.XRController.rightHand;
            var analog = action?.TryGetChildControl<UnityEngine.InputSystem.Controls.AxisControl>("grip");
            var button = action?.TryGetChildControl<UnityEngine.InputSystem.Controls.ButtonControl>("gripPressed");
            if (action != null && action.isTracked.isPressed && (analog != null || button != null))
            {
                position = action.devicePosition.ReadValue();
                rotation = action.deviceRotation.ReadValue();
                grip = (button != null && button.isPressed) || (analog != null && analog.ReadValue() >= 0.60f);
                return true;
            }
#endif
            return false;
        }

        void OnGUI()
        {
            if (!arm || headsetPanel) return;
            float width = Mathf.Min(354, Screen.width - 16);
            GUILayout.BeginArea(new Rect(Screen.width - width - 8, 8, width, Screen.height - 16));
            GUILayout.BeginVertical(GUI.skin.box);
            if (GUILayout.Button(panelOpen ? "Shenhao 机械臂  ▾" : "Shenhao 机械臂  ▸")) panelOpen = !panelOpen;
            if (panelOpen)
            {
                GUILayout.Label(absolute ? absolute.FeedbackStatus : arm.Status, GUILayout.Height(22));
                GUILayout.BeginHorizontal();
                if (GUILayout.Button(IsListening ? "断开" : "连接反馈"))
                {
                    if (absolute)
                    {
                        ReleasePreview();
                        if (absolute.IsListening) absolute.Disconnect();
                        else ConnectPico(manipulatorGateway);
                    }
                    else if (arm.IsListening) { StopControl(); arm.Disconnect(); }
                    else { arm.Connect(); arm.SendNeutralProbe(); }
                }
                if (ControlArmed)
                {
                    if (GUILayout.Button("停用控制")) StopControl();
                }
                else if (GUILayout.Button("使能控制")) EnableControl();
                GUILayout.EndHorizontal();
                GUILayout.Label(absolute ? absolute.Status : poseStatus, GUILayout.Height(22));
                string feedback = "等待关节反馈";
                if (HasFreshFeedback)
                {
                    var q = ActualPosition;
                    feedback = $"J1–J5 (°)  {q.J1:F1}   {q.J2:F1}   {q.J3:F1}   {q.J4:F1}   {q.J5:F1}";
                }
                GUILayout.Label(feedback, GUILayout.Height(22), GUILayout.Width(width - 14));
                if (GUILayout.Button(gloveControls ? "收起夹爪与手套" : "夹爪与手套")) gloveControls = !gloveControls;
                if (gloveControls) DrawGripper();
            }
            GUILayout.EndVertical();
            GUILayout.EndArea();
        }

        void DrawGripper()
        {
            GUILayout.Label(glove.ReceiverStatus);
            GUILayout.Label(glove.Status);
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("记录张手")) glove.CalibrateOpen();
            if (GUILayout.Button("记录握拳")) glove.CalibrateFist();
            GUILayout.EndHorizontal();
            bool previousEnabled = GUI.enabled;
            GUI.enabled = ControlArmed && (glove.HasCalibration || FollowingGlove);
            if (GUILayout.Button(FollowingGlove ? "关闭跟手" : "开启跟手")) FollowGlove(!FollowingGlove);
            GUI.enabled = ControlArmed && !FollowingGlove;
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("张开")) RequestGripper(false);
            if (GUILayout.Button("闭合")) RequestGripper(true);
            GUILayout.EndHorizontal();
            GUI.enabled = previousEnabled;
            if (!absolute) GUILayout.Label(arm.GripStatus);
        }
    }
}
