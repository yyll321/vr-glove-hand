using UnityEngine;

namespace UnderwaterBaseline
{
    [DisallowMultipleComponent, RequireComponent(typeof(UnderwaterRovMovement))]
    public sealed class UnderwaterRovSedimentContact : MonoBehaviour
    {
        public UnderwaterSeabedSediment sediment;
        public UnderwaterInteraction interaction;
        public Vector3 skidCentreFromOrigin;
        [Min(.15f)] public float railHalfSpacing = .55f, railHalfLength = .72f;
        [Range(.01f, .15f)] public float parkedDepth = .082f, slidingDepth = .052f;
        [Min(.1f)] public float settlementSeconds = 1.35f;

        public float LoadedDepth { get; private set; }
        public float ContactHeight { get; private set; }
        public int PlumeEmissions { get; private set; }
        public int FootprintUpdates { get; private set; }

        UnderwaterRovMovement mover;
        float compression, trackCountdown, plumeCountdown;
        Vector3 lastTrackPosition;
        bool hadTrack;

        void Awake() { mover = GetComponent<UnderwaterRovMovement>(); }

        public float SampleBedHeight()
        {
            GetRailPose(out Vector3 forward, out Vector3 leftRail, out Vector3 rightRail);
            return GroundUnderRails(leftRail, rightRail, forward);
        }

        internal void Step(float dt, Vector3 velocity)
        {
            if (!mover || !mover.seabed || !sediment || dt <= 0 || (mover.motor && !mover.motor.InSeabed)) return;
            dt = Mathf.Min(dt, .05f);
            GetRailPose(out Vector3 forward, out Vector3 leftRail, out Vector3 rightRail);
            if (!sediment.Contains(leftRail) || !sediment.Contains(rightRail)) return;
            Vector3 centre = (leftRail + rightRail) * .5f;
            ContactHeight = GroundUnderRails(leftRail, rightRail, forward);
            float underside = transform.position.y + skidCentreFromOrigin.y;
            // Leave a vehicle explicitly repositioned for a mid-water survey
            // alone. This constraint supports near-bed inspection only.
            if (Mathf.Abs(ContactHeight - underside) > .38f)
            {
                LoadedDepth = compression = 0;
                hadTrack = false;
                return;
            }

            float speed = velocity.magnitude;
            float glide = Mathf.InverseLerp(.025f, .40f, speed);
            float desiredDepth = Mathf.Lerp(parkedDepth, slidingDepth, glide);
            compression = Mathf.Lerp(compression, desiredDepth, 1 - Mathf.Exp(-dt / settlementSeconds));
            float targetHeight = ContactHeight - compression;
            mover.SettleOnSediment(Mathf.Clamp(targetHeight - underside, -dt * .24f, dt * .36f));
            LoadedDepth = Mathf.Max(0, ContactHeight - (transform.position.y + skidCentreFromOrigin.y));

            trackCountdown -= dt;
            bool moved = (centre - lastTrackPosition).sqrMagnitude > .016f;
            if (trackCountdown <= 0 && LoadedDepth > .005f && (!hadTrack || moved || Mathf.Abs(compression - desiredDepth) > .002f))
            {
                // The underlying survey grid is 0.5 m. A softened band wider than
                // each skid captures the churned edges and remains legible on it.
                float across = Mathf.Max(.38f, railHalfSpacing * .64f);
                sediment.CompactFootprint(leftRail, forward, railHalfLength + .22f, across, LoadedDepth);
                sediment.CompactFootprint(rightRail, forward, railHalfLength + .22f, across, LoadedDepth);
                sediment.PublishCompaction();
                trackCountdown = .20f;
                lastTrackPosition = centre;
                hadTrack = true;
                FootprintUpdates++;
            }

            plumeCountdown -= dt;
            if (!interaction || interaction.suppressAutomaticInputs || plumeCountdown > 0 || speed < .035f ||
                transform.position.y + skidCentreFromOrigin.y > ContactHeight + .22f) return;
            // The disturbed material trails the actual, accepted direction of
            // movement. Both puffs share the project's current and settling.
            Vector3 trail = -velocity.normalized * (railHalfLength * .75f);
            float intensity = Mathf.Lerp(.18f, .88f, Mathf.InverseLerp(.035f, .58f, speed));
            Emit(leftRail + trail, intensity);
            Emit(rightRail + trail, intensity);
            plumeCountdown = .20f;
        }

        void GetRailPose(out Vector3 forward, out Vector3 left, out Vector3 right)
        {
            if (!mover) mover = GetComponent<UnderwaterRovMovement>();
            forward = Vector3.ProjectOnPlane(transform.rotation * mover.bodyAxesCorrection * Vector3.forward, Vector3.up).normalized;
            if (forward.sqrMagnitude < .1f) forward = Vector3.forward;
            Vector3 lateral = Vector3.Cross(Vector3.up, forward);
            Vector3 centre = transform.position + lateral * skidCentreFromOrigin.x + forward * skidCentreFromOrigin.z;
            left = centre - lateral * railHalfSpacing;
            right = centre + lateral * railHalfSpacing;
        }

        float GroundUnderRails(Vector3 leftRail, Vector3 rightRail, Vector3 forward)
        {
            Vector3 front = forward * (railHalfLength * .75f);
            return (sediment.UnloadedHeightAt(leftRail + front) + sediment.UnloadedHeightAt(leftRail - front) +
                    sediment.UnloadedHeightAt(rightRail + front) + sediment.UnloadedHeightAt(rightRail - front)) * .25f;
        }

        void Emit(Vector3 at, float intensity)
        {
            if (!sediment.Contains(at)) return;
            at.y = sediment.RestHeightAt(at);
            interaction.Disturb(at, intensity, true);
            PlumeEmissions++;
        }
    }
}
