// Console checks for the dependency-free Unity guide, using synthetic angles.
using System;
using System.IO;
using System.Globalization;
using System.Linq;

static class GlovePinchGuideTests
{
    static long now = 1000000;

    static float[] Frame(float root, float curl, float index = 0)
    {
        var raw = new float[24];
        raw[2] = -root * 60;
        raw[0] = -curl * 50;
        raw[6] = -index * 45;
        return raw;
    }

    static void Hold(GlovePinchGuide guide, float[] frame)
    {
        for (int i = 0; i < 45; i++) guide.Observe("right", now += 20000, frame);
        guide.Record(now);
    }

    static void Check(bool ok, string name)
    {
        if (!ok) throw new Exception(name);
    }

    // Use the same eight button clicks as the editor, with the first two
    // trials for calibration and the remaining trial held out.
    static void CheckWearing(string csv)
    {
        var groups = File.ReadLines(csv).Skip(1).Select(line => line.Split(','))
            .GroupBy(row => (wrist: row[2], trial: row[3], pose: row[4]))
            .ToDictionary(group => group.Key, group => group.ToArray());
        foreach (string wrist in new[] { "0", "1" })
        {
            var guide = new GlovePinchGuide();
            var sequence = new[] { ("1", "open"), ("1", "oppose"), ("1", "curl"), ("1", "both"),
                                   ("1", "hover"), ("1", "touch"), ("2", "hover"), ("2", "touch") };
            void Feed(string[] row, long timestamp)
            {
                var values = row.Skip(5).Select(x => float.Parse(x, CultureInfo.InvariantCulture)).ToArray();
                guide.Observe(row[1], now = timestamp, values);
            }
            foreach (var (trial, pose) in sequence)
            {
                var samples = groups[(wrist, trial, pose)];
                long offset = now + 500000 - long.Parse(samples[0][0]);
                foreach (var row in samples) Feed(row, offset + long.Parse(row[0]));
                guide.Record(now);
                if (guide.Error == null) continue;
                Console.WriteLine($"Wrist {wrist} after {guide.Count} holds, rejected {pose} {guide.Error}");
                break;
            }
            Console.WriteLine($"Wrist {wrist} ready {guide.Ready} axes {guide.ThumbReady}");
            if (!guide.Ready && !guide.ThumbReady) continue;
            foreach (string pose in new[] { "oppose", "both", "curl", "hover", "touch", "release" })
            {
                var samples = groups[(wrist, "3", pose)];
                long end = long.Parse(samples[samples.Length - 1][0]);
                long offset = now + 500000 - long.Parse(samples[0][0]);
                var scores = samples.Where(row => long.Parse(row[0]) >= end - 750000).Select(row => {
                    Feed(row, offset + long.Parse(row[0]));
                    return new[] { guide.Weight, guide.Opposition, guide.Flexion, guide.ThumbConfidence };
                }).ToArray();
                Console.WriteLine(pose + " mean guide, yaw, flex, confidence " +
                    string.Join(" ", Enumerable.Range(0, 4).Select(i => scores.Average(s => s[i]).ToString("F3"))));
            }
        }
    }

