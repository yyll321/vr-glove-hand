using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Numerics;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;

namespace UnderwaterBaseline
{
    [DataContract]
    public sealed class Wa100U1JointMap
    {
        public const int JointCount = 11;
        public const string Pitch = "Thumb_J1_Pitch";
        public const string Version = "wa100-u1-v1";
        public const double StepSeconds = 0.001;
        public const double RadiansToDegrees = 57.29578;

        [DataContract]
        public sealed class Joint
        {
            [DataMember(Name = "mjcf_joint", IsRequired = true)] public string Mujoco;
            [DataMember(Name = "unity_joint", IsRequired = true)] public string Unity;
            [DataMember(Name = "sign", IsRequired = true)] public int Sign;
            [DataMember(Name = "status", IsRequired = true)] public string Status;
        }

        [DataMember(Name = "protocol", IsRequired = true)] string Protocol { get; set; }
        [DataMember(Name = "timestep_s", IsRequired = true)] double Timestep { get; set; }
        [DataMember(Name = "rad_to_deg", IsRequired = true)] double RadToDeg { get; set; }
        [DataMember(Name = "joints", IsRequired = true)] Joint[] Joints { get; set; }

        public Joint[] Mapped { get; private set; }

        public static Wa100U1JointMap Load(string path)
        {
            using var file = File.OpenRead(path);
            var map = (Wa100U1JointMap)new DataContractJsonSerializer(typeof(Wa100U1JointMap)).ReadObject(file);
            if (map == null || map.Protocol != Version || map.Timestep != StepSeconds ||
                map.RadToDeg != RadiansToDegrees || map.Joints?.Length != JointCount + 1)
                throw new InvalidDataException("Invalid WA100 U1 joint map header.");

            var mujocoNames = new HashSet<string>(StringComparer.Ordinal);
            var unityNames = new HashSet<string>(StringComparer.Ordinal);
            var mapped = new List<Joint>(JointCount);
            foreach (var joint in map.Joints)
            {
                if (joint == null || string.IsNullOrEmpty(joint.Unity) || !unityNames.Add(joint.Unity))
                    throw new InvalidDataException("Missing or duplicate Unity joint name.");
                if (joint.Unity == Pitch)
                {
                    if (joint.Status != "unmapped" || joint.Mujoco != null || joint.Sign != 0)
                        throw new InvalidDataException("Thumb_J1_Pitch must stay unmapped.");
                    continue;
                }
                if (joint.Status != "mapped" || (joint.Sign != -1 && joint.Sign != 1) || string.IsNullOrEmpty(joint.Mujoco) ||
                    !mujocoNames.Add(joint.Mujoco))
                    throw new InvalidDataException($"Invalid U1 mapping for {joint.Unity}.");
                mapped.Add(joint);
            }
            if (!unityNames.Contains(Pitch) || mapped.Count != JointCount)
                throw new InvalidDataException("Expected 11 mapped joints and one unmapped pitch joint.");
            map.Mapped = mapped.ToArray();
            return map;
        }

        public double UnityDegrees(Wa100U1Frame frame, int index) =>
            Mapped[index].Sign * frame.QposRad[index] * RadToDeg;
    }

    [DataContract]
    public sealed class Wa100U1Frame
    {
        const int MaxBytes = 2048;
        [DataMember(Name = "protocol", IsRequired = true)] string Protocol { get; set; }
        [DataMember(Name = "run", IsRequired = true)] public long Run;
        [DataMember(Name = "step", IsRequired = true)] public long Step;
        [DataMember(Name = "sim_time_s", IsRequired = true)] public double SimTimeSeconds;
        [DataMember(Name = "pose", IsRequired = true)] public string Pose;
        [DataMember(Name = "qpos_rad", IsRequired = true)] public double[] QposRad;
        [DataMember(Name = "command_session")] public long CommandSession;
        [DataMember(Name = "command_seq")] public long CommandSeq;
        [DataMember(Name = "glove_rx_us")] public long GloveReceivedUs;
        [DataMember(Name = "hold_reason")] public string HoldReason;
        [DataMember(Name = "guard_pair")] public string[] GuardPair;
        [DataMember(Name = "world")] public Wa100U3State World;

