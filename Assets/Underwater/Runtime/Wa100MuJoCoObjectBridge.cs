using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Text;
using UnityEngine;

namespace UnderwaterBaseline
{
    [DefaultExecutionOrder(240)]
    [DisallowMultipleComponent]
    public sealed class Wa100MuJoCoObjectBridge : MonoBehaviour
    {
        public const int Port = 5560;
        public const double TimeoutSeconds = 0.2;
        const string Protocol = "wa100-objects-v1";
        const double SendPeriod = 1.0 / 50;
        const int MaxPacketBytes = 8192;
        // 安装法兰偏置 in unscaled base_link coordinates, matching the palm visual mount.
        static readonly Vector3 PalmFlangeOffset = new Vector3(-0.0048f, 0.0626f, 0f);
        static readonly string[] ActiveNames =
        {
            "Thumb_J1_Yaw", "Thumb_J2", "Index_Finger_J1",
            "Middle_Finger_J1", "Ring_Finger_J1", "Little_Finger_J1"
        };
        static readonly int[] ActiveStateIndices = { 0, 1, 3, 5, 7, 9 };
        public enum PinchMode { Automatic, Free, Personal, Wearing, Session }
        public GlovePinchGuide SessionGuide { get; private set; } = new GlovePinchGuide(sessionOnly: true);
        public void ResetSessionGuide() => SessionGuide = new GlovePinchGuide(sessionOnly: true);
        public long DisplayGloveUs { get; private set; }
        public long LastGloveUs => outgoing?.glove_rx_us ?? 0;
        public float[] LastGloveAngles => outgoing?.glove_angles_deg;
        public bool WearingReady { get; private set; }
        public float WearingWeight { get; private set; }
        public PinchMode GuideMode { get; set; }
        public static GlovePinchGuide NewGuide(bool loadSaved = true) =>
            new GlovePinchGuide(System.IO.Path.Combine(Application.persistentDataPath, "GlovePinch"), loadSaved);
        GlovePinchGuide guide;
        public GlovePinchGuide Guide => guide ??= NewGuide();
        public void ResetGuide() => guide = NewGuide(false);

        [SerializeField] UnderwaterGraspTask[] tasks;
        [SerializeField] bool sharedHandRequested;
        public bool SharedHandRequested { get => sharedHandRequested; set => sharedHandRequested = value; }
        public bool ContinuousRetargetRequested { get; set; }
        public bool SharedHandVisible => handView?.Active == true;
        public bool SharedHandFeedbackFresh => SharedHandVisible && !timedOut;
        public bool TrackingGlove { get; private set; }
        public long SimStep { get; private set; }
        public float MaxDisplayErrorDegrees { get; private set; }
        public double GloveToDisplayMs { get; private set; } = double.NaN;
        public IReadOnlyList<float> RequestedUnityDegrees => requestedDegrees;
        public IReadOnlyList<float> DisplayedUnityDegrees => displayedDegrees;
        public UnderwaterGraspTask CurrentTask => ActiveTask();
        public string RetargetStatus { get; private set; }
        public string LastPacketIssue { get; private set; }
        public float PinchProgress { get; private set; }
        public float PadGapMetres { get; private set; }
        public float DistalGapMetres { get; private set; }
        public bool TipContact { get; private set; }
        public bool HasPinchTrial => pinchTrialView;
        public float TrialLiftMetres { get; private set; }
        public float TrialThumbNewtons { get; private set; }
        public float TrialIndexNewtons { get; private set; }

        [Serializable] sealed class WirePose
        {
            public Vector3 position;
            public Quaternion quaternion;

            public void Read(Transform source)
            {
                position = source.position;
                quaternion = source.rotation;
            }

            public bool Valid => Finite(position) && Mathf.Abs(Quaternion.Dot(quaternion, quaternion) - 1f) < 0.01f;
        }

        [Serializable] sealed class ObjectRegistration
        {
            public string id;
            public WirePose pose = new WirePose();
            public Vector3 size_m, center_m;
            public float mass_kg;
        }