    // Replay recorded packets through the actual session guide, without
    // creating a persistent personal profile or changing the source CSV.
    static void SessionReplay(string file, string trial)
    {
        var rows = File.ReadLines(file).Skip(1).Select(x => x.Split(',')).ToArray();
        var guide = new GlovePinchGuide(sessionOnly: true);
        void Send(string[] row)
        {
            var angles = row.Skip(5).Select(x => float.Parse(x, CultureInfo.InvariantCulture)).ToArray();
            guide.Observe(row[1], long.Parse(row[0]) + 1, angles);
        }
        int index = int.Parse(trial);
        var sequence = new[] { ((index-1).ToString(), index == 1 ? "neutral" : "release"),
                               (trial,"hover"), (trial,"touch") };
        foreach (var (round, pose) in sequence)
        {
            var segment = rows.Where(r => r[2]=="0" && r[3]==round && r[4]==pose).ToArray();
            Check(segment.Length > 0, "capture must include all three holds");
            foreach (var row in segment) Send(row);
            guide.Record(long.Parse(segment.Last()[0]) + 1);
            if (guide.Error != null) { Console.WriteLine("Rejected " + pose + " " + guide.Error); return; }
        }
        Check(guide.Ready, "session ready");
        long offset = long.Parse(rows.Last(r => r[2]=="0" && r[3]==trial && r[4]=="touch")[0]) + 1000000;
        using var output = new StreamWriter(Path.Combine(Path.GetDirectoryName(file), "session-replay-" + trial + ".csv"));
        output.WriteLine("t_us,weight");
        foreach (var row in rows)
        {
            string original = row[0];
            row[0] = (long.Parse(original) + offset).ToString();
            Send(row);
            output.WriteLine(original + "," + guide.Wa100Signal.ToString("R", CultureInfo.InvariantCulture));
        }
    }

    static void UnityReplay(string file)
    {
        var guide = new GlovePinchGuide(sessionOnly: true);
        int phase = 0;
        long stamp = 0;
        using var output = new StreamWriter(Path.Combine(Path.GetDirectoryName(file), "session-replay.csv"));
        output.WriteLine("source_us,signal");
        foreach (var line in File.ReadLines(file).Skip(1))
        {
            var row = line.Split(',');
            if (row[3] == "" && stamp == 0) continue;
            int next = int.Parse(row[0]);
            if (next != phase && phase < 3)
            {
                guide.Record(stamp);
                Check(guide.Count == phase + 1, guide.Error);
            }
            phase = next;
            stamp = long.Parse(row[2]);
            guide.Observe(row[3], stamp, row.Skip(4).Select(x => float.Parse(x, CultureInfo.InvariantCulture)).ToArray());
            output.WriteLine(stamp + "," + guide.Wa100Signal.ToString("R", CultureInfo.InvariantCulture));
        }
        Check(phase == 12 && guide.Ready, "incomplete session");
    }