        public static Wa100U1Frame Decode(byte[] bytes)
        {
            if (bytes == null || bytes.Length == 0 || bytes.Length > MaxBytes)
                throw new InvalidDataException("Invalid WA100 U1 packet length.");
            using var stream = new MemoryStream(bytes, writable: false);
            var frame = (Wa100U1Frame)new DataContractJsonSerializer(typeof(Wa100U1Frame)).ReadObject(stream);
            if (frame == null || frame.Protocol != Wa100U1JointMap.Version || frame.Run <= 0 || frame.Step < 0 ||
                frame.QposRad?.Length != Wa100U1JointMap.JointCount || !double.IsFinite(frame.SimTimeSeconds) ||
                frame.SimTimeSeconds < 0 || Math.Abs(frame.SimTimeSeconds - frame.Step * Wa100U1JointMap.StepSeconds) >
                    1e-8 * Math.Max(1, frame.SimTimeSeconds))
                throw new InvalidDataException("Invalid WA100 U1 frame or simulation clock.");
            foreach (double rad in frame.QposRad)
                if (!double.IsFinite(rad) || Math.Abs(rad) > Math.PI)
                    throw new InvalidDataException("Invalid WA100 U1 hinge angle.");
            frame.World?.Validate();
            return frame;
        }
    }

    public sealed class Wa100U1Receiver : IDisposable
    {
        readonly UdpClient socket;
        public Wa100U1Frame Latest { get; private set; }
        public int Rejected { get; private set; }
        public int LocalPort => ((IPEndPoint)socket.Client.LocalEndPoint).Port;

        public Wa100U1Receiver(int port) : this(port, null) { }

        internal Wa100U1Receiver(int port, int? relayPort)
        {
            socket = new UdpClient(AddressFamily.InterNetwork);
            try
            {
                socket.ExclusiveAddressUse = true;
                socket.Client.Bind(new IPEndPoint(IPAddress.Loopback, port));
                if (relayPort.HasValue) socket.Connect(IPAddress.Loopback, relayPort.Value);
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        }

        internal void Send(byte[] payload) => socket.Send(payload, payload.Length);

        public bool Poll()
        {
            var previous = Latest;
            IPEndPoint from = null;
            for (int i = 0; i < 64 && socket.Client.Poll(0, SelectMode.SelectRead); i++)
            {
                byte[] bytes = socket.Receive(ref from);
                Wa100U1Frame frame;
                try { frame = Wa100U1Frame.Decode(bytes); }
                catch (Exception e) when (e is InvalidDataException || e is SerializationException)
                {
                    Rejected++;
                    continue;
                }
                if (Latest != null && (frame.Run < Latest.Run || (frame.Run == Latest.Run && frame.Step <= Latest.Step)))
                {
                    Rejected++;
                    continue;
                }
                Latest = frame;
            }
            return Latest != previous;
        }

        public void Dispose() => socket.Dispose();
    }

    public static class Wa100U1Rotation
    {
        public static Quaternion Rest(Quaternion parentAnchor, Quaternion childAnchor) =>
            Quaternion.Normalize(parentAnchor * Quaternion.Inverse(childAnchor));

        static Vector3 Axis(Quaternion childAnchor) => Vector3.Transform(Vector3.UnitX, Quaternion.Normalize(childAnchor));

        public static Quaternion Apply(Quaternion rest, Quaternion childAnchor, double degrees) =>
            Quaternion.Normalize(rest * Quaternion.CreateFromAxisAngle(Axis(childAnchor), (float)(degrees * Math.PI / 180)));

        public static double ReadDegrees(Quaternion rest, Quaternion childAnchor, Quaternion actual)
        {
            Quaternion relative = Quaternion.Inverse(rest) * actual;
            float projection = Vector3.Dot(new Vector3(relative.X, relative.Y, relative.Z), Axis(childAnchor));
            return Math.IEEERemainder(2 * Math.Atan2(projection, relative.W) * (180 / Math.PI), 360);
        }
    }
}