        [Serializable] sealed class HandFrame
        {
            public string protocol = Protocol, session, glove_role;
            public string hand_control = "unity";
            public int sequence;
            public float[] qpos = new float[ActiveNames.Length];
            public float[] target_rad = new float[ActiveNames.Length];
            public float[] glove_angles_deg;
            public bool use_pinch_signal;
            public bool free_thumb;
            public bool wearing_guide;
            public float pinch_signal;
            public float thumb_opposition, thumb_flexion, thumb_confidence;
            public long glove_rx_us, unity_tx_us;
            public WirePose wrist = new WirePose(), palm = new WirePose();
            public Vector3 palm_flange_position_m, thumb_mount_offset_m;
            public float floor_y_m, hand_scale;
            public ObjectRegistration[] objects;
        }

        [Serializable] sealed class ObjectState
        {
            public string id;
            public WirePose pose;
            // Thumb, index, middle, ring, little. Per object, newtons.
            public float[] contact_n;
        }

        [Serializable] sealed class PinchTrialState
        {
            public WirePose pose;
            public Vector3 waist_size_m, rim_size_m;
            public float lift_m, thumb_n, index_n;

            public bool Valid => pose != null && pose.Valid && ValidSize(waist_size_m) && ValidSize(rim_size_m) &&
                float.IsFinite(lift_m) && float.IsFinite(thumb_n) && thumb_n >= 0 &&
                float.IsFinite(index_n) && index_n >= 0;

            static bool ValidSize(Vector3 size) => Finite(size) && size.x > 0 && size.y > 0 && size.z > 0 &&
                size.x < 1 && size.y < 1 && size.z < 1;
        }

        [Serializable] sealed class ObjectFrame
        {
            public string protocol, session, retarget_status;
            public double sim_time;
            public long sent_utc_us, sim_step, glove_rx_us, unity_tx_us;
            public int sequence;
            public bool tracking;
            public WirePose palm;
            public float[] hand_qpos_rad;
            public float[] hand_target_rad;
            public float pinch_progress, pad_gap_m, distal_gap_m;
            public bool tip_contact;
            public bool wearing_ready;
            public float wearing_weight;
            public bool has_thumb_root;
            public Vector3 thumb_root_position_m;
            public ObjectState[] objects;
            public PinchTrialState pinch_trial;
        }

        readonly List<UnderwaterGraspTarget> selection = new List<UnderwaterGraspTarget>();
        readonly Wa100UdexRealArticulationMapper.JointMapping[] bindings =
            new Wa100UdexRealArticulationMapper.JointMapping[ActiveNames.Length];
        readonly float[] requestedDegrees = new float[ActiveNames.Length];
        readonly float[] displayedDegrees = new float[Wa100MuJoCoHandView.JointNames.Length];
        UnderwaterGraspTask boundTask;
        UnderwaterGraspTarget[] boundTargets;
        Wa100UdexRealArticulationMapper pausedMapper;
        Wa100MuJoCoHandView handView;
        GameObject pinchTrialView;
        readonly Transform[] trialPieces = new Transform[3];
        Transform palm;
        HandFrame outgoing;
        UdpClient socket;
        IPEndPoint from;
        double nextSend, lastReceived, nextTimingLog, lastSimTime;
        bool timedOut, boundSharedHand, boundContinuousRetarget;

        void LateUpdate()
        {
            var task = ActiveTask();
            // Personal calibration only needs local glove frames. It also
            // works before binding objects or starting the physics process.
            if ((GuideMode == PinchMode.Personal || GuideMode == PinchMode.Session) && task && task.glove && task.glove.Network &&
                (!boundContinuousRetarget || socket == null))
            {
                var mapper = task.glove;
                string role = string.IsNullOrEmpty(mapper.CharacterName) ? Guide.Role : mapper.CharacterName;
                if (mapper.Network.TryGetAngleSnapshot(role, GlovePinchGuide.RightKeys, out var raw,
                        out var resolved, out var utc) && DateTimeOffset.TryParse(utc, out var stamp))
                {
                    if (Guide.Role != null && Guide.Role != resolved) guide = NewGuide();
                    ObserveGuide(resolved, (stamp.UtcDateTime.Ticks - DateTime.UnixEpoch.Ticks) / 10, raw);
                }
            }
            selection.Clear();
            if (task && task.targets != null)
                foreach (var target in task.targets)
                    if (target && target.isActiveAndEnabled && target.Mode == UnderwaterGraspTarget.DriveMode.MuJoCo)
                        selection.Add(target);

            if (!SameSelection(task)) Bind(task);
            if (socket == null) return;

            if (boundSharedHand)
            {
                double tick = Time.realtimeSinceStartupAsDouble;
                if (tick >= nextSend)
                {
                    SendHandPose();
                    nextSend = Math.Max(nextSend + SendPeriod, tick);
                }
                handView.HoldPose();
            }
            ReceiveObjectPoses();
            if (!timedOut && Time.realtimeSinceStartupAsDouble - lastReceived >= TimeoutSeconds)
            {
                timedOut = true;
                TrackingGlove = false;
                Debug.LogWarning(boundSharedHand
                    ? "[WA100 MuJoCo] No shared pose for 200 ms. Holding last hand and object poses."
                    : "[WA100 MuJoCo objects] No object frame for 200 ms. Holding last object pose.", this);
            }
        }

