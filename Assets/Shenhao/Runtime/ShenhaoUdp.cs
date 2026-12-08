using System;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;

namespace Shenhao
{
    public enum CommandMode
    {
        JointVelocity = 1,
        CartesianVelocity = 2
    }

    public readonly struct JointValues
    {
        public readonly float J1;
        public readonly float J2;
        public readonly float J3;
        public readonly float J4;
        public readonly float J5;

        public JointValues(float j1, float j2, float j3, float j4, float j5)
        {
            J1 = j1;
            J2 = j2;
            J3 = j3;
            J4 = j4;
            J5 = j5;
        }

        public float this[int index]
        {
            get
            {
                switch (index)
                {
                    case 0: return J1;
                    case 1: return J2;
                    case 2: return J3;
                    case 3: return J4;
                    case 4: return J5;
                    default: throw new ArgumentOutOfRangeException(nameof(index));
                }
            }
        }

        public bool IsFinite =>
            Finite(J1) && Finite(J2) && Finite(J3) && Finite(J4) && Finite(J5);

        public bool IsZero => J1 == 0f && J2 == 0f && J3 == 0f && J4 == 0f && J5 == 0f;

        internal static bool Finite(float value) => !float.IsNaN(value) && !float.IsInfinity(value);
    }

    public readonly struct Feedback
    {
        public readonly JointValues Position; // Degrees, ordered Joint1 through Joint5.
        public readonly JointValues Current; // Milliamperes in the hardware effort fields.
        public readonly int GripperStatus;
        public readonly float GripperForce;
        public readonly double ReceivedAt; // Local monotonic time when Unity read the datagram.

        public Feedback(JointValues position, JointValues current, int gripperStatus, float gripperForce, double receivedAt)
        {
            Position = position;
            Current = current;
            GripperStatus = gripperStatus;
            GripperForce = gripperForce;
            ReceivedAt = receivedAt;
        }
    }

    public static class ShenhaoProtocol
    {
        public const int ArmId = 5;
        public const int DefaultCommandPort = 14550;
        public const int DefaultFeedbackPort = 14551;
        public const int CommandSize = 28;
        public const int FeedbackSize = 52;

        public static bool TryEncodeCommand(byte[] destination, CommandMode mode, JointValues command)
        {
            if (destination == null || destination.Length < CommandSize || !command.IsFinite ||
                (mode != CommandMode.JointVelocity && mode != CommandMode.CartesianVelocity))
                return false;

            // Hardware command shape is <ii5f: arm, mode, five float32 inputs.
            WriteInt32(destination, 0, ArmId);
            WriteInt32(destination, 4, (int)mode);
            for (var index = 0; index < 5; index++)
            {
                var bits = new FloatBits { Value = command[index] };
                WriteInt32(destination, 8 + 4 * index, bits.Bits);
            }
            return true;
        }

        public static bool TryDecodeFeedback(byte[] packet, int length, double receivedAt, out Feedback feedback)
        {
            feedback = default;
            if (packet == null || length != FeedbackSize || packet.Length < length || ReadInt32(packet, 0) != ArmId)
                return false;

            // Hardware feedback shape is <i5f5fif, including the two retained tactile fields.
            var position = ReadJointValues(packet, 4);
            var current = ReadJointValues(packet, 24);
            var force = ReadSingle(packet, 48);
            if (!position.IsFinite || !current.IsFinite || !JointValues.Finite(force))
                return false;

            feedback = new Feedback(position, current, ReadInt32(packet, 44), force, receivedAt);
            return true;
        }

        private static JointValues ReadJointValues(byte[] packet, int offset)
        {
            return new JointValues(
                ReadSingle(packet, offset), ReadSingle(packet, offset + 4), ReadSingle(packet, offset + 8),
                ReadSingle(packet, offset + 12), ReadSingle(packet, offset + 16));
        }

        private static float ReadSingle(byte[] buffer, int offset)
        {
            var bits = new FloatBits { Bits = ReadInt32(buffer, offset) };
            return bits.Value;
        }

        private static int ReadInt32(byte[] buffer, int offset)
        {
            return buffer[offset] | buffer[offset + 1] << 8 | buffer[offset + 2] << 16 | buffer[offset + 3] << 24;
        }

        private static void WriteInt32(byte[] buffer, int offset, int value)
        {
            unchecked
            {
                buffer[offset] = (byte)value;
                buffer[offset + 1] = (byte)(value >> 8);
                buffer[offset + 2] = (byte)(value >> 16);
                buffer[offset + 3] = (byte)(value >> 24);
            }
        }

        [StructLayout(LayoutKind.Explicit)]
        private struct FloatBits
        {
            [FieldOffset(0)] public float Value;
            [FieldOffset(0)] public int Bits;
        }
    }

    /// <summary>Single-owner IPv4 transport. Call the send and receive methods from the same thread.</summary>
    public sealed class ShenhaoUdp : IDisposable
    {
        private const int MaxDatagramsPerPoll = 64;
        private readonly IPAddress remoteAddress;
        private readonly IPEndPoint feedbackAddress;
        private readonly byte[] commandBuffer = new byte[ShenhaoProtocol.CommandSize];
        private readonly byte[] feedbackBuffer = new byte[65535];
        private Socket sender;
        private Socket receiver;
        private EndPoint feedbackSource = new IPEndPoint(IPAddress.Any, 0);