    static void Main(string[] args)
    {
        var session = new GlovePinchGuide(sessionOnly: true);
        Hold(session, Frame(0, 0));
        Hold(session, Frame(.1f, .96f, .33f));
        Hold(session, Frame(.1f, .96f, .33f));
        Check(!session.Ready && session.Count == 2 && session.Error != null, "reject ambiguous endpoints");
        Hold(session, Frame(.35f, .7f, .9f));
        Check(session.Ready && !session.ThumbReady, "short calibration must not override thumb axes");
        float previous = 0;
        for (int i = 0; i <= 10; i++)
        {
            float t = i / 10f;
            session.Observe("right", now += 20000, Frame(.1f + .25f*t, .96f - .26f*t, .33f + .57f*t));
            Check(session.Weight >= previous, "opposing curl directions must still approach");
            previous = session.Weight;
        }
        Check(previous > .99f, "actual touch with decreasing thumb curl");
        session.Observe("right", now += 20000, Frame(0, 0));
        Check(session.Weight == 0, "short guide releases");
        session.Observe("right", now += 20000, Frame(.1f, .96f, .33f));
        Check(Math.Abs(session.Weight-.86f)<.01f, "short guide hover");
        Check(Math.Abs(session.Wa100Signal-.908f)<.001f, "WA100 hover scale");
        foreach (var leading in new[] { Frame(.1f, .96f, .9f), Frame(.35f, .7f, .33f), Frame(.35f, .7f, .49f) })
        {
            session.Observe("right", now += 20000, leading);
            Check(Math.Abs(session.Weight-.86f)<.01f, "one leading digit must neither reopen nor close");
        }
        session.Observe("right", now += 2000000, Frame(.35f, .7f, .9f));
        Check(!session.Ready && session.Weight == 0 && session.Count == 0, "discard disconnected session");
        Hold(session, Frame(0, 0));
        Hold(session, Frame(.9f, .9f, .3f));
        Hold(session, Frame(.9f, .9f, .75f));
        Check(session.Ready && session.SessionWarning != null, "flag saturated thumb demonstration");
        string directory = Path.Combine(AppContext.BaseDirectory, Guid.NewGuid().ToString("N"));
        var guide = new GlovePinchGuide(directory);
        guide.Record(now);
        Check(guide.Count == 0 && guide.Error != null, "missing frame must be explained");
        Hold(guide, Frame(0, 0));
        Hold(guide, Frame(1, 0));
        Hold(guide, Frame(0, 1));
        Hold(guide, Frame(1, 1));
        Check(guide.ThumbReady, "distinct thumb axes");
        guide.UndoHold();
        Check(guide.Count == 3 && !guide.ThumbReady && guide.ThumbConfidence == 0, "undo invalidates axes");
        Hold(guide, Frame(1, 1));
        Check(guide.ThumbReady && guide.Count == 4, "redo fourth hold");
        guide.Observe("right", now += 20000, Frame(.625f, .375f));
        Check(Math.Abs(guide.Opposition - .625f) < .01f && Math.Abs(guide.Flexion - .375f) < .01f,
              "simultaneous partial axes");
        var hover = Frame(.6f, .5f, .3f);
        var pinch = Frame(.7f, .6f, .55f);
        Hold(guide, hover);
        Hold(guide, hover);
        Check(!guide.Ready && guide.Count == 5 && guide.Error != null, "indistinguishable holds");
        Hold(guide, pinch);
        Hold(guide, Frame(.1f, .8f, .9f));
        Check(guide.Count == 6 && guide.Error != null, "poor repeatability");
        Hold(guide, hover);
        Check(!Directory.Exists(directory), "incomplete calibration must not replace old profile");
        Hold(guide, pinch);
        Check(guide.Ready, "repeatable holds");
        var next = new GlovePinchGuide(directory);
        next.Observe("right", now += 20000, hover);
        Check(next.Ready && next.ThumbReady && Math.Abs(next.Weight - .86f) < .01f,
              "restore after play " + guide.StorageStatus + " " + next.StorageStatus);
        var other = new GlovePinchGuide(directory);
        other.Observe("other", now += 20000, pinch);
        Check(!other.Ready, "isolate roles");
        var reset = new GlovePinchGuide(directory, false);
        Hold(reset, Frame(0, 0));
        Check(!reset.Ready && reset.Count == 1, "restart while preserving disk copy");
        string file = Directory.GetFiles(directory)[0];
        File.WriteAllBytes(file, new byte[] { 1 });
        var broken = new GlovePinchGuide(directory);
        broken.Observe("right", now += 20000, pinch);
        Check(!broken.Ready && broken.StorageStatus != null, "reject partial file");
        File.Delete(file);
        Directory.Delete(directory);
        guide.Observe("right", now += 20000, pinch);
        Check(guide.Weight > .99f, "tip pose");
        guide.Observe("wrong", now += 20000, hover);
        guide.Observe("right", now - 40000, hover);
        Check(guide.Weight > .99f && !guide.Fresh(now + 200000), "role and time");
        guide.Observe("right", now += 20000, hover);
        Check(Math.Abs(guide.Weight - .86f) < .01f, "hover");
        guide.Observe("right", now += 20000, Frame(1, 1));
        Check(guide.Weight == 0, "thumb alone");
        var bad = new GlovePinchGuide();
        for (int i = 0; i < 4; i++) Hold(bad, Frame(0, 0));
        Check(!bad.ThumbReady, "saturated thumb must not override the base calibration");
        Console.WriteLine("GlovePinchGuide checks passed");
        if (args.Length == 1) CheckWearing(args[0]);
        if (args.Length == 2 && args[0] == "--unity") UnityReplay(args[1]);
        else if (args.Length == 2) SessionReplay(args[0], args[1]);
    }
}
