using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using RosMessageTypes.Std;
using Unity.Robotics.ROSTCPConnector;
using UnityEngine;

namespace Shenhao
{
    [DisallowMultipleComponent]
    public sealed class ShenhaoJointFeedbackReceiver : MonoBehaviour
    {
        public enum RosMode { Sim, Preview, Hardware }
        public const int DefaultPort = 14661;
        const double MaximumAge = .22;

        public sealed class Sample
        {
            public JointValues Position { get; }
            public JointValues ForwardedTarget { get; }
            public bool HasForwardedTarget { get; }
            public double ReceivedAt { get; }
            public string Epoch { get; }
            public string Stream { get; }
            public long Sequence { get; }
            public long AcceptedCommandSequence { get; }
            public bool Ready { get; }
            public bool Active { get; }

            internal Sample(FeedbackMessage frame, JointValues position)
            {
                Position = position;
                ReceivedAt = ShenhaoUdp.Now;
                Epoch = frame.unity_epoch;
                Stream = frame.unity_stream;
                Sequence = frame.unity_feedback_seq;
                AcceptedCommandSequence = frame.unity_accepted_seq;
                Ready = frame.unity_ready;
                Active = frame.unity_active;
                HasForwardedTarget = TryAngles(frame.unity_target, out var target);
                ForwardedTarget = target;
            }
        }

        [Serializable]
        internal sealed class FeedbackMessage
        {
            public string type = "";
            public int arm = 0;
            public float[] joint_position = null;
            public string encoding = "";
            public string unity_epoch = "";
            public string unity_stream = "";
            public long unity_feedback_seq = 0;
            public long unity_accepted_seq = 0;
            public bool unity_protocol_ready = false;
            public bool unity_ready = false;
            public bool unity_active = false;
            public float[] unity_target = null;
        }

        sealed class Connection
        {
            public string RosPrefix;
            public readonly CancellationTokenSource Cancellation = new CancellationTokenSource();
            public volatile Sample Latest;
            public volatile string Status = "Connecting to ManipulatorUI /state";
            public bool Disposed;
        }

        Connection connection;
        ROSConnection ros;
        internal bool UsesRos => connection?.RosPrefix != null;
        public bool IsListening => connection != null;
        public string Status
        {
            get
            {
                var current = connection;
                if (current == null) return "ManipulatorUI feedback disconnected";
                var latest = current.Latest;
                if (UsesRos && (!ros || ros.HasConnectionError)) return "ROS-TCP · waiting for endpoint";
                return latest != null && ShenhaoUdp.Now - latest.ReceivedAt > MaximumAge
                    ? "Robot feedback expired"
                    : current.Status;
            }
        }
        public bool HasFreshFeedback => TryGetFresh(out _);

        public bool TryGetFresh(out Sample sample)
        {
            sample = connection?.Latest;
            return sample != null && (!UsesRos || (ros && !ros.HasConnectionError)) &&
                   ShenhaoUdp.Now - sample.ReceivedAt <= MaximumAge;
        }

        internal bool ConnectRos(string host, int port, RosMode mode)
        {
            if (!IPAddress.TryParse(host, out var ip) || ip.AddressFamily != AddressFamily.InterNetwork ||
                ip.Equals(IPAddress.Any) || port < 1 || port > 65535) return false;
            Disconnect();
            // Never retarget a ROSConnection owned by another scene tool.
            if (FindObjectOfType<ROSConnection>())
            {
                Debug.LogError("Another ROSConnection is in use. Disconnect it before starting arm control.");
                return false;
            }
            string prefix = "/shenhao/vr/" + mode.ToString().ToLowerInvariant();
            var current = new Connection { RosPrefix = prefix, Status = $"ROS-TCP {mode} · waiting for state" };
            connection = current;
            var child = new GameObject("Shenhao ROS-TCP");
            child.transform.SetParent(transform, false);
            ros = child.AddComponent<ROSConnection>();
            ros.ConnectOnStart = false;
            ros.listenForTFMessages = false;
            ros.ShowHud = false;
            ros.RegisterPublisher<StringMsg>(prefix + "/command", queue_size: 1, latch: false);
            ros.Subscribe<StringMsg>(prefix + "/state", msg =>
            {
                if (current == connection && !string.IsNullOrEmpty(msg.data) && msg.data.Length < 16384)
                    ReadFrame(current, msg.data);
            });
            ros.Connect(ip.ToString(), port);
            return true;
        }

        internal bool PublishRos(string json)
        {
            if (!UsesRos || !ros || !ros.HasConnectionThread || ros.HasConnectionError) return false;
            ros.Publish(connection.RosPrefix + "/command", new StringMsg(json));
            return true;
        }

