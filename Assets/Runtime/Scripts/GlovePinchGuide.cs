using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

// A personal right-glove guide. Its output is a continuous pose
// weight, never a measurement of electrical or mechanical contact.
public sealed class GlovePinchGuide
{
    public static readonly string[] RightKeys = BuildKeys();
    static string[] BuildKeys()
    {
        var keys = new string[24];
        for (int i = 0; i < keys.Length; i++) keys[i] = "r" + i;
        return keys;
    }

    public static readonly string[] Prompts = {
        "自然张开右手", "四指不动，拇指充分对掌", "拇指根回到掌缘，只充分弯拇指",
        "四指放松，拇指充分对掌并弯曲", "拇食指尖相对，留约 1 厘米", "拇食轻触",
        "先松手，再次留约 1 厘米", "再次轻触，不用力捏"
    };
    // r4 closely follows r5 in the recordings. Do not count it twice.
    static readonly int[] Channels = { 0, 1, 2, 3, 20, 5, 6, 7 };
    static readonly float[] Spans = { 55, 50, 70, 60, 42, 60, 45, 20 };
    const int Hover = 4, Touch = 5;
    const long MaxAgeUs = 200000;
    readonly Queue<(long time, float[] values)> recent = new Queue<(long, float[])>();
    readonly float[][] poses = new float[Prompts.Length][];
    readonly float[] noise = new float[Prompts.Length];
    readonly string directory;
    readonly bool loadSaved;
    const int Format = 1;
    public string StorageStatus { get; private set; }
    public int RecentCount => recent.Count;
    public GlovePinchGuide(string directory = null, bool loadSaved = true)
    {
        this.directory = directory;
        this.loadSaved = loadSaved;
    }

