using System;
using System.IO;
using System.Net.WebSockets;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace UnderwaterBaseline
{
    // Isolated loopback sender shared by the Unity window and the transport fixture.
    public sealed class B1DryRunClient : IDisposable
    {
        public const string Endpoint = "ws://127.0.0.1:19090/";
        public const string Topic = "/b1/dry_run/single_joint";
        public const float LimitDeg = 3f;
        readonly ClientWebSocket socket = new ClientWebSocket();
        readonly string session = Guid.NewGuid().ToString("N");
        readonly string scenario;
        readonly string logPath;
        readonly bool unitySource;
        int seq;

        [DataContract] sealed class Intent
        {
            [DataMember] public string source;
            [DataMember] public string session;
            [DataMember] public string scenario;
            [DataMember] public string joint = "preview_joint_1";
            [DataMember] public string action;
            [DataMember] public int seq;
            [DataMember] public long command_unix_us;
            [DataMember(EmitDefaultValue = false)] public float? unity_value_deg;
            [DataMember(EmitDefaultValue = false)] public float? fixture_input_deg;
            [DataMember(EmitDefaultValue = false)] public float? command_value_deg;
        }
        [DataContract] sealed class StringMsg { [DataMember] public string data; }
        [DataContract] sealed class Publish
        {
            [DataMember] public string op = "publish";
            [DataMember] public string topic = Topic;
            [DataMember] public StringMsg msg;
        }

        public B1DryRunClient(string scenario, string logPath, bool unitySource)
        {
            this.scenario = scenario;
            this.logPath = logPath;
            this.unitySource = unitySource;
        }

        public bool IsOpen => socket.State == WebSocketState.Open;
        static long UtcUs() => (DateTime.UtcNow.Ticks - 621355968000000000L) / 10L;

        static string Serialize<T>(T value)
        {
            using (var stream = new MemoryStream())
            {
                new DataContractJsonSerializer(typeof(T)).WriteObject(stream, value);
                return Encoding.UTF8.GetString(stream.ToArray());
            }
        }

        public async Task ConnectAsync()
        {
            using (var timeout = new CancellationTokenSource(2000))
                await socket.ConnectAsync(new Uri(Endpoint), timeout.Token).ConfigureAwait(false);
            await SendAsync("{\"op\":\"advertise\",\"topic\":\"" + Topic + "\",\"type\":\"std_msgs/String\"}")
                .ConfigureAwait(false);
        }

        public async Task PublishAsync(float sampledDeg, bool active)
        {
            if (float.IsNaN(sampledDeg) || float.IsInfinity(sampledDeg))
                throw new ArgumentException("The virtual joint angle must be finite.", nameof(sampledDeg));
            var intent = new Intent {
                source = unitySource ? "unity_editor" : "dotnet_fixture",
                session = session, scenario = scenario, seq = ++seq, action = active ? "move" : "hold",
                command_unix_us = UtcUs(),
                unity_value_deg = unitySource ? (float?)sampledDeg : null,
                fixture_input_deg = unitySource ? null : (float?)sampledDeg,
                command_value_deg = active ? (float?)Math.Max(-LimitDeg, Math.Min(LimitDeg, sampledDeg)) : null,
            };
            string payload = Serialize(intent);
            await SendAsync(Serialize(new Publish { msg = new StringMsg { data = payload } })).ConfigureAwait(false);
            string sourceField = unitySource ? "" : ",\"unity_value_deg\":null";
            string holdField = active ? "" : ",\"command_value_deg\":null";
            string record = payload.Substring(0, payload.Length - 1) + sourceField + holdField
                + ",\"mode\":\"offline_loopback\",\"measured_value_deg\":null,\"sent_unix_us\":" + UtcUs() + "}";
            Directory.CreateDirectory(Path.GetDirectoryName(logPath));
            File.AppendAllText(logPath, record + Environment.NewLine, new UTF8Encoding(false));
        }

        async Task SendAsync(string frame)
        {
            var bytes = new ArraySegment<byte>(Encoding.UTF8.GetBytes(frame));
            using (var timeout = new CancellationTokenSource(150))
                await socket.SendAsync(bytes, WebSocketMessageType.Text, true, timeout.Token).ConfigureAwait(false);
        }

        public void Dispose()
        {
            socket.Abort();
            socket.Dispose();
        }

        public static void RunChecks(string logPath, float sampleDeg, bool unitySource)
        {
            foreach (string scenario in new[] { "release", "timeout", "disconnect" })
            {
                using (var client = new B1DryRunClient(scenario, logPath, unitySource))
                {
                    client.ConnectAsync().GetAwaiter().GetResult();
                    for (int i = 0; i < 5; i++)
                    {
                        client.PublishAsync(sampleDeg, true).GetAwaiter().GetResult();
                        Thread.Sleep(50);
                    }
                    if (scenario == "release")
                        client.PublishAsync(sampleDeg, false).GetAwaiter().GetResult();
                    if (scenario == "timeout")
                    {
                        Thread.Sleep(330);
                        client.PublishAsync(sampleDeg, true).GetAwaiter().GetResult();
                    }
                }
                Thread.Sleep(200);
            }
        }
    }
}