        public bool Connect(string host, int port = DefaultPort)
        {
            if (!IPAddress.TryParse(host, out var address) || address.AddressFamily != AddressFamily.InterNetwork ||
                address.Equals(IPAddress.Any) || port < 1 || port > 65535)
                return false;
            Disconnect();
            var current = new Connection();
            connection = current;
            var uri = new UriBuilder("ws", address.ToString(), port, "/state").Uri;
            _ = Task.Run(() => Receive(current, uri));
            return true;
        }

        public void Disconnect()
        {
            var old = connection;
            connection = null;
            if (old == null) return;
            if (old.RosPrefix != null)
            {
                if (ros)
                {
                    ros.Unsubscribe(old.RosPrefix + "/state");
                    ros.Disconnect();
                    if (Application.isPlaying) Destroy(ros.gameObject);
                    else DestroyImmediate(ros.gameObject);
                    ros = null;
                }
                old.Cancellation.Dispose();
                return;
            }
            lock (old)
            {
                if (!old.Disposed) old.Cancellation.Cancel();
            }
        }

        async Task Receive(Connection current, Uri uri)
        {
            var cancel = current.Cancellation.Token;
            var buffer = new byte[16384];
            try
            {
                while (!cancel.IsCancellationRequested)
                {
                    current.Status = "Connecting to ManipulatorUI /state";
                    try
                    {
                        using var socket = new ClientWebSocket();
                        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
                        socket.Options.Proxy = null;
                        timeout.CancelAfter(2000);
                        await socket.ConnectAsync(uri, timeout.Token).ConfigureAwait(false);
                        current.Status = "Connected · waiting for robot feedback";
                        int size = 0;
                        while (socket.State == WebSocketState.Open)
                        {
                            var result = await socket.ReceiveAsync(new ArraySegment<byte>(buffer, size, buffer.Length - size),
                                                                   timeout.Token).ConfigureAwait(false);
                            if (result.MessageType == WebSocketMessageType.Close) break;
                            size += result.Count;
                            if (!result.EndOfMessage)
                            {
                                if (size == buffer.Length) throw new IOException("ManipulatorUI feedback exceeds 16 KiB");
                                continue;
                            }
                            if (result.MessageType == WebSocketMessageType.Text)
                                ReadFrame(current, Encoding.UTF8.GetString(buffer, 0, size));
                            size = 0;
                            timeout.CancelAfter(2000);
                        }
                    }
                    catch (Exception error) when (error is WebSocketException || error is IOException ||
                                                   error is OperationCanceledException || error is SocketException)
                    {
                        current.Status = "ManipulatorUI /state reconnecting · " + error.Message;
                    }
                    finally { current.Latest = null; }
                    if (!cancel.IsCancellationRequested)
                        await Task.Delay(500, cancel).ConfigureAwait(false);
                }
            }
            catch (OperationCanceledException) when (cancel.IsCancellationRequested) { }
            catch (Exception error)
            {
                current.Status = "ManipulatorUI /state failed · " + error.Message;
            }
            finally
            {
                lock (current)
                {
                    current.Cancellation.Dispose();
                    current.Disposed = true;
                }
            }
        }

        static void ReadFrame(Connection current, string json)
        {
            FeedbackMessage frame;
            try { frame = JsonUtility.FromJson<FeedbackMessage>(json); }
            catch (ArgumentException) { return; }
            if (frame == null || frame.type != "feedback" || frame.arm != 5) return;
            if (!frame.unity_protocol_ready || string.IsNullOrEmpty(frame.unity_epoch) ||
                frame.unity_feedback_seq <= 0 || !TryAngles(frame.joint_position, out var angles))
            {
                current.Latest = null;
                current.Status = current.RosPrefix == null
                    ? "Waiting for compatible ctl/sfb gateway feedback · " + frame.encoding
                    : "ROS-TCP · " + frame.encoding;
                return;
            }
            var old = current.Latest;
            if (old != null && old.Epoch == frame.unity_epoch && old.Sequence >= frame.unity_feedback_seq) return;
            current.Latest = new Sample(frame, angles);
            current.Status = current.RosPrefix == null ? "ManipulatorUI robot feedback live" : "ROS-TCP · " + frame.encoding;
        }

        static bool TryAngles(float[] values, out JointValues angles)
        {
            angles = default;
            if (values == null || values.Length != 5) return false;
            angles = new JointValues(values[0], values[1], values[2], values[3], values[4]);
            return angles.IsFinite;
        }

        void OnDisable() => Disconnect();
    }
}
