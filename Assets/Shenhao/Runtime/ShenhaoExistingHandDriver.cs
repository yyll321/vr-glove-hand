using UnityEngine;

namespace Shenhao
{
    // Optional bridge for this repository's existing HandDriver receiver. The portable
    // Unity package uses the independent UDP receiver and does not require HandDriver.Runtime.
    internal sealed class ShenhaoExistingHandDriver : IShenhaoSharedGloveReceiver
    {
        readonly Network source;

        ShenhaoExistingHandDriver(Network source) => this.source = source;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void Register() => ShenhaoGloveInput.DiscoverSharedReceivers = Discover;

        static IShenhaoSharedGloveReceiver[] Discover()
        {
            var sources = Object.FindObjectsOfType<Network>();
            var adapters = new IShenhaoSharedGloveReceiver[sources.Length];
            for (int index = 0; index < sources.Length; index++)
                adapters[index] = new ShenhaoExistingHandDriver(sources[index]);
            return adapters;
        }

        public MonoBehaviour Component => source;
        public int Port => source.Port;
        public long PacketCount => source.ReceivedPacketCount;
        public string LastRole => source.LastRoleName;
        public string LastPacketUtc => source.LastPacketUtc;

        public bool TryGetSnapshot(string role, string[] channels, out float[] values, out string resolvedRole, out string utc)
            => source.TryGetAngleSnapshot(role, channels, out values, out resolvedRole, out utc);
    }
}
