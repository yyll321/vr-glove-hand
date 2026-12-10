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

        readonly ShenhaoSpatialPose pose = new ShenhaoSpatialPose();
        ShenhaoArmController arm;
        ShenhaoGloveInput glove;
        PicoArmPoseDriver preview;
        JointValues previewFeedbackAnchor;
        Vector4 previewLocalAnchor;
        long previewFrame;
        bool wasDriving;
        bool panelOpen = true;
        bool gloveControls;
        internal bool HeadsetMenuOpen { get; set; }
        UnderwaterPicoArmPanel headsetPanel;
        string poseStatus = "等待使能";

        void Awake()
        {
            arm = GetComponent<ShenhaoArmController>();
            glove = GetComponent<ShenhaoGloveInput>();
#if UNITY_ANDROID && !UNITY_EDITOR
            headsetPanel = gameObject.AddComponent<UnderwaterPicoArmPanel>();
            headsetPanel.Initialize(this, motor, arm, glove);
#endif
        }

        void Update()
        {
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
            if (!preview)
            {
                preview = activeArm;
                preview.ResolveBindings();
                previewLocalAnchor = preview.CurrentJointAngles;
                previewFeedbackAnchor = arm.Latest.Position;
                preview.SetExternalFeedbackMode(true);
            }
            UpdatePreview();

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

        void UpdatePreview()
        {
            if (previewFrame == arm.FeedbackCount) return;
            previewFrame = arm.FeedbackCount;
            JointValues feedback = arm.Latest.Position;
            var angles = previewLocalAnchor;
            for (int i = 0; i < 4; i++)
                angles[i] += Mathf.DeltaAngle(previewFeedbackAnchor[i], feedback[i]) * previewJointSigns[i];
            preview.ApplyExternalJointFeedback(angles);
        }

        void ApplyTrackedPose(bool tracked, Vector3 position, Quaternion rotation, bool grip)
        {
            pose.PositionScale = positionScale;
            pose.MaximumOffsetMetres = maximumOffsetMetres;
            pose.LateralVerticalScale = lateralVerticalScale;
            pose.MaximumTranslationJointOffset = maximumTranslationJointOffset;
            pose.ControllerYaw = trackingYaw;
            pose.RollSign = invertWrist ? -1f : 1f;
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
            return arm.ArmMotion();
        }

        internal void StopControl()
        {
            arm.StopMotion();
            ReleasePreview();
        }

        void OnDisable()
        {
            if (!arm) return;
            ReleasePreview();
            arm.Disconnect();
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
                GUILayout.Label(arm.Status, GUILayout.Height(22));
                GUILayout.BeginHorizontal();
                if (GUILayout.Button(arm.IsListening ? "断开" : "连接反馈"))
                {
                    if (arm.IsListening) { StopControl(); arm.Disconnect(); }
                    else { arm.Connect(); arm.SendNeutralProbe(); }
                }
                if (arm.IsArmed)
                {
                    if (GUILayout.Button("停用控制")) StopControl();
                }
                else if (GUILayout.Button("使能控制")) EnableControl();
                GUILayout.EndHorizontal();
                GUILayout.Label(poseStatus, GUILayout.Height(22));
                string feedback = "等待关节反馈";
                if (arm.HasFreshFeedback)
                {
                    var q = arm.Latest.Position;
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
            GUI.enabled = arm.IsArmed && (glove.HasCalibration || arm.FollowingGlove);
            if (GUILayout.Button(arm.FollowingGlove ? "关闭跟手" : "开启跟手")) arm.FollowGlove(!arm.FollowingGlove);
            GUI.enabled = arm.IsArmed && !arm.FollowingGlove;
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("张开")) arm.RequestGripper(false);
            if (GUILayout.Button("闭合")) arm.RequestGripper(true);
            GUILayout.EndHorizontal();
            GUI.enabled = previousEnabled;
            GUILayout.Label(arm.GripStatus);
        }
    }
}
