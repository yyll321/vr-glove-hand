using System;
using System.Globalization;
using System.Threading;
using Shenhao;

internal sealed class ShenhaoSandboxSmoke
{
    private const double SendInterval = 1.0 / 30.0;
    private readonly ShenhaoUdp link;
    private readonly ShenhaoLatency latency = new ShenhaoLatency();
    private readonly Action<Feedback> onFeedback;
    private Feedback latest;
    private int feedbackCount;

    private ShenhaoSandboxSmoke(ShenhaoUdp link)
    {
        this.link = link;
        onFeedback = RecordFeedback;
    }

    private static int Main(string[] args)
    {
        CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
        try
        {
            using (var link = new ShenhaoUdp("127.0.0.1", int.Parse(args[0]), int.Parse(args[1])))
            {
                var smoke = new ShenhaoSandboxSmoke(link);
                try
                {
                    smoke.Run();
                }
                finally
                {
                    link.TrySend(CommandMode.JointVelocity, default, out _, out _);
                }
            }
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    private void Run()
    {
        Require(WaitFor(() => feedbackCount >= 3, 3), "No UDP feedback from the local MuJoCo sandbox.");
        int[] currentQuanta = { 18, 18, 12, 12, 6 };
        var peakCurrent = 0f;
        for (int index = 0; index < currentQuanta.Length; index++)
        {
            float milliamperes = latest.Current[index];
            Require(Math.Abs(milliamperes % currentQuanta[index]) < 0.001, $"Unexpected current quantization for Joint{index + 1}.");
            peakCurrent = Math.Max(peakCurrent, Math.Abs(milliamperes));
        }
        Require(peakCurrent > 100, "Expected nonzero load feedback on the milliampere scale.");

        Probe(1);
        Probe(-1);
        Probe(1);
        Console.WriteLine($"J1 motion response p50={latency.MedianMilliseconds:F1} ms, p95={latency.P95Milliseconds:F1} ms, n={latency.Samples.Count}.");

        Feedback start = latest;
        DriveFor(CommandMode.CartesianVelocity, new JointValues(-0.01f, 0, 0, 0, 0), 1.10);
        float travel = Math.Max(Math.Abs(latest.Position.J2 - start.Position.J2), Math.Abs(latest.Position.J3 - start.Position.J3));
        Require(travel > 0.25, "Cartesian command did not produce a shoulder or elbow response.");
        Release();
        Console.WriteLine($"Cartesian command: shoulder/elbow movement {travel:F2} degrees.");

        float open = latest.Position.J5;
        MoveGrip(open + 10, 1);
        float closed = latest.Position.J5;
        MoveGrip(open, -1);
        Console.WriteLine($"Gripper feedback loop: closing {closed - open:F2} degrees, opening {closed - latest.Position.J5:F2} degrees.");
        Release();
        Console.WriteLine($"PASS: C# transport and motion timing against MuJoCo, {feedbackCount} feedback frames, tactile fields zero.");
    }

    private void Probe(int direction)
    {
        float baseline = latest.Position.J1;
        var pulse = new JointValues(direction * 3, 0, 0, 0, 0);
        double sentAt = Send(CommandMode.JointVelocity, pulse);
        Require(latency.Begin(sentAt, baseline, direction, 0.6, 1.5), "Could not start the latency probe.");
        double nextSend = sentAt + SendInterval;
        bool released = false;
        while (latency.IsPending)
        {
            ReadFeedback();
            double now = ShenhaoUdp.Now;
            latency.Tick(now);
            if (latency.IsPending && now >= nextSend && !released)
            {
                released = now - sentAt >= 0.24;
                Send(CommandMode.JointVelocity, released ? default : pulse);
                nextSend = now + SendInterval;
            }
            Thread.Sleep(4);
        }
        Require(latency.State == LatencyState.Completed && latency.LastSample.HasValue, latency.Status);
        Console.WriteLine($"J1 direction {direction:+0;-0}: {latency.LastSample.Value.Milliseconds:F1} ms to 0.6 degrees.");
        Release();

        float resting = latest.Position.J1;
        ReceiveFor(0.17);
        Require(Math.Abs(latest.Position.J1 - resting) < 0.35, "J1 kept moving after repeated zero commands.");
    }

    private void MoveGrip(float target, int direction)
    {
        float start = latest.Position.J5;
        double deadline = ShenhaoUdp.Now + 2.5;
        double nextSend = 0;
        while (direction * (latest.Position.J5 - start) < 3 && ShenhaoUdp.Now < deadline)
        {
            ReadFeedback();
            double now = ShenhaoUdp.Now;
            if (now >= nextSend)
            {
                float gripper = Math.Max(-24, Math.Min(24, (target - latest.Position.J5) * 1.8f));
                Send(CommandMode.JointVelocity, new JointValues(0, 0, 0, 0, gripper));
                nextSend = now + SendInterval;
            }
            Thread.Sleep(4);
        }
        Require(direction * (latest.Position.J5 - start) >= 3, "Gripper did not travel in the target direction.");
        Release();
    }

    private void DriveFor(CommandMode mode, JointValues command, double seconds)
    {
        double nextSend = 0;
        WaitFor(() =>
        {
            double now = ShenhaoUdp.Now;
            if (now >= nextSend)
            {
                Send(mode, command);
                nextSend = now + SendInterval;
            }
            return false;
        }, seconds);
    }

    private void Release()
    {
        DriveFor(CommandMode.JointVelocity, default, 3 * SendInterval);
        ReceiveFor(0.40);
    }

    private void ReceiveFor(double seconds) => WaitFor(() => false, seconds);

    private bool WaitFor(Func<bool> condition, double seconds)
    {
        double until = ShenhaoUdp.Now + seconds;
        do
        {
            ReadFeedback();
            if (condition())
                return true;
            Thread.Sleep(4);
        } while (ShenhaoUdp.Now < until);
        return false;
    }

    private double Send(CommandMode mode, JointValues command)
    {
        Require(link.TrySend(mode, command, out double sentAt, out string error), error);
        return sentAt;
    }

    private void ReadFeedback()
    {
        link.DrainFeedback(onFeedback, out string error);
        Require(error == null, error);
    }

    private void RecordFeedback(Feedback feedback)
    {
        Require(feedback.GripperStatus == 0 && feedback.GripperForce == 0, "Disabled tactile fields must remain zero.");
        latest = feedback;
        feedbackCount++;
        latency.Observe(feedback.ReceivedAt, feedback.Position.J1);
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
