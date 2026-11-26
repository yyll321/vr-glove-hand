using System.Collections.Generic;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.XR;
using CommonUsages = UnityEngine.XR.CommonUsages;

namespace UnderwaterBaseline
{
    [DisallowMultipleComponent]
    public sealed class UnderwaterSubseaValve : MonoBehaviour
    {
        [SerializeField] UnderwaterMotor motor;
        [SerializeField] Transform wheel;
        [SerializeField] Transform risingStem;
        [SerializeField] float stemClosedHeight = .64f;
        [SerializeField, Min(0)] float stemTravel = .14f;
        [SerializeField, Min(.05f)] float rimRadius = .22f;
        [SerializeField, Min(90)] float fullTravelDegrees = 720f;
        [SerializeField, Range(0, 1)] float openingFraction = .5f;

        const float DesktopTurnRate = 110f;
        static readonly List<UnderwaterSubseaValve> visibleValves = new List<UnderwaterSubseaValve>();
        static UnderwaterSubseaValve heldValve;
        bool gripWasHeld;
        Vector3 previousGrip;

        public float OpeningFraction => openingFraction;
        public bool Held => heldValve == this;
        public Transform Wheel => wheel;

        public void Configure(UnderwaterMotor source, Transform handwheel, Transform stem, float radius = .22f, float travel = .14f)
        {
            motor = source;
            wheel = handwheel;
            risingStem = stem;
            stemClosedHeight = stem.localPosition.y;
            rimRadius = radius;
            stemTravel = travel;
            ApplyPose();
        }

        // The shared right Grip drives the WA100 whenever a wheel isn't latched.
        public static bool CapturesArmGrip(UnderwaterMotor source)
        {
            return heldValve && heldValve.motor == source;
        }

        void OnEnable()
        {
            visibleValves.Add(this);
            ApplyPose();
        }

        void OnDisable()
        {
            visibleValves.Remove(this);
            ReleaseGrip();
            gripWasHeld = false;
        }

        void Update()
        {
            if (!motor || !motor.InSeabed || !wheel)
            {
                ReleaseGrip();
                gripWasHeld = false;
                return;
            }

            bool grip = motor.Controllers != null && motor.Controllers.RightGrip;
            if (motor.XrActive && motor.rightController)
                UpdateTrackedGrip(grip);
            else
                ReleaseGrip();
            gripWasHeld = grip;

            if (!Held)
                UpdateDesktop();
        }

        void UpdateTrackedGrip(bool grip)
        {
            var device = InputDevices.GetDeviceAtXRNode(XRNode.RightHand);
            if (!grip || !device.isValid || (device.TryGetFeatureValue(CommonUsages.isTracked, out bool tracked) && !tracked))
            {
                ReleaseGrip();
                return;
            }

            Vector3 handPosition = motor.rightController.position;
            var trackingOrigin = motor.rightController.parent;
            if (trackingOrigin && device.TryGetFeatureValue(CommonUsages.devicePosition, out Vector3 trackedPosition) &&
                float.IsFinite(trackedPosition.x) && float.IsFinite(trackedPosition.y) && float.IsFinite(trackedPosition.z))
                handPosition = trackingOrigin.TransformPoint(trackedPosition);
            Vector3 offset = handPosition - wheel.position;
            Vector3 onPlane = Vector3.ProjectOnPlane(offset, transform.up);
            float height = Mathf.Abs(Vector3.Dot(offset, transform.up));
            float radius = onPlane.magnitude;
            if (!Held)
            {
                if (gripWasHeld || heldValve || height > .19f || Mathf.Abs(radius - rimRadius) > .105f)
                    return;
                heldValve = this;
                previousGrip = onPlane;
                return;
            }

            if (height > .30f || radius < .07f || radius > rimRadius + .22f)
            {
                ReleaseGrip();
                return;
            }

            float turn = -Vector3.SignedAngle(previousGrip, onPlane, transform.up);
            previousGrip = onPlane;
            // Sample the signed world-plane angle so turning across 360° has
            // no jump. Large one-frame jumps are treated as tracking resets.
            if (Mathf.Abs(turn) <= 45f)
                Turn(turn);
        }

        void UpdateDesktop()
        {
            var keyboard = Keyboard.current;
            if (keyboard == null || (!keyboard.uKey.isPressed && !keyboard.iKey.isPressed))
                return;
            var camera = motor.origin.Camera.transform;
            if (!TryAimAt(camera, out float aim, out float distance)) return;
            foreach (var other in visibleValves)
            {
                if (!other || other == this || other.motor != motor ||
                    !other.TryAimAt(camera, out float otherAim, out float otherDistance)) continue;
                if (otherAim > aim || otherAim == aim && (otherDistance < distance ||
                    otherDistance == distance && other.GetInstanceID() < GetInstanceID())) return;
            }
            int direction = (keyboard.iKey.isPressed ? 1 : 0) - (keyboard.uKey.isPressed ? 1 : 0);
            Turn(direction * DesktopTurnRate * Time.unscaledDeltaTime);
        }

        bool TryAimAt(Transform camera, out float aim, out float distance)
        {
            distance = 0;
            aim = 0;
            if (!wheel) return false;
            Vector3 toWheel = wheel.position - camera.position;
            distance = toWheel.magnitude;
            if (distance > 4f || distance < .15f) return false;
            aim = Vector3.Dot(toWheel / distance, camera.forward);
            return aim >= .96f;
        }

        void ReleaseGrip()
        {
            if (Held)
                heldValve = null;
        }

        public void Turn(float openingDegrees)
        {
            if (!float.IsFinite(openingDegrees) || fullTravelDegrees <= 0)
                return;
            openingFraction = Mathf.Clamp01(openingFraction + openingDegrees / fullTravelDegrees);
            ApplyPose();
        }

        void ApplyPose()
        {
            if (wheel)
                wheel.localRotation = Quaternion.AngleAxis(-openingFraction * fullTravelDegrees, Vector3.up);
            if (risingStem)
            {
                Vector3 position = risingStem.localPosition;
                position.y = stemClosedHeight + openingFraction * stemTravel;
                risingStem.localPosition = position;
            }
        }
    }
}