        // Read actual joint coordinates on physics ticks. Pace the stream
        // independently because the scene can select a different physics rate.
        void FixedUpdate()
        {
            if (boundSharedHand || socket == null || !boundTask || !boundTask.arm || !boundTask.arm.Motor ||
                boundTask.arm.Motor.InSeabed != boundTask.arm.SeabedArea) return;
            double tick = Time.fixedUnscaledTimeAsDouble;
            if (tick < nextSend) return;
            SendHandPose();
            nextSend = Math.Max(nextSend + SendPeriod, tick);
        }

        UnderwaterGraspTask ActiveTask()
        {
            if (tasks == null) return null;
            foreach (var task in tasks)
                if (task && task.isActiveAndEnabled && task.arm && task.arm.Motor &&
                    task.arm.Motor.InSeabed == task.arm.SeabedArea)
                    return task;
            return null;
        }

        bool SameSelection(UnderwaterGraspTask task)
        {
            if (boundTask != task || boundSharedHand != sharedHandRequested ||
                boundContinuousRetarget != (sharedHandRequested && ContinuousRetargetRequested) ||
                boundTargets == null || boundTargets.Length != selection.Count) return false;
            for (int i = 0; i < selection.Count; i++)
                if (boundTargets[i] != selection[i]) return false;
            return true;
        }

