using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Shenhao
{
    public enum LatencyState
    {
        Idle,
        Measuring,
        Completed,
        TimedOut,
        Cancelled,
        Rejected
    }

    public readonly struct LatencySample
    {
        public readonly double SentAt;
        public readonly double ReceivedAt;
        public readonly double BaselineDegrees;
        public readonly double ObservedDegrees;
        public readonly double ThresholdDegrees;
        public readonly int Direction;

        internal LatencySample(double sentAt, double receivedAt, double baselineDegrees,
            double observedDegrees, double thresholdDegrees, int direction)
        {
            SentAt = sentAt;
            ReceivedAt = receivedAt;
            BaselineDegrees = baselineDegrees;
            ObservedDegrees = observedDegrees;
            ThresholdDegrees = thresholdDegrees;
            Direction = direction;
        }

        public double Milliseconds => (ReceivedAt - SentAt) * 1000.0;
    }

    /// <summary>Measures command-to-observed-motion time on a single continuous joint axis.</summary>
    public sealed class ShenhaoLatency
    {
        private readonly List<LatencySample> samples = new List<LatencySample>();
        private double sentAt;
        private double lastReceivedAt;
        private double deadline;
        private double baselineDegrees;
        private double thresholdDegrees;
        private int direction;

        public ShenhaoLatency()
        {
            Samples = samples.AsReadOnly();
        }

        public IReadOnlyList<LatencySample> Samples { get; }
        public LatencyState State { get; private set; }
        public string Status { get; private set; } = string.Empty;
        public bool IsPending => State == LatencyState.Measuring;
        public LatencySample? LastSample => samples.Count > 0
            ? (LatencySample?)samples[samples.Count - 1]
            : null;
        public double? MedianMilliseconds { get; private set; }
        public double? P95Milliseconds { get; private set; }

        /// <summary>
        /// Starts after SendTo succeeds. Pass a fresh, stationary baseline and use the same
        /// monotonic clock for every packet timestamp and tick. Send only this trial's motion
        /// command until the sample completes, times out, or is cancelled.
        /// </summary>
        public bool Begin(double sentAt, double baselineDeg, int direction,
            double thresholdDeg, double timeoutSeconds)
        {
            if (IsPending)
                return false;

            double endsAt = sentAt + timeoutSeconds;
            if (!IsFinite(sentAt) || !IsFinite(baselineDeg) || !IsFinite(thresholdDeg) ||
                !IsFinite(endsAt) || thresholdDeg <= 0.0 || endsAt <= sentAt ||
                (direction != -1 && direction != 1))
            {
                State = LatencyState.Rejected;
                Status = "Invalid motion measurement settings.";
                return false;
            }

            this.sentAt = sentAt;
            lastReceivedAt = sentAt;
            deadline = endsAt;
            baselineDegrees = baselineDeg;
            thresholdDegrees = thresholdDeg;
            this.direction = direction;
            State = LatencyState.Measuring;
            Status = "Waiting for the motion threshold.";
            return true;
        }

        /// <summary>Returns true for the first post-send packet confirming movement.</summary>
        public bool Observe(double receivedAt, double angleDeg)
        {
            if (!IsPending || !IsFinite(receivedAt) || receivedAt <= lastReceivedAt)
                return false;

            if (receivedAt >= deadline)
            {
                TimeOut();
                return false;
            }

            if (!IsFinite(angleDeg))
                return false;

            lastReceivedAt = receivedAt;
            double signedTravel = direction * (angleDeg - baselineDegrees);
            if (!IsFinite(signedTravel))
                return false;

            if (signedTravel <= -thresholdDegrees)
            {
                State = LatencyState.Rejected;
                Status = "Joint moved in the opposite direction.";
                return false;
            }

            if (signedTravel < thresholdDegrees)
                return false;

            samples.Add(new LatencySample(sentAt, receivedAt, baselineDegrees,
                angleDeg, thresholdDegrees, direction));
            UpdateStatistics();
            State = LatencyState.Completed;
            Status = "Motion confirmed by feedback.";
            return true;
        }

        public void Tick(double now)
        {
            if (IsPending && IsFinite(now) && now >= deadline)
                TimeOut();
        }

        public void Cancel(string reason)
        {
            if (!IsPending)
                return;

            State = LatencyState.Cancelled;
            Status = string.IsNullOrWhiteSpace(reason) ? "Motion measurement cancelled." : reason;
        }

        public void Clear()
        {
            samples.Clear();
            MedianMilliseconds = null;
            P95Milliseconds = null;
            State = LatencyState.Idle;
            Status = string.Empty;
        }

        public string ExportCsv()
        {
            var csv = new StringBuilder("sample,sent_monotonic_s,received_monotonic_s,elapsed_ms," +
                "baseline_deg,observed_deg,direction,threshold_deg\n");
            for (int i = 0; i < samples.Count; i++)
            {
                LatencySample sample = samples[i];
                csv.AppendFormat(CultureInfo.InvariantCulture,
                    "{0},{1:R},{2:R},{3:R},{4:R},{5:R},{6},{7:R}\n", i + 1,
                    sample.SentAt, sample.ReceivedAt, sample.Milliseconds, sample.BaselineDegrees,
                    sample.ObservedDegrees, sample.Direction, sample.ThresholdDegrees);
            }
            return csv.ToString();
        }

        private void UpdateStatistics()
        {
            var sorted = new double[samples.Count];
            for (int i = 0; i < sorted.Length; i++)
                sorted[i] = samples[i].Milliseconds;
            Array.Sort(sorted);
            int middle = sorted.Length / 2;
            MedianMilliseconds = sorted.Length % 2 == 0
                ? (sorted[middle - 1] + sorted[middle]) / 2.0
                : sorted[middle];
            P95Milliseconds = sorted[(int)Math.Ceiling(0.95 * sorted.Length) - 1];
        }

        private void TimeOut()
        {
            State = LatencyState.TimedOut;
            Status = "No confirming feedback arrived before the deadline.";
        }

        private static bool IsFinite(double value)
        {
            return !double.IsNaN(value) && !double.IsInfinity(value);
        }
    }
}
