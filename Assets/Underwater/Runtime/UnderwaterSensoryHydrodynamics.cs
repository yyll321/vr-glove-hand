using System;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.XR;

namespace UnderwaterBaseline
{
    // Xia et al. 2023 inspired hierarchy. Surface-pressure quadrature is our
    // alternative to rendered collision particles, not a reproduction of Eq. 1.
    [DefaultExecutionOrder(350)]
    public sealed class UnderwaterSensoryHydrodynamics : MonoBehaviour
    {
        public UnderwaterPresence presence;
        [Header("Natural presentation; no sensor objects or strength overlays")]
        public bool applyFreeObjectDrag = true;
        [Tooltip("Optional sensory substitution on PICO controllers, not force feedback or a suit.")]
        public bool controllerFlowFeedback = true;
        [Range(0, .3f)] public float nearMaximumAmplitude = .16f;
        [Range(0, .2f)] public float microMaximumAmplitude = .08f;
        [Min(.01f)] public float nearReferenceNewtons = 45, microReferenceNewtons = .3f;
        [Min(.01f)] public float maximumObjectAcceleration = .15f;
        [Min(1)] public float waterDensity = 1025;
        [Range(1, 30)] public float sensorHz = 20;
        public Snapshot Current { get; private set; }
        public string Status { get; private set; } = "Simulation only; waiting for active ROV";
        public int AcceptedNearPulses { get; private set; }
        public int AcceptedMicroPulses { get; private set; }
        public int RejectedPulses { get; private set; }
        public string LastTransport { get; private set; } = "not requested";
        public UnderwaterGraspTask ActiveTask { get; private set; }
        UnderwaterGraspTask[] tasks = Array.Empty<UnderwaterGraspTask>();
        UnderwaterGraspTarget[] targets = Array.Empty<UnderwaterGraspTarget>();
        UnderwaterHeadTracking head;
        UnderwaterGraspTask previousTask;
        Transform previousWrist;
        Vector3 lastWristPosition;
        float nextDiscovery, nextSample, nextNearPulse, nextMicroPulse, lastSampleTime;
        float nearEnvelope, microEnvelope;
        bool wristReady;
        static bool hooked;
        readonly Vector3[] normals = { Vector3.right, Vector3.left, Vector3.up, Vector3.down, Vector3.forward, Vector3.back };
        readonly InputDeviceCharacteristics trackedController = InputDeviceCharacteristics.Controller | InputDeviceCharacteristics.HeldInHand;
        const float SurfaceY = 10;

        [Serializable]
        public struct Snapshot
        {
            public bool valid, nearFeedbackAllowed, microFeedbackAllowed;
            public string source, stage;
            public float modelTime, nearLoadNewtons, microLoadNewtons, nearAmplitude, microAmplitude;
            public Vector3 farCurrent, nearForce, microForce, toolVelocity;
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetHook() { SceneManager.sceneLoaded -= SceneLoaded; hooked = false; }
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Bootstrap()
        {
            if (!hooked) { SceneManager.sceneLoaded += SceneLoaded; hooked = true; }
            Install();
        }
        static void SceneLoaded(Scene scene, LoadSceneMode loadMode) { Install(); }
        static void Install()
        {
            if (FindObjectOfType<UnderwaterSensoryHydrodynamics>() || !FindObjectOfType<UnderwaterPresence>() || !FindObjectOfType<UnderwaterGraspTask>()) return;
            new GameObject("Sensory hydrodynamics - hidden model and natural feedback").AddComponent<UnderwaterSensoryHydrodynamics>();
        }
        void Awake() { Discover(); }
        void Discover()
        {
            if (!presence) presence = FindObjectOfType<UnderwaterPresence>();
            tasks = FindObjectsOfType<UnderwaterGraspTask>(); targets = FindObjectsOfType<UnderwaterGraspTarget>();
            head = FindObjectOfType<UnderwaterHeadTracking>(); nextDiscovery = Time.unscaledTime + 2;
        }

        // relativeWater = water velocity minus local surface velocity, m/s.
        // Pa * m^2 gives a normal force proxy in N. Not a CFD pressure solution.
        public static Vector3 SurfaceForce(Vector3 relativeWater, Vector3 outwardNormal, float area, float rho)
        {
            if (!Finite(relativeWater) || !Finite(outwardNormal) || !float.IsFinite(area) || !float.IsFinite(rho) || outwardNormal.sqrMagnitude < .5f) return Vector3.zero;
            Vector3 n = outwardNormal.normalized;
            float incoming = Mathf.Max(0, -Vector3.Dot(relativeWater, n));
            return -n * (.5f * Mathf.Max(0, rho) * Mathf.Max(0, area) * incoming * incoming);
        }
        public static float MapAmplitude(float load, float reference, float ceiling)
        {
            if (!float.IsFinite(load) || !float.IsFinite(reference) || !float.IsFinite(ceiling)) return 0;
            return Mathf.Clamp01(ceiling) * (1 - Mathf.Exp(-Mathf.Max(0, load) / Mathf.Max(.001f, reference)));
        }
        public static bool FeedbackAllowed(bool validHead, bool trackedController, bool interactionStage, bool micro, bool freshGlove, bool contact)
        { return validHead && trackedController && !contact && (micro ? interactionStage && freshGlove : !interactionStage); }
        static bool Finite(Vector3 v) => float.IsFinite(v.x) && float.IsFinite(v.y) && float.IsFinite(v.z);