        void Bind(UnderwaterGraspTask task)
        {
            CloseLink();
            boundTask = task;
            boundSharedHand = sharedHandRequested;
            boundContinuousRetarget = boundSharedHand && ContinuousRetargetRequested;
            boundTargets = selection.ToArray();
            if (boundTargets.Length == 0) return;

            if (!task.glove || !task.arm.Wrist || task.glove.JointMappings == null)
            {
                Debug.LogError("[WA100 MuJoCo objects] Missing scene wrist or WA100 bindings.", this);
                return;
            }
            if (boundSharedHand && (!task.glove.MatchHandDriverAngles || !task.glove.isActiveAndEnabled ||
                Array.Exists(task.targets, target => target && target.isActiveAndEnabled &&
                    target.Mode != UnderwaterGraspTarget.DriveMode.MuJoCo)))
            {
                Debug.LogError("[WA100 MuJoCo] Shared mode needs the HandDriver mapper and all active task targets set to MuJoCo.", this);
                return;
            }
            for (int i = 0; i < ActiveNames.Length; i++)
            {
                var binding = Array.Find(task.glove.JointMappings, m => m != null && m.JointName == ActiveNames[i]);
                if (binding == null || !binding.Joint || binding.Joint.dofCount != 1)
                {
                    Debug.LogError("[WA100 MuJoCo objects] Missing hinge " + ActiveNames[i], this);
                    return;
                }
                bindings[i] = binding;
            }
            palm = null;
            foreach (var body in task.glove.GetComponentsInChildren<ArticulationBody>(true))
                if (body.name == "base_link") { palm = body.transform; break; }
            if (!palm)
            {
                Debug.LogError("[WA100 MuJoCo objects] Missing WA100 base_link.", this);
                return;
            }

            var palmScale = palm.lossyScale;
            outgoing = new HandFrame
            {
                session = Guid.NewGuid().ToString("N"),
                hand_control = boundContinuousRetarget ? "mujoco-retarget" : boundSharedHand ? "mujoco" : "unity",
                objects = new ObjectRegistration[boundTargets.Length],
                floor_y_m = float.PositiveInfinity,
                hand_scale = (Mathf.Abs(palmScale.x) + Mathf.Abs(palmScale.y) + Mathf.Abs(palmScale.z)) / 3,
                // The thumb mount has a different scene offset from the four fingers.
                // Express its pivot relative to the flange in scaled palm-local metres.
                thumb_mount_offset_m = Quaternion.Inverse(palm.rotation) *
                    (bindings[0].Joint.transform.position - palm.TransformPoint(PalmFlangeOffset))
            };
            var ids = new HashSet<string>(StringComparer.Ordinal);
            for (int i = 0; i < boundTargets.Length; i++)
            {
                var target = boundTargets[i];
                if (string.IsNullOrWhiteSpace(target.targetId) || !ids.Add(target.targetId))
                {
                    Debug.LogError("[WA100 MuJoCo objects] Each participating target needs a unique targetId.", this);
                    return;
                }
                var scale = target.Shape.transform.lossyScale;
                var size = Vector3.Scale(target.Shape.size,
                    new Vector3(Mathf.Abs(scale.x), Mathf.Abs(scale.y), Mathf.Abs(scale.z)));
                var center = Vector3.Scale(target.Shape.center, scale);
                outgoing.objects[i] = new ObjectRegistration
                {
                    id = target.targetId, size_m = size, center_m = center, mass_kg = target.Body.mass
                };
                outgoing.floor_y_m = Mathf.Min(outgoing.floor_y_m, target.InitialPosition.y + center.y - size.y * 0.5f);
            }

            try
            {
                socket = new UdpClient(AddressFamily.InterNetwork);
                socket.Connect(IPAddress.Loopback, Port);
                socket.Client.Blocking = false;
                if (boundSharedHand) handView = new Wa100MuJoCoHandView(task.glove, palm);
                if (boundContinuousRetarget)
                {
                    pausedMapper = task.glove;
                    pausedMapper.enabled = false;
                }
            }
            catch (Exception e) when (e is SocketException || e is InvalidOperationException)
            {
                CloseLink();
                Debug.LogError("[WA100 MuJoCo] Cannot start scene link: " + e.Message, this);
                return;
            }
            nextSend = boundSharedHand ? Time.realtimeSinceStartupAsDouble : Time.fixedUnscaledTimeAsDouble;
            nextTimingLog = 0;
            lastReceived = Time.realtimeSinceStartupAsDouble;
            lastSimTime = double.NegativeInfinity;
            timedOut = false;
        }

        void ObserveGuide(string role, long stamp, float[] raw)
        {
            Guide.Observe(role, stamp, raw);
            if (SessionGuide.Role != null && SessionGuide.Role != role) ResetSessionGuide();
            SessionGuide.Observe(role, stamp, raw);
        }

