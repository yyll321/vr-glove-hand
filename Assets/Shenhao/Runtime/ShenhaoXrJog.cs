using System;
using UnityEngine;
using UnityEngine.XR;
#if ENABLE_INPUT_SYSTEM
using UnityEngine.InputSystem.Controls;
using UnityEngine.InputSystem.XR;
#endif

namespace Shenhao
{
    // Only samples input. The scene chooses the source and submits commands to the arm controller.
    public sealed class ShenhaoXrJog : IDisposable
    {
        const float Deadzone = 0.18f;
        const float GripThreshold = 0.55f;

        enum Backend { None, UnityXr, InputSystem }
        Backend backend;
        InputDevice previousLeftXr;
        InputDevice previousRightXr;
#if ENABLE_INPUT_SYSTEM
        int previousLeftInputId;
        int previousRightInputId;
#endif
        bool releasedAtCenter;
        bool engaged;

        public bool DevicesReady { get; private set; }
        public string Status { get; private set; } = "等待双手柄";

        // Returns ownership while the right grip is engaged, including centered sticks.
        // The caller clears its motion request as soon as ownership is relinquished.
        public bool Read(bool canDrive, out Vector3 axes, out float wrist)
        {
            axes = Vector3.zero;
            wrist = 0;
            Backend source = Backend.UnityXr;
            InputDevice leftXr = InputDevices.GetDeviceAtXRNode(XRNode.LeftHand);
            InputDevice rightXr = InputDevices.GetDeviceAtXRNode(XRNode.RightHand);
            bool pairChanged = !previousLeftXr.Equals(leftXr) || !previousRightXr.Equals(rightXr);
            bool valid = TryReadUnityXr(leftXr, rightXr, out Vector2 left, out Vector2 right, out bool grip);
            if (valid)
            {
                previousLeftXr = leftXr;
                previousRightXr = rightXr;
            }
#if ENABLE_INPUT_SYSTEM
            else
            {
                source = Backend.InputSystem;
                valid = TryReadInputSystem(out left, out right, out grip, out int currentLeft, out int currentRight);
                pairChanged = previousLeftInputId != currentLeft || previousRightInputId != currentRight;
                previousLeftInputId = currentLeft;
                previousRightInputId = currentRight;
            }
#endif
            DevicesReady = valid && ValidStick(left) && ValidStick(right);
            if (!DevicesReady)
            {
                Reset();
                Status = "等待双手柄有效输入";
                return false;
            }

            if (backend != source || pairChanged)
            {
                Reset();
                backend = source;
            }

            if (!canDrive)
            {
                Reset();
                Status = "双手柄在线 · 等待使能";
                return false;
            }

            Vector3 filteredAxes = new Vector3(Filter(left.x), Filter(left.y), Filter(right.x));
            float filteredWrist = Filter(right.y);
            bool centered = filteredAxes.x == 0 && filteredAxes.y == 0 && filteredAxes.z == 0 && filteredWrist == 0;
            if (!grip)
            {
                engaged = false;
                releasedAtCenter = centered;
                Status = centered ? "双手柄就绪 · 按住右手握持键" : "摇杆回中后按住右手握持键";
                return false;
            }

            if (!engaged && (!releasedAtCenter || !centered))
            {
                // A grip press with a deflected stick cannot start later in that same press.
                releasedAtCenter = false;
                Status = "松开右手握持键、摇杆回中后重按";
                return false;
            }

            engaged = true;
            axes = filteredAxes;
            wrist = filteredWrist;
            Status = centered ? "手柄已接管 · 摇杆居中" : "手柄点动中";
            return true;
        }

        public void Reset()
        {
            engaged = false;
            releasedAtCenter = false;
        }

        public void Dispose() => Reset();

        static float Filter(float value)
        {
            float magnitude = Mathf.Abs(value);
            return magnitude <= Deadzone ? 0 : Mathf.Sign(value) * Mathf.Clamp01((magnitude - Deadzone) / (1 - Deadzone));
        }

        static bool ValidStick(Vector2 value) => ValidAxis(value.x) && ValidAxis(value.y);

        // A bounded comparison rejects NaN and infinities as well as malformed samples.
        static bool ValidAxis(float value) => value >= -1.05f && value <= 1.05f;

        static bool TryReadUnityXr(InputDevice leftHand, InputDevice rightHand, out Vector2 left, out Vector2 right, out bool grip)
        {
            left = right = default;
            grip = false;
            if (!XrTracked(leftHand) || !XrTracked(rightHand) || leftHand.Equals(rightHand) ||
                !leftHand.TryGetFeatureValue(CommonUsages.primary2DAxis, out left) ||
                !rightHand.TryGetFeatureValue(CommonUsages.primary2DAxis, out right))
                return false;

            bool hasButton = rightHand.TryGetFeatureValue(CommonUsages.gripButton, out bool pressed);
            bool hasAxis = rightHand.TryGetFeatureValue(CommonUsages.grip, out float amount) && ValidAxis(amount);
            grip = (hasButton && pressed) || (hasAxis && amount >= GripThreshold);
            return hasButton || hasAxis;
        }

        static bool XrTracked(InputDevice device) => device.isValid &&
            (!device.TryGetFeatureValue(CommonUsages.isTracked, out bool tracked) || tracked);

#if ENABLE_INPUT_SYSTEM
        static bool TryReadInputSystem(out Vector2 left, out Vector2 right, out bool grip, out int leftDevice, out int rightDevice)
        {
            left = right = default;
            grip = false;
            XRController leftHand = XRController.leftHand;
            XRController rightHand = XRController.rightHand;
            leftDevice = leftHand?.deviceId ?? 0;
            rightDevice = rightHand?.deviceId ?? 0;
            if (!InputSystemTracked(leftHand) || !InputSystemTracked(rightHand) || leftDevice == rightDevice)
                return false;

            // Both PICO device layouts use thumbstick/gripPressed, with XR aliases.
            Vector2Control leftStick = FindStick(leftHand);
            Vector2Control rightStick = FindStick(rightHand);
            ButtonControl button = rightHand.TryGetChildControl<ButtonControl>("gripPressed") ??
                rightHand.TryGetChildControl<ButtonControl>("gripButton");
            AxisControl gripAxis = rightHand.TryGetChildControl<AxisControl>("grip");
            float amount = gripAxis?.ReadValue() ?? float.NaN;
            bool hasAxis = ValidAxis(amount);
            if (leftStick == null || rightStick == null || (button == null && !hasAxis))
                return false;

            left = leftStick.ReadValue();
            right = rightStick.ReadValue();
            grip = (button != null && button.isPressed) || (hasAxis && amount >= GripThreshold);
            return true;
        }

        static bool InputSystemTracked(XRController device) => device != null && device.added && device.enabled &&
            device.isTracked != null && device.isTracked.isPressed;

        static Vector2Control FindStick(XRController device) => device.TryGetChildControl<Vector2Control>("thumbstick") ??
            device.TryGetChildControl<Vector2Control>("primary2DAxis");
#endif
    }
}
