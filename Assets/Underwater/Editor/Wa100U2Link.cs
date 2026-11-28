using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net.Sockets;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Xml.Linq;
using UnityEngine;

namespace UnderwaterBaseline
{
    sealed class Wa100U2Link : IDisposable
    {
        internal const int DefaultPort = 15002;
        internal const int ChannelCount = 6;
        internal const long TimeoutUs = 200000;
        internal static string Project => Path.GetDirectoryName(Application.dataPath);
        internal static long UnixUs => (DateTime.UtcNow.Ticks - 621355968000000000L) / 10;

        [DataContract] sealed class Command
        {
            [DataMember(Name = "protocol")] public string Protocol = "wa100-u2-v1";
            [DataMember(Name = "session")] public long Session;
            [DataMember(Name = "seq")] public long Seq;
            [DataMember(Name = "glove_rx_us")] public long GloveReceivedUs;
            [DataMember(Name = "target_rad")] public double[] TargetRad = new double[ChannelCount];
            [DataMember(Name = "wrist_target_m", EmitDefaultValue = false)] public double[] WristTargetM;
        }

        readonly Wa100UdexRealArticulationMapper source;
        readonly Wa100U1JointMap.Joint[] active;
        readonly Wa100UdexRealArticulationMapper.JointMapping[] bindings;
        readonly Wa100U1Receiver transport;
        readonly Wa100U1KinematicHand visual;
        readonly DataContractJsonSerializer serializer = new DataContractJsonSerializer(typeof(Command));
        readonly Command command = new Command { Session = UnixUs };
        long lastSampleUs, displayedAtUs, nextSendUs, appliedSeq;

        internal Wa100U1Frame Current { get; private set; }
        internal float[] RequestedUnityDeg { get; } = new float[ChannelCount];
        internal string[] ActiveNames => active.Select(joint => joint.Mujoco).ToArray();
        internal double LatencyMs { get; private set; }
        internal long AckSequence => appliedSeq;
        internal long Sent => command.Seq;
        internal bool ServerRestarted { get; private set; }
        internal bool Available => visual.Available;
        internal Wa100U1KinematicHand Visual => visual;
        internal bool FeedbackFresh => Current != null && UnixUs - displayedAtUs < TimeoutUs;

        internal Wa100U2Link(Wa100UdexRealArticulationMapper source, int relayPort)
        {
            if (!source || !source.MatchHandDriverAngles || !source.Network)
                throw new InvalidOperationException("Select a scene WA100 with the existing signed HandDriver mapper and receiver.");
            this.source = source;
            string folder = Path.Combine(Project, "Sim", "MuJoCo");
            var map = Wa100U1JointMap.Load(Path.Combine(folder, "u1_joint_map.json"));
            var actuator = XDocument.Load(Path.Combine(folder, "wa100.xml")).Root.Element("actuator");
            var names = actuator.Elements().Select(element => (string)element.Attribute("joint")).ToArray();
            if (names.Length != ChannelCount || names.Distinct().Count() != ChannelCount || names.Contains("Thumb_J3"))
                throw new InvalidDataException("The WA100 model must declare exactly six distinct active joints.");
            active = names.Select(name => map.Mapped.Single(joint => joint.Mujoco == name)).ToArray();
            bindings = active.Select(joint => source.JointMappings.Single(mapping => mapping.JointName == joint.Unity && mapping.Joint)).ToArray();
            transport = new Wa100U1Receiver(0, relayPort);
            try { visual = new Wa100U1KinematicHand(source, map); }
            catch { transport.Dispose(); throw; }
        }

        internal bool Tick(bool forwardGlove = true)
        {
            if (ServerRestarted || !Available) return false;
            try
            {
                if (forwardGlove) ForwardSample();
                if (!transport.Poll()) return false;
            }
            catch (SocketException error) when (error.SocketErrorCode == SocketError.ConnectionReset ||
                                                error.SocketErrorCode == SocketError.ConnectionRefused)
            {
                return false;
            }
            var frame = transport.Latest;
            if (frame.CommandSession != command.Session || frame.CommandSeq <= 0 || frame.CommandSeq > command.Seq) return false;
            if (command.WristTargetM != null && frame.World == null) return false;
            if (Current != null && frame.Run != Current.Run)
            {
                ServerRestarted = true;
                return false;
            }
            visual.Apply(frame);
            Current = frame;
            displayedAtUs = UnixUs;
            if (frame.CommandSeq > appliedSeq)
            {
                appliedSeq = frame.CommandSeq;
                LatencyMs = (displayedAtUs - frame.GloveReceivedUs) / 1000d;
            }
            return true;
        }

        void ForwardSample()
        {
            long now = UnixUs;
            if (now < nextSendUs) return;
            nextSendUs = now + 10000; // Upper bound 100 glove packets/s before the simulator's 1 ms ramp.
            if (!source.TryReadHandDriverTargets(bindings, RequestedUnityDeg, out string utc) ||
                !DateTime.TryParse(utc, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out DateTime stamp)) return;
            long sample = (stamp.ToUniversalTime().Ticks - 621355968000000000L) / 10;
            if (sample <= lastSampleUs || now - sample >= TimeoutUs || sample > UnixUs) return;
            for (int i = 0; i < ChannelCount; i++)
            {
                if (!float.IsFinite(RequestedUnityDeg[i])) return;
                command.TargetRad[i] = RequestedUnityDeg[i] * active[i].Sign / Wa100U1JointMap.RadiansToDegrees;
            }
            command.GloveReceivedUs = sample;
            command.Seq++;
            using var bytes = new MemoryStream();
            serializer.WriteObject(bytes, command);
            transport.Send(bytes.ToArray());
            lastSampleUs = sample;
        }

        internal Wa100U1KinematicHand.Comparison Compare() => visual.Compare(Current);

        internal void SetWristTarget(double x, double z)
        {
            command.WristTargetM ??= new double[2];
            command.WristTargetM[0] = x;
            command.WristTargetM[1] = z;
        }

        public void Dispose()
        {
            transport.Dispose();
            visual.Dispose();
        }
    }
}