        void SendHandPose()
        {
            if (!SharedHandVisible)
            {
                for (int i = 0; i < bindings.Length; i++)
                {
                    float angle = bindings[i].Joint.jointPosition[0];
                    if (!float.IsFinite(angle)) return;
                    // Reduced-space coordinates are already radians. Thumb_J3 follows via equality.
                    outgoing.qpos[i] = i == 0 ? -angle : angle;
                }
            }
            if (boundSharedHand)
            {
                outgoing.glove_rx_us = 0;
                var mapper = boundTask.glove;
                if (boundContinuousRetarget)
                {
                    var role = string.IsNullOrEmpty(mapper.CharacterName) ? outgoing.glove_role : mapper.CharacterName;
                    if (mapper.Network && mapper.Network.TryGetAngleSnapshot(role, GlovePinchGuide.RightKeys, out var raw,
                            out var resolvedRole, out var rawReceived) && DateTimeOffset.TryParse(rawReceived, out var rawStamp))
                    {
                        outgoing.glove_role = resolvedRole;
                        outgoing.glove_angles_deg = raw;
                        outgoing.glove_rx_us = (rawStamp.UtcDateTime.Ticks - DateTime.UnixEpoch.Ticks) / 10;
                        if (Guide.Role != null && Guide.Role != resolvedRole) guide = NewGuide();
                        ObserveGuide(resolvedRole, outgoing.glove_rx_us, raw);
                        outgoing.use_pinch_signal = GuideMode != PinchMode.Automatic;
                        outgoing.free_thumb = GuideMode == PinchMode.Free;
                        outgoing.wearing_guide = GuideMode == PinchMode.Wearing;
                        outgoing.pinch_signal = GuideMode == PinchMode.Session ? SessionGuide.Wa100Signal :
                            GuideMode == PinchMode.Personal && Guide.Ready ? Guide.Weight : 0f;
                        outgoing.thumb_opposition = Guide.Opposition;
                        outgoing.thumb_flexion = Guide.Flexion;
                        outgoing.thumb_confidence = outgoing.use_pinch_signal && GuideMode != PinchMode.Session ? Guide.ThumbConfidence : 0f;
                    }
                }
                else if (mapper.TryReadHandDriverTargets(bindings, requestedDegrees, out var received) &&
                    DateTimeOffset.TryParse(received, out var stamp))
                {
                    for (int i = 0; i < bindings.Length; i++)
                    {
                        float command = requestedDegrees[i] * Mathf.Deg2Rad * (i == 0 ? -1 : 1);
                        if (!float.IsFinite(command)) return;
                        outgoing.target_rad[i] = command;
                    }
                    outgoing.glove_rx_us = (stamp.UtcDateTime.Ticks - DateTime.UnixEpoch.Ticks) / 10;
                }
                outgoing.unity_tx_us = UnixUs();
            }
            outgoing.wrist.Read(boundTask.arm.Wrist);
            outgoing.palm.Read(palm);
            outgoing.palm_flange_position_m = palm.TransformPoint(PalmFlangeOffset);
            for (int i = 0; i < boundTargets.Length; i++)
                outgoing.objects[i].pose.Read(boundTargets[i].transform);
            outgoing.sequence++;
            var bytes = Encoding.UTF8.GetBytes(JsonUtility.ToJson(outgoing));
            try { socket.Send(bytes, bytes.Length); }
            catch (SocketException) { /* UDP silence is handled by the pose watchdog. */ }
        }