        [ContextMenu("A - Existing environment (new effects off)")]
        public void Baseline() { applyFreeObjectDrag = false; controllerFlowFeedback = false; nearEnvelope = microEnvelope = 0; }
        [ContextMenu("B - Natural object drag only")]
        public void NaturalOnly() { applyFreeObjectDrag = true; controllerFlowFeedback = false; nearEnvelope = microEnvelope = 0; }
        [ContextMenu("C - Natural drag and hierarchical controller feedback")]
        public void NaturalAndHaptics() { applyFreeObjectDrag = true; controllerFlowFeedback = true; }

        public Vector3 IntegrateBox(Vector3 centre, Quaternion rotation, Vector3 halfSize, Vector3 linearVelocity, Vector3 angularVelocity)
        {
            if (!presence) return Vector3.zero;
            Vector3 result = Vector3.zero;
            for (int i = 0; i < normals.Length; i++)
            {
                Vector3 local = normals[i], n = rotation * local;
                Vector3 offset = rotation * Vector3.Scale(local, halfSize), point = centre + offset;
                if (point.y >= SurfaceY || point.y < 0) continue;
                int axis = i / 2;
                float area = axis == 0 ? 4 * halfSize.y * halfSize.z : axis == 1 ? 4 * halfSize.x * halfSize.z : 4 * halfSize.x * halfSize.y;
                Vector3 flow = presence.CurrentAt(point, Time.time);
                Vector3 velocity = linearVelocity + Vector3.Cross(angularVelocity, offset);
                result += SurfaceForce(flow - velocity, n, area, waterDensity);
            }
            return result;
        }
        void FixedUpdate()
        {
            if (Time.unscaledTime >= nextDiscovery) Discover();
            ActiveTask = null;
            foreach (var task in tasks) if (task && task.isActiveAndEnabled && task.arm && task.arm.Motor && task.arm.Motor.InSeabed == task.arm.SeabedArea) { ActiveTask = task; break; }
            if (ActiveTask != previousTask)
            {
                nearEnvelope = microEnvelope = 0; wristReady = false; previousTask = ActiveTask;
                nextNearPulse = nextMicroPulse = Time.unscaledTime + .25f;
            }
            if (!presence || !ActiveTask)
            { Current = new Snapshot { source = "simulation_only", stage = "inactive" }; return; }
            if (applyFreeObjectDrag) ApplyDrag();
            if (Time.unscaledTime < nextSample) return;
            float dt = Mathf.Clamp(Time.unscaledTime - lastSampleTime, .001f, .2f);
            nextSample = Time.unscaledTime + 1 / Mathf.Clamp(sensorHz, 1, 30); lastSampleTime = Time.unscaledTime;
            var arm = ActiveTask.arm;
            var movement = arm.GetComponentInParent<UnderwaterRovMovement>();
            var rigidbody = movement ? movement.GetComponent<Rigidbody>() : null;
            bool valid = movement && presence.isActiveAndEnabled && Finite(movement.transform.position);
            if (!valid) { Current = new Snapshot { source = "simulation_only", stage = "no_vehicle" }; return; }
            Quaternion axes = movement.transform.rotation * movement.bodyAxesCorrection;
            Vector3 centre = movement.transform.position + axes * movement.collisionCentre;
            Vector3 vehicleVelocity = rigidbody && !rigidbody.isKinematic ? rigidbody.GetPointVelocity(centre) : movement.Velocity;
            Vector3 angular = rigidbody && !rigidbody.isKinematic ? rigidbody.angularVelocity : Vector3.zero;
            Vector3 nearForce = IntegrateBox(centre, axes, movement.collisionHalfSize, vehicleVelocity, angular);
            Vector3 toolVelocity = Vector3.zero, microForce = Vector3.zero;
            if (arm.Wrist)
            {
                if (wristReady && previousWrist == arm.Wrist) toolVelocity = (arm.Wrist.position - lastWristPosition) / dt;
                lastWristPosition = arm.Wrist.position; previousWrist = arm.Wrist; wristReady = true;
                // Exclude teleport/region/pose reset jumps from physical velocity.
                if (toolVelocity.magnitude > 2) toolVelocity = Vector3.zero;
                microForce = IntegrateBox(arm.Wrist.position, arm.Wrist.rotation, new Vector3(.045f, .025f, .07f), toolVelocity, Vector3.zero);
            }
            bool contact = arm.SurfaceContact || ActiveTask.Held;
            if (arm.Contact && arm.Contact.Haptics) contact |= arm.Contact.Haptics.ContactActive;
            bool interaction = arm.GripHeld || ActiveTask.Held;
            bool validHead = head && head.PoseValid && head.eye && head.eye.transform.position.y < SurfaceY;
            bool nearAllowed = controllerFlowFeedback && FeedbackAllowed(validHead, LeftTracked(), interaction, false, ActiveTask.GloveFresh, contact);
            bool microAllowed = controllerFlowFeedback && FeedbackAllowed(validHead, arm.ControllerTracked, interaction, true, ActiveTask.GloveFresh, contact);
            // Slew in the perceptual domain; reliability/priority gating is immediate.
            nearEnvelope = nearAllowed ? Mathf.MoveTowards(nearEnvelope, MapAmplitude(nearForce.magnitude, nearReferenceNewtons, nearMaximumAmplitude), dt * .3f) : 0;
            microEnvelope = microAllowed ? Mathf.MoveTowards(microEnvelope, MapAmplitude(microForce.magnitude, microReferenceNewtons, microMaximumAmplitude), dt * .2f) : 0;
            Current = new Snapshot { valid = valid, source = "simulation_only", stage = interaction ? "micro_manipulation" : "near_navigation", modelTime = Time.time,
                farCurrent = presence.AmbientCurrentAt(centre, Time.time), nearForce = nearForce, microForce = microForce, toolVelocity = toolVelocity,
                nearLoadNewtons = nearForce.magnitude, microLoadNewtons = microForce.magnitude,
                nearAmplitude = nearEnvelope, microAmplitude = microEnvelope, nearFeedbackAllowed = nearAllowed, microFeedbackAllowed = microAllowed };
            Status = "Simulation only | " + Current.stage + " | sensor model hidden; contact feedback has priority";
            if (!UnderwaterActionPerceptionLoop.OwnsFeedback && nearEnvelope >= .015f && Time.unscaledTime >= nextNearPulse)
            {
                nextNearPulse = Time.unscaledTime + .55f;
                var left = InputDevices.GetDeviceAtXRNode(XRNode.LeftHand);
                bool accepted = left.isValid && left.TryGetHapticCapabilities(out var caps) && caps.supportsImpulse && left.SendHapticImpulse(0, nearEnvelope, .04f);
                LastTransport = accepted ? "left flow pulse accepted" : "left impulse unavailable";
                if (accepted) AcceptedNearPulses++; else RejectedPulses++;
            }
            if (!UnderwaterActionPerceptionLoop.OwnsFeedback && microEnvelope >= .015f && Time.unscaledTime >= nextMicroPulse)
            {
                nextMicroPulse = Time.unscaledTime + .7f;
                bool accepted = Wa100ContactHaptics.SendRight(microEnvelope, .035f, out var details);
                LastTransport = details; if (accepted) AcceptedMicroPulses++; else RejectedPulses++;
            }
        }
        bool LeftTracked()
        {
            var device = InputDevices.GetDeviceAtXRNode(XRNode.LeftHand);
            return device.isValid && (device.characteristics & trackedController) != 0 && device.TryGetFeatureValue(CommonUsages.isTracked, out bool tracked) && tracked;
        }
        void ApplyDrag()
        {
            foreach (var target in targets)
            {
                if (!target || !target.isActiveAndEnabled || target.seabed != ActiveTask.arm.SeabedArea || target.Held || target.Delivered || !target.Body || target.Body.isKinematic || target.Body.IsSleeping() || !target.Shape || !target.Shape.enabled) continue;
                var existing = target.GetComponent<UnderwaterHydrodynamics>();
                if (existing && existing.isActiveAndEnabled && existing.applyForces) continue;
                var body = target.Body; var shape = target.Shape;
                Vector3 half = Vector3.Scale(shape.size * .5f, shape.transform.lossyScale);
                half = new Vector3(Mathf.Abs(half.x), Mathf.Abs(half.y), Mathf.Abs(half.z));
                Vector3 force = IntegrateBox(shape.transform.TransformPoint(shape.center), shape.transform.rotation, half, body.velocity, body.angularVelocity);
                body.AddForce(Vector3.ClampMagnitude(force, Mathf.Max(0, body.mass) * Mathf.Max(0, maximumObjectAcceleration)), ForceMode.Force);
            }
        }
        void OnDisable()
        {
            nearEnvelope = microEnvelope = 0; wristReady = false;
            Current = new Snapshot { source = "simulation_only", stage = "disabled" };
            Status = "Disabled; original interaction and head tracking retained";
        }
    }
}
