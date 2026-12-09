using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Xml;

namespace Shenhao
{
    /// <summary>Dedicated receive-only HandDriver source for scenes without a shared Network.</summary>
    internal sealed class ShenhaoHandDriverUdp : IDisposable
    {
        internal static readonly string[] RightChannels = { "r6", "r10", "r14", "r18" };
        internal static readonly string[] LeftChannels = { "l6", "l10", "l14", "l18" };
        const int MaximumRoles = 32;
        const int MaximumPacketsPerPoll = 64;

        readonly Dictionary<string, Frame> roles = new Dictionary<string, Frame>(StringComparer.Ordinal);
        readonly DataContractJsonSerializer decoder = new DataContractJsonSerializer(
            typeof(Dictionary<string, HandDriverRole>),
            new DataContractJsonSerializerSettings { UseSimpleDictionaryFormat = true, MaxItemsInObjectGraph = 8192 });
        readonly byte[] buffer = new byte[65535];
        EndPoint remote = new IPEndPoint(IPAddress.Any, 0);
        Socket receiver;

        internal long PacketCount { get; private set; }
        internal string LastRole { get; private set; }
        internal DateTime LastReceivedUtc { get; private set; }
        internal string Error { get; private set; }

        internal ShenhaoHandDriverUdp(int port)
        {
            var socket = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
            try
            {
                if (Environment.OSVersion.Platform == PlatformID.Win32NT)
                    socket.ExclusiveAddressUse = true;
                socket.Bind(new IPEndPoint(IPAddress.Any, port));
                socket.Blocking = false;
                receiver = socket;
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        }

        internal void Poll()
        {
            if (receiver == null)
                return;
            Error = null;
            for (int i = 0; i < MaximumPacketsPerPoll; i++)
            {
                try
                {
                    if (!receiver.Poll(0, SelectMode.SelectRead))
                        return;
                    int length = receiver.ReceiveFrom(buffer, ref remote);
                    PacketCount++;
                    LastReceivedUtc = DateTime.UtcNow;
                    ReadPacket(length, LastReceivedUtc);
                }
                catch (SocketException exception)
                {
                    if (exception.SocketErrorCode != SocketError.WouldBlock)
                        Error = exception.SocketErrorCode.ToString();
                    return;
                }
            }
        }

        void ReadPacket(int length, DateTime receivedUtc)
        {
            // HandDriver packs one dictionary per role with a Parameter array of Name/Value pairs.
            Dictionary<string, HandDriverRole> decoded;
            try
            {
                using (var payload = new MemoryStream(buffer, 0, length, writable: false))
                    decoded = (Dictionary<string, HandDriverRole>)decoder.ReadObject(payload);
            }
            catch (SerializationException) { return; }
            catch (XmlException) { return; }
            catch (FormatException) { return; }
            if (decoded == null)
                return;

            foreach (var entry in decoded)
            {
                if (string.IsNullOrWhiteSpace(entry.Key) || entry.Value?.Parameters == null)
                    continue;
                LastRole = entry.Key;
                var readings = new Dictionary<string, float>(StringComparer.Ordinal);
                foreach (HandDriverChannel pair in entry.Value.Parameters)
                {
                    if (string.IsNullOrEmpty(pair?.Name) ||
                        !float.TryParse(pair.Value, NumberStyles.Float, CultureInfo.InvariantCulture, out float angle) ||
                        float.IsNaN(angle) || float.IsInfinity(angle))
                        continue;
                    readings[pair.Name] = angle;
                }

                if (!roles.ContainsKey(entry.Key) && roles.Count >= MaximumRoles)
                    roles.Clear();
                roles[entry.Key] = new Frame(ReadSide(readings, LeftChannels), ReadSide(readings, RightChannels), receivedUtc);
            }
        }

        internal bool TryGetSnapshot(string requestedRole, bool left, out float[] angles, out string role, out DateTime receivedUtc)
        {
            angles = null;
            role = null;
            receivedUtc = default;
            if (!string.IsNullOrEmpty(requestedRole))
            {
                if (!roles.TryGetValue(requestedRole, out Frame frame) || frame.Read(left) == null)
                    return false;
                angles = frame.Read(left);
                role = requestedRole;
                receivedUtc = frame.Utc;
                return true;
            }

            foreach (var entry in roles)
            {
                float[] values = entry.Value.Read(left);
                if (values == null || entry.Value.Utc < receivedUtc)
                    continue;
                angles = values;
                receivedUtc = entry.Value.Utc;
                role = entry.Key;
            }
            return angles != null;
        }

        static float[] ReadSide(Dictionary<string, float> readings, string[] keys)
        {
            var angles = new float[keys.Length];
            for (int i = 0; i < keys.Length; i++)
            {
                if (!readings.TryGetValue(keys[i], out angles[i]))
                    return null;
            }
            return angles;
        }

        public void Dispose()
        {
            receiver?.Dispose();
            receiver = null;
        }

        [DataContract]
        sealed class HandDriverRole
        {
            [DataMember(Name = "Parameter")]
            public HandDriverChannel[] Parameters { get; set; }
        }

        [DataContract]
        sealed class HandDriverChannel
        {
            [DataMember] public string Name { get; set; }
            [DataMember] public string Value { get; set; }
        }

        readonly struct Frame
        {
            readonly float[] left;
            readonly float[] right;
            internal readonly DateTime Utc;

            internal Frame(float[] left, float[] right, DateTime utc)
            {
                this.left = left;
                this.right = right;
                Utc = utc;
            }

            internal float[] Read(bool leftHand) => leftHand ? left : right;
        }
    }
}