        void ReceiveObjectPoses()
        {
            ObjectFrame latest = null;
            double receivedAt = 0;
            long receivedUtcUs = 0;
            double minimumSimTime = timedOut ? double.NegativeInfinity : lastSimTime;
            try
            {
                for (int i = 0; i < 32 && socket.Client.Poll(0, SelectMode.SelectRead); i++)
                {
                    var bytes = socket.Receive(ref from);
                    var packetAt = Time.realtimeSinceStartupAsDouble;
                    var packetUtcUs = UnixUs();
                    var frame = Decode(bytes, minimumSimTime);
                    if (frame == null) continue;
                    latest = frame;
                    minimumSimTime = frame.sim_time;
                    receivedAt = packetAt;
                    receivedUtcUs = packetUtcUs;
                }
            }
            catch (SocketException) { /* A closed peer may produce an ICMP error on Windows. */ }
            if (latest == null) return;
            LastPacketIssue = null;
            if (boundSharedHand)
            {
                MaxDisplayErrorDegrees = handView.Apply(new Pose(latest.palm.position, latest.palm.quaternion.normalized),
                    latest.hand_qpos_rad, displayedDegrees,
                    boundContinuousRetarget && latest.has_thumb_root ? latest.thumb_root_position_m : (Vector3?)null);
                SimStep = latest.sim_step;
                DisplayGloveUs = latest.glove_rx_us;
                TrackingGlove = latest.tracking;
                GloveToDisplayMs = latest.tracking && latest.glove_rx_us > 0
                    ? (UnixUs() - latest.glove_rx_us) / 1000.0 : double.NaN;
                for (int i = 0; i < bindings.Length; i++)
                    outgoing.qpos[i] = latest.hand_qpos_rad[ActiveStateIndices[i]];
                if (boundContinuousRetarget)
                {
                    RetargetStatus = latest.retarget_status;
                    PinchProgress = latest.pinch_progress;
                    WearingReady = latest.wearing_ready;
                    WearingWeight = latest.wearing_weight;
                    PadGapMetres = latest.pad_gap_m;
                    DistalGapMetres = latest.distal_gap_m;
                    TipContact = latest.tip_contact;
                    if (latest.hand_target_rad != null)
                        for (int i = 0; i < bindings.Length; i++)
                            requestedDegrees[i] = latest.hand_target_rad[i] * Mathf.Rad2Deg * (i == 0 ? -1 : 1);
                    ApplyTrial(latest.pinch_trial);
                }
            }
            for (int i = 0; i < boundTargets.Length; i++)
            {
                var state = latest.objects[i];
                boundTargets[i].ApplyMuJoCoPose(new Pose(state.pose.position, state.pose.quaternion.normalized),
                    state.contact_n, receivedAt);
            }
            lastSimTime = latest.sim_time;
            lastReceived = receivedAt;
            if (timedOut || receivedAt >= nextTimingLog)
            {
                var travel = latest.sent_utc_us > 0
                    ? FormattableString.Invariant($"{(receivedUtcUs - latest.sent_utc_us) / 1000.0:F3}")
                    : "unavailable";
                Debug.Log(FormattableString.Invariant(
                    $"[WA100 MuJoCo objects] mujoco_sim_time_s={lastSimTime:F6} unity_rx_utc_us={receivedUtcUs} sender_to_unity_rx_ms={travel}"), this);
                if (boundSharedHand)
                    Debug.Log(FormattableString.Invariant(
                        $"[WA100 MuJoCo hand] step={SimStep} command_seq={latest.sequence} glove_rx_utc_us={latest.glove_rx_us} unity_tx_utc_us={latest.unity_tx_us} mujoco_tx_utc_us={latest.sent_utc_us} unity_rx_utc_us={receivedUtcUs} glove_to_apply_ms={GloveToDisplayMs:F2} readback_max_error_deg={MaxDisplayErrorDegrees:F6}"), this);
                nextTimingLog = receivedAt + 1;
            }
            timedOut = false;
        }

        ObjectFrame Reject(string reason)
        {
            if (LastPacketIssue != reason && string.IsNullOrEmpty(LastPacketIssue))
                Debug.LogWarning("[WA100 MuJoCo] Rejected scene packet: " + reason, this);
            LastPacketIssue = reason;
            return null;
        }

        ObjectFrame Decode(byte[] bytes, double minimumSimTime)
        {
            if (bytes.Length == 0 || bytes.Length > MaxPacketBytes) return Reject("packet size");
            var frame = new ObjectFrame { sim_time = -1 };
            string json = Encoding.UTF8.GetString(bytes);
            try { JsonUtility.FromJsonOverwrite(json, frame); }
            catch (ArgumentException) { return Reject("invalid JSON"); }
            // Unity may materialize an empty inline object for an omitted
            // optional field. Validate only trial data actually on the wire.
            if (json.IndexOf("\"pinch_trial\"", StringComparison.Ordinal) < 0) frame.pinch_trial = null;

            if (frame.protocol != Protocol || frame.session != outgoing.session ||
                !double.IsFinite(frame.sim_time) || frame.sim_time < 0 || frame.sim_time <= minimumSimTime ||
                frame.objects == null || frame.objects.Length != boundTargets.Length) return Reject("session, time or object count");
            if (boundSharedHand)
            {
                if (frame.palm == null || !frame.palm.Valid || frame.sim_step < 1 ||
                    frame.sequence < 1 || frame.sequence > outgoing.sequence ||
                    frame.hand_qpos_rad == null || frame.hand_qpos_rad.Length != displayedDegrees.Length)
                    return Reject("palm, sequence or joint count");
                foreach (float angle in frame.hand_qpos_rad)
                    if (!float.IsFinite(angle) || Mathf.Abs(angle) > Mathf.PI) return Reject("invalid joint angle");
                if (boundContinuousRetarget)
                {
                    if (string.IsNullOrEmpty(frame.retarget_status) || !float.IsFinite(frame.pinch_progress) ||
                        frame.pinch_progress < 0 || frame.pinch_progress > 1 || !float.IsFinite(frame.pad_gap_m) ||
                        !float.IsFinite(frame.distal_gap_m)) return Reject("invalid retarget state");
                    if (frame.has_thumb_root && (!Finite(frame.thumb_root_position_m) ||
                        (frame.thumb_root_position_m - frame.palm.position).sqrMagnitude > 1f)) return Reject("thumb mount position");
                    if (frame.pinch_trial != null && !frame.pinch_trial.Valid) return Reject("invalid trial object");
                    if (frame.hand_target_rad != null)
                    {
                        if (frame.hand_target_rad.Length != bindings.Length) return Reject("target count");
                        foreach (float angle in frame.hand_target_rad)
                            if (!float.IsFinite(angle) || Mathf.Abs(angle) > Mathf.PI) return Reject("target angle");
                    }
                }
            }
            for (int i = 0; i < boundTargets.Length; i++)
            {
                var state = frame.objects[i];
                if (state == null || state.id != boundTargets[i].targetId || state.pose == null || !state.pose.Valid)
                    return Reject("object identity or pose");
                if (state.contact_n == null) continue;
                if (state.contact_n.Length != 5) return Reject("contact count");
                foreach (float force in state.contact_n)
                    if (!float.IsFinite(force) || force < 0) return Reject("contact force");
            }
            return frame;
        }