    string FileName()
    {
        // Never interpret a role received over UDP as a path.
        using var hash = System.Security.Cryptography.SHA256.Create();
        string key = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(Role))).Replace("-", "");
        return Path.Combine(directory, "right-" + key + ".bin");
    }

    void Store(bool save)
    {
        if (directory == null) return;
        try
        {
            string file = FileName();
            if (save)
            {
                Directory.CreateDirectory(directory);
                string temp = file + ".tmp";
                using (var writer = new BinaryWriter(File.Create(temp)))
                {
                    writer.Write(Format);
                    writer.Write(Role);
                    foreach (var pose in poses) foreach (float value in pose) writer.Write(value);
                }
                if (File.Exists(file)) File.Replace(temp, file, null);
                else File.Move(temp, file);
                StorageStatus = "已保存到本机，下次同角色自动读取。";
                return;
            }
            if (!File.Exists(file)) return;
            using var reader = new BinaryReader(File.OpenRead(file));
            if (reader.BaseStream.Length > 1024 || reader.ReadInt32() != Format || reader.ReadString() != Role)
                throw new InvalidDataException();
            var loaded = new float[poses.Length][];
            for (int i = 0; i < loaded.Length; i++)
            {
                loaded[i] = new float[Channels.Length];
                for (int j = 0; j < Channels.Length; j++)
                {
                    float value = reader.ReadSingle();
                    if (!float.IsFinite(value) || Math.Abs(value) > 360f / Spans[j]) throw new InvalidDataException();
                    loaded[i][j] = value;
                }
            }
            if (reader.BaseStream.Position != reader.BaseStream.Length) throw new InvalidDataException();
            loaded.CopyTo(poses, 0);
            Count = poses.Length;
            ThumbReady = IndependentAxes();
            StorageStatus = "已读取本机标定。换人或佩戴位置改变后请重标。";
        }
        catch (Exception e) when (e is IOException || e is InvalidDataException || e is UnauthorizedAccessException || e is FormatException)
        {
            StorageStatus = (save ? "保存失败，本次仍有效。" : "读取失败，请重标。") + e.Message;
        }
    }
    long last;
    public string Role { get; private set; }
    public int Count { get; private set; }
    public bool Ready => Count == poses.Length;
    public float Weight { get; private set; }
    public bool ThumbReady { get; private set; }
    public float Opposition { get; private set; }
    public float Flexion { get; private set; }
    public float ThumbConfidence { get; private set; }
    public string Error { get; private set; }
    public bool Fresh(long now) => last > 0 && now >= last && now - last < MaxAgeUs;

    public void Observe(string role, long timeUs, float[] raw)
    {
        if (timeUs <= last || string.IsNullOrEmpty(role) || role.Length > 128 || (Role != null && role != Role) ||
            raw == null || raw.Length != 24) return;
        var values = new float[Channels.Length];
        for (int i = 0; i < Channels.Length; i++)
        {
            float value = raw[Channels[i]];
            if (!float.IsFinite(value) || Math.Abs(value) > 360) return;
            values[i] = value / Spans[i];
        }
        if (timeUs - last >= MaxAgeUs) recent.Clear();
        if (Role == null)
        {
            Role = role;
            if (loadSaved) Store(false);
        }
        last = timeUs;
        recent.Enqueue((last, values));
        while (last - recent.Peek().time > 1100000) recent.Dequeue();
        if (Ready) Weight = Evaluate(values);
        if (ThumbReady) SolveThumb(values);
    }

    static float Distance(float[] a, float[] b)
    {
        float sum = 0;
        for (int i = 0; i < a.Length; i++)
        {
            float d = a[i] - b[i];
            sum += d * d;
        }
        return (float)Math.Sqrt(sum);
    }

    public void Record(long nowUs)
    {
        if (Ready) return;
        if (!Fresh(nowUs))
        {
            Error = "未收到最近 200 ms 内的完整右手帧。请检查 HandDriver、UDP 5555、角色和 r0–r23。";
            return;
        }
        if (recent.Count < 6 || last - recent.Peek().time < 500000)
        {
            Error = "请保持姿势约 1 秒，等收到足够的同一角色新帧后再记录。";
            return;
        }
        // Prefer the latest stable hold. Brief motion while clicking can
        // obscure a good sample, but never accept an older unrelated pose.
        var samples = recent.ToArray();
        recent.Clear();
        var center = new float[Channels.Length];
        float spread = float.MaxValue;
        for (int end = samples.Length - 1; end >= 5 && last - samples[end].time <= 350000; end--)
        {
            int start = end;
            while (start > 0 && samples[end].time - samples[start].time < 550000) start--;
            if (end - start < 5 || samples[end].time - samples[start].time < 500000) continue;
            var buffer = new float[end - start + 1];
            for (int i = 0; i < center.Length; i++)
            {
                for (int j = start; j <= end; j++) buffer[j - start] = samples[j].values[i];
                Array.Sort(buffer);
                center[i] = buffer[buffer.Length / 2];
            }
            for (int j = start; j <= end; j++) buffer[j - start] = Distance(center, samples[j].values);
            Array.Sort(buffer);
            float deviation = buffer[(buffer.Length - 1) * 9 / 10];
            if (deviation > .12f || Distance(center, samples[samples.Length - 1].values) > .25f) continue;
            spread = deviation;
            break;
        }
        if (spread == float.MaxValue)
        {
            Error = "这次动作变化较大。稳住手腕和手指后重录这一步。";
            return;
        }
        if (Count >= Hover)
        {
            float nearestOther = float.MaxValue;
            for (int i = 0; i < Count; i++)
            {
                if (i >= Hover && (Count - i) % 2 == 0) continue;
                float separation = Distance(center, poses[i]);
                if (separation < .055f + 1.5f * (spread + noise[i]))
                {
                    Error = "与「" + Prompts[i] + "」无法区分。请检查手套贴合度，重录或改用自由控制。";
                    return;
                }
                nearestOther = Math.Min(nearestOther, separation);
            }
            if (Count >= Hover + 2 && Distance(center, poses[Count - 2]) > nearestOther * .75f)
            {
                Error = "两次姿势差异过大。保持同一腕角再试，或重新标定。";
                return;
            }
        }
        poses[Count] = center;
        noise[Count++] = spread;
        if (Count == Hover) ThumbReady = IndependentAxes();
        if (Ready) Store(true);
        Error = null;
    }

    public void UndoHold()
    {
        if (Ready || Count == 0) return;
        poses[--Count] = null;
        recent.Clear();
        Weight = 0;
        if (Count < Hover)
        {
            ThumbReady = false;
            ThumbConfidence = Opposition = Flexion = 0;
        }
        StorageStatus = null;
        Error = null;
    }

    // The first four holds define a bilinear surface in the five thumb
    // channels. A collapsed edge or parallel tangents make inversion unsafe.
    bool IndependentAxes()
    {
        for (int i = 0; i <= 4; i++)
        for (int j = 0; j <= 4; j++)
        {
            float aa = 0, ab = 0, bb = 0;
            for (int c = 0; c < 5; c++)
            {
                float a = poses[1][c] - poses[0][c];
                float b = poses[2][c] - poses[0][c];
                float cross = poses[3][c] - poses[0][c] - a - b;
                a += j * .25f * cross;
                b += i * .25f * cross;
                aa += a * a;
                bb += b * b;
                ab += a * b;
            }
            if (Math.Min(aa, bb) < .04f || ab * ab > .90f * aa * bb) return false;
        }
        return true;
    }

    void SolveThumb(float[] values)
    {
        // Bounded coarse search followed by three local refinements.
        float u = .5f, v = .5f, best = float.MaxValue;
        for (int level = 0; level < 4; level++)
        {
            int half = level == 0 ? 5 : 1;
            float step = .1f / (1 << level);
            float startU = u, startV = v;
            for (int i = -half; i <= half; i++)
            for (int j = -half; j <= half; j++)
            {
                float x = startU + i * step, y = startV + j * step;
                if (x < 0 || x > 1 || y < 0 || y > 1) continue;
                float error = 0;
                for (int c = 0; c < 5; c++)
                {
                    float straight = poses[0][c] + x * (poses[1][c] - poses[0][c]);
                    float curled = poses[2][c] + x * (poses[3][c] - poses[2][c]);
                    float d = straight + y * (curled - straight) - values[c];
                    error += d * d;
                }
                if (error >= best) continue;
                best = error;
                u = x;
                v = y;
            }
        }
        Opposition = u;
        Flexion = v;
        // Far from the demonstrated surface, defer to the original profile.
        ThumbConfidence = 1 - Smooth(((float)Math.Sqrt(best) - .08f) / .22f);
    }

    static float Smooth(float t)
    {
        t = Math.Max(0, Math.Min(1, t));
        return t * t * (3 - 2 * t);
    }

    float Evaluate(float[] values)
    {
        float other = float.MaxValue;
        for (int i = 0; i < Hover; i++) other = Math.Min(other, Distance(values, poses[i]));
        float hover = Math.Min(Distance(values, poses[Hover]), Distance(values, poses[Hover + 2]));
        float touch = Math.Min(Distance(values, poses[Touch]), Distance(values, poses[Touch + 2]));
        float near = Math.Min(hover, touch);
        float approach = Smooth(other / Math.Max(.001f, other + near) * 1.5f - .15f);
        // Avoid extrapolating towards touch for unseen poses far from all holds.
        float local = 1 - Smooth((near - .22f) / .38f);
        float finish = Smooth((hover / Math.Max(.001f, hover + touch) - .4f) / .35f);
        return approach * local * (.86f + .14f * finish);
    }
}