        public static double Now => Stopwatch.GetTimestamp() / (double)Stopwatch.Frequency;

        public ShenhaoUdp(string remoteIPv4, int commandPort = ShenhaoProtocol.DefaultCommandPort,
            int feedbackPort = ShenhaoProtocol.DefaultFeedbackPort, string feedbackBindIPv4 = null)
        {
            remoteAddress = ParseAddress(remoteIPv4, nameof(remoteIPv4), false);
            ValidatePort(commandPort, nameof(commandPort));
            ValidatePort(feedbackPort, nameof(feedbackPort));

            var bindAddress = string.IsNullOrWhiteSpace(feedbackBindIPv4)
                ? (IPAddress.IsLoopback(remoteAddress) ? IPAddress.Loopback : IPAddress.Any)
                : ParseAddress(feedbackBindIPv4, nameof(feedbackBindIPv4), true);
            feedbackAddress = new IPEndPoint(bindAddress, feedbackPort);

            try
            {
                receiver = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
                if (Environment.OSVersion.Platform == PlatformID.Win32NT)
                    receiver.ExclusiveAddressUse = true;
                receiver.Bind(feedbackAddress);
                receiver.Blocking = false;

                sender = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
                sender.Bind(new IPEndPoint(bindAddress, 0));
                sender.Blocking = false;
                sender.Connect(new IPEndPoint(remoteAddress, commandPort));
            }
            catch (SocketException exception)
            {
                Dispose();
                throw new InvalidOperationException(
                    $"Cannot open Shenhao UDP ({remoteAddress}:{commandPort}, feedback {feedbackAddress}): " +
                    $"{exception.SocketErrorCode}. {exception.Message}", exception);
            }
            catch
            {
                Dispose();
                throw;
            }
        }

        public bool TrySend(CommandMode mode, JointValues command, out double sentAt, out string error)
        {
            sentAt = 0.0;
            error = null;
            if (sender == null)
            {
                error = "The Shenhao UDP transport is closed.";
                return false;
            }
            if (!ShenhaoProtocol.TryEncodeCommand(commandBuffer, mode, command))
            {
                error = "A Shenhao command needs mode 1 or 2 and five finite float values.";
                return false;
            }

            try
            {
                var written = sender.Send(commandBuffer);
                if (written == commandBuffer.Length)
                {
                    sentAt = Now;
                    return true;
                }
                error = "The Shenhao UDP command was not sent in full.";
                return false;
            }
            catch (SocketException exception)
            {
                error = $"Shenhao UDP send: {exception.SocketErrorCode}. {exception.Message}";
                return false;
            }
        }

        /// <summary>
        /// Read at most 64 queued datagrams in arrival order. Packet timestamps include the wait for this poll.
        /// </summary>
        public int DrainFeedback(Action<Feedback> accept, out string error)
        {
            if (accept == null)
                throw new ArgumentNullException(nameof(accept));
            error = null;
            if (receiver == null)
            {
                error = "The Shenhao UDP transport is closed.";
                return 0;
            }

            var count = 0;
            for (var index = 0; index < MaxDatagramsPerPoll; index++)
            {
                int length;
                try
                {
                    if (!receiver.Poll(0, SelectMode.SelectRead))
                        break;
                    length = receiver.ReceiveFrom(feedbackBuffer, ref feedbackSource);
                }
                catch (SocketException exception)
                {
                    if (exception.SocketErrorCode != SocketError.WouldBlock && exception.SocketErrorCode != SocketError.TryAgain)
                        error = $"Shenhao UDP feedback: {exception.SocketErrorCode}. {exception.Message}";
                    break;
                }

                var receivedAt = Now;
                if (feedbackSource is IPEndPoint source && remoteAddress.Equals(source.Address) &&
                    ShenhaoProtocol.TryDecodeFeedback(feedbackBuffer, length, receivedAt, out var feedback))
                {
                    count++;
                    accept(feedback);
                    if (receiver == null)
                        break;
                }
            }
            return count;
        }

        public void Dispose()
        {
            sender?.Dispose();
            receiver?.Dispose();
            sender = null;
            receiver = null;
        }

        private static void ValidatePort(int port, string parameter)
        {
            if (port < 1 || port > ushort.MaxValue)
                throw new ArgumentOutOfRangeException(parameter, "UDP port must be between 1 and 65535.");
        }

        private static IPAddress ParseAddress(string address, string parameter, bool allowWildcard)
        {
            // Numeric IPv4 configuration avoids a blocking DNS operation on the Unity main thread.
            if (!IPAddress.TryParse(address?.Trim(), out var ip) || ip.AddressFamily != AddressFamily.InterNetwork ||
                ip.GetAddressBytes()[0] >= 224 || (!allowWildcard && ip.Equals(IPAddress.Any)))
                throw new ArgumentException("Enter a unicast numeric IPv4 address.", parameter);
            return ip;
        }
    }
}