        void ApplyTrial(PinchTrialState state)
        {
            if (state == null)
            {
                ClearTrial();
                return;
            }
            if (!pinchTrialView)
            {
                pinchTrialView = new GameObject("MuJoCo Pinch Trial Piece") { hideFlags = HideFlags.DontSave };
                var tint = new MaterialPropertyBlock();
                string[] names = { "Waist", "Top rim", "Bottom rim" };
                for (int i = 0; i < trialPieces.Length; i++)
                {
                    var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
                    box.name = names[i];
                    box.hideFlags = HideFlags.DontSave;
                    var collider = box.GetComponent<Collider>();
                    collider.enabled = false;
                    Destroy(collider);
                    box.transform.SetParent(pinchTrialView.transform, false);
                    Color color = i == 0 ? new Color(.10f, .68f, .54f) : new Color(.32f, .92f, .69f);
                    tint.SetColor("_BaseColor", color);
                    tint.SetColor("_Color", color);
                    box.GetComponent<Renderer>().SetPropertyBlock(tint);
                    trialPieces[i] = box.transform;
                }
            }
            pinchTrialView.transform.SetPositionAndRotation(state.pose.position, state.pose.quaternion.normalized);
            trialPieces[0].localScale = state.waist_size_m;
            float rimHeight = .5f * (state.waist_size_m.y + state.rim_size_m.y);
            for (int i = 1; i < trialPieces.Length; i++)
            {
                trialPieces[i].localPosition = Vector3.up * (i == 1 ? rimHeight : -rimHeight);
                trialPieces[i].localScale = state.rim_size_m;
            }
            TrialLiftMetres = state.lift_m;
            TrialThumbNewtons = state.thumb_n;
            TrialIndexNewtons = state.index_n;
        }

        void ClearTrial()
        {
            if (!pinchTrialView) return;
            pinchTrialView.SetActive(false);
            Destroy(pinchTrialView);
            pinchTrialView = null;
            TrialLiftMetres = TrialThumbNewtons = TrialIndexNewtons = 0;
        }

        static bool Finite(Vector3 v) => float.IsFinite(v.x) && float.IsFinite(v.y) && float.IsFinite(v.z);
        static long UnixUs() => (DateTime.UtcNow.Ticks - DateTime.UnixEpoch.Ticks) / 10;

        void CloseLink()
        {
            socket?.Dispose();
            socket = null;
            handView?.Dispose();
            handView = null;
            ClearTrial();
            if (pausedMapper) pausedMapper.enabled = true;
            pausedMapper = null;
            RetargetStatus = null;
            PinchProgress = PadGapMetres = DistalGapMetres = 0;
            TipContact = false;
            TrackingGlove = false;
            GloveToDisplayMs = double.NaN;
            SimStep = 0;
        }

        void OnDisable()
        {
            CloseLink();
            boundTargets = null;
            boundTask = null;
        }
    }
}
