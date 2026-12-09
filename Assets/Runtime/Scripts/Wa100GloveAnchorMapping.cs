using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;

// Converts one role's calibrated HandDriver samples into six WA100 intents.
// The calibration comes from the operator's angle signals and demonstrations.
public sealed class Wa100GloveAnchorMapping
{
    const float TravelDegrees = 89.95438f;
    const double MaxPacketAgeSeconds = .25;
    const double EnterSeconds = .12;
    const double ExitSeconds = .08;
    const double NeutralSeconds = 1;
    const double OppositionNeutralSettleSeconds = 2;

    [Serializable] sealed class Row { public float[] values; }
    [Serializable] sealed class FreeMapping
    {
        public float[] neutral, closedShift;
        public Row[] axes;
        public Row[] fingerThumbCoupling;
        public OppositionRange oppositionRange;
    }
    [Serializable] sealed class OppositionRange
    {
        public bool enabled;
        public float openDeadbandDegrees, fullInputDegrees;
        public float flexionStartDegrees, flexionEndDegrees, flexionLeakDegrees;
        public float matchRadius;
        public float[] matchScale;
        public Row[] isolatedFlexion, combinedThumb;

        public bool Valid(int channelCount) => float.IsFinite(openDeadbandDegrees) && float.IsFinite(fullInputDegrees) &&
            float.IsFinite(flexionStartDegrees) && float.IsFinite(flexionEndDegrees) && float.IsFinite(flexionLeakDegrees) &&
            openDeadbandDegrees >= 0 && openDeadbandDegrees < fullInputDegrees && fullInputDegrees <= TravelDegrees &&
            flexionStartDegrees >= 0 && flexionStartDegrees < flexionEndDegrees && flexionEndDegrees <= TravelDegrees &&
            flexionLeakDegrees >= 0 && flexionLeakDegrees <= TravelDegrees &&
            float.IsFinite(matchRadius) && matchRadius > 0 && VectorOk(matchScale, channelCount) &&
            RowsOk(isolatedFlexion, channelCount) && RowsOk(combinedThumb, channelCount);

        public void Match(float[] relativeInput, out float isolated, out float combined)
        {
            float flexDistance = NearestDistance(relativeInput, isolatedFlexion, matchScale);
            float bothDistance = NearestDistance(relativeInput, combinedThumb, matchScale);
            float margin = (bothDistance - flexDistance) / Mathf.Max(1e-8f, bothDistance + flexDistance);
            isolated = Confidence(flexDistance, margin);
            combined = Confidence(bothDistance, -margin);
        }

        float Confidence(float distance, float margin)
            => Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(2f * matchRadius, matchRadius, distance)) *
               Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(.15f, .35f, margin));

        public float Evaluate(float baseIntent, float flexion, float isolated, float combined)
        {
            float bend = Mathf.InverseLerp(flexionStartDegrees, flexionEndDegrees, flexion * TravelDegrees);
            float bendWeight = Mathf.SmoothStep(0f, 1f, bend);
            float degrees = baseIntent * TravelDegrees;
            float expanded = Mathf.InverseLerp(openDeadbandDegrees, fullInputDegrees, degrees);
            // Keep the old response in combined motions. Subtract cross-talk only for a matching isolated bend.
            float motion = Mathf.Lerp(expanded, baseIntent, Mathf.Max(bendWeight, combined));
            float corrected = Mathf.InverseLerp(openDeadbandDegrees, fullInputDegrees, degrees - bendWeight * flexionLeakDegrees);
            return Mathf.Lerp(motion, corrected, isolated);
        }
    }
    [Serializable] sealed class Pinch
    {
        public float[] scale;
        public Row[] positive, alternative;
        public float radius;
    }
    [Serializable] sealed class Profile
    {
        public int version;
        public string role, side, captureSha256;
        public string[] channels;
        public FreeMapping free;
        public Pinch indexPinch;
        public bool continuousReady, indexPinchReady, useLiveNeutral, synthetic;
    }

    readonly Profile profile;
    readonly float[] intent = new float[6];
    readonly float[] delta;
    readonly List<float[]> neutralSamples = new List<float[]>();
    float[] liveNeutral;
    double neutralSince = double.NaN;
    double lastFrame = double.NaN, transitionSince = double.NaN;
    bool indexPinchActive;
    float oppositionOutput;

    Wa100GloveAnchorMapping(Profile profile)
    {
        this.profile = profile;
        delta = new float[profile.channels.Length];
    }

    public string Role => profile.role;
    public bool UsesContinuousMapping => profile.continuousReady;
    public bool UsesIndexPinch => profile.indexPinchReady;
    public bool IndexPinchActive => indexPinchActive;
    public bool SamplingNeutral => profile.useLiveNeutral && UsesContinuousMapping && liveNeutral == null;

    public static bool TryCreate(string json, out Wa100GloveAnchorMapping mapping, out string error)
    {
        mapping = null;
        error = null;
        Profile profile;
        try { profile = JsonUtility.FromJson<Profile>(json); }
        catch (ArgumentException) { profile = null; }
        if (profile == null || profile.version != 1 || profile.synthetic || string.IsNullOrEmpty(profile.role) ||
            (profile.side != "r" && profile.side != "l") || string.IsNullOrEmpty(profile.captureSha256) ||
            profile.channels == null || profile.channels.Length < 2 || profile.channels.Length > 24)
        {
            error = "请选择本次真实手套采样生成的 profile.json。";
            return false;
        }
        if (!profile.continuousReady && !profile.indexPinchReady)
        {
            error = "这个标定文件的独立动作与拇食识别均未通过留轮验证。";
            return false;
        }

        for (int i = 0; i < profile.channels.Length; i++)
        {
            var channel = profile.channels[i];
            if (channel == null || !channel.StartsWith(profile.side, StringComparison.Ordinal) ||
                !int.TryParse(channel.Substring(1), NumberStyles.None, CultureInfo.InvariantCulture, out int index) ||
                index >= 24 || Array.IndexOf(profile.channels, channel) != i)
            {
                error = "标定文件包含不匹配或重复的通道。";
                return false;
            }
        }

        int count = profile.channels.Length;
        var free = profile.free;
        var pinch = profile.indexPinch;
        if ((profile.continuousReady && (free == null || !VectorOk(free.neutral, count) ||
             !VectorOk(free.closedShift, count) || !RowsOk(free.axes, count) || free.axes.Length != 6 ||
             (free.oppositionRange?.enabled == true && !free.oppositionRange.Valid(count)) ||
             (free.fingerThumbCoupling != null &&
              (!RowsOk(free.fingerThumbCoupling, 2) || free.fingerThumbCoupling.Length != 4)))) ||
            (profile.indexPinchReady && (pinch == null || !VectorOk(pinch.scale, count) ||
             !RowsOk(pinch.positive, count) || !RowsOk(pinch.alternative, count) ||
             !float.IsFinite(pinch.radius) || pinch.radius <= 0f)))
        {
            error = "标定参数的维度或数值有误。";
            return false;
        }

        mapping = new Wa100GloveAnchorMapping(profile);
        return true;
    }

    static bool VectorOk(float[] values, int size)
        => values != null && values.Length == size && Array.TrueForAll(values, float.IsFinite);

    static bool RowsOk(Row[] rows, int size)
        => rows != null && rows.Length > 0 && Array.TrueForAll(rows, row => row != null && VectorOk(row.values, size));

    public bool TryRead(Network network, out string utc)
    {
        utc = null;
        if (!network || !network.TryGetAngleSnapshot(Role, profile.channels, out var raw, out _, out utc) ||
            !DateTime.TryParse(utc, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out var stamp))
        {
            ResetPinch();
            ResetNeutralSampling();
            return false;
        }
        stamp = stamp.ToUniversalTime();
        double age = (DateTime.UtcNow - stamp).TotalSeconds;
        if (age < 0 || age >= MaxPacketAgeSeconds)
        {
            ResetPinch();
            ResetNeutralSampling();
            return false;
        }

        double frame = stamp.Ticks / (double)TimeSpan.TicksPerSecond;
        if (frame == lastFrame) return !SamplingNeutral;
        if (double.IsNaN(lastFrame) || frame < lastFrame || frame - lastFrame >= MaxPacketAgeSeconds)
        {
            ResetPinch();
            ResetNeutralSampling();
        }
        lastFrame = frame;
        if (SamplingNeutral && !SampleNeutral(raw, frame)) return false;
        if (UsesContinuousMapping) ApplyFreeMapping(raw);
        if (UsesIndexPinch) EvaluatePinch(raw, frame);
        return true;
    }

    bool SampleNeutral(float[] raw, double frame)
    {
        if (double.IsNaN(neutralSince)) neutralSince = frame;
        double settle = profile.free.oppositionRange?.enabled == true ? OppositionNeutralSettleSeconds : 0;
        double elapsed = frame - neutralSince;
        if (elapsed < settle) return false;
        neutralSamples.Add(raw);
        if (elapsed < settle + NeutralSeconds || neutralSamples.Count < 12) return false;
        var column = new float[neutralSamples.Count];
        liveNeutral = new float[raw.Length];
        for (int i = 0; i < raw.Length; i++)
        {
            for (int j = 0; j < column.Length; j++) column[j] = neutralSamples[j][i];
            Array.Sort(column);
            liveNeutral[i] = .5f * (column[(column.Length - 1) / 2] + column[column.Length / 2]);
        }
        ResetNeutralSampling();
        return true;
    }

    void ResetNeutralSampling()
    {
        neutralSamples.Clear();
        neutralSince = double.NaN;
    }

    void ApplyFreeMapping(float[] raw)
    {
        var free = profile.free;
        for (int i = 0; i < raw.Length; i++)
            delta[i] = raw[i] - (liveNeutral == null ? 0f : liveNeutral[i]) - free.neutral[i];
        var range = free.oppositionRange;
        float isolated = 0f, combined = 0f;
        if (range?.enabled == true) range.Match(delta, out isolated, out combined);
        float closure = 0f;
        for (int i = 2; i < intent.Length; i++)
        {
            intent[i] = Mathf.Clamp01(Dot(free.axes[i].values, delta));
            closure += intent[i] * .25f;
        }
        for (int i = 0; i < delta.Length; i++) delta[i] -= closure * free.closedShift[i];
        for (int i = 0; i < 2; i++) intent[i] = Mathf.Clamp01(Dot(free.axes[i].values, delta));
        // Keep the profile's original thumb intents for the other axes' interference compensation.
        oppositionOutput = range?.enabled == true ? range.Evaluate(intent[0], intent[1], isolated, combined) : intent[0];
        if (free.fingerThumbCoupling == null) return;
        for (int i = 0; i < free.fingerThumbCoupling.Length; i++)
        {
            var coupling = free.fingerThumbCoupling[i].values;
            intent[i + 2] = Mathf.Clamp01(intent[i + 2] - coupling[0] * intent[0] - coupling[1] * intent[1]);
        }
    }

    static float Dot(float[] a, float[] b)
    {
        float sum = 0f;
        for (int i = 0; i < a.Length; i++) sum += a[i] * b[i];
        return sum;
    }

    void EvaluatePinch(float[] raw, double stamp)
    {
        var pinch = profile.indexPinch;
        float positive = NearestDistance(raw, pinch.positive, pinch.scale);
        float alternative = NearestDistance(raw, pinch.alternative, pinch.scale);
        float margin = (alternative - positive) / Mathf.Max(1e-8f, alternative + positive);
        bool indicated = indexPinchActive
            ? positive <= 1.15f * pinch.radius && margin >= .10f
            : positive <= pinch.radius && margin >= .20f;
        if (indicated == indexPinchActive)
        {
            transitionSince = double.NaN;
            return;
        }
        if (double.IsNaN(transitionSince)) transitionSince = stamp;
        if (stamp - transitionSince < (indicated ? EnterSeconds : ExitSeconds)) return;
        indexPinchActive = indicated;
        transitionSince = double.NaN;
    }

    static float NearestDistance(float[] raw, Row[] samples, float[] scale)
    {
        float nearest = float.PositiveInfinity;
        foreach (var row in samples)
        {
            float squared = 0f;
            for (int i = 0; i < raw.Length; i++)
            {
                float residual = (raw[i] - row.values[i]) * scale[i];
                squared += residual * residual;
            }
            nearest = Mathf.Min(nearest, squared);
        }
        return Mathf.Sqrt(nearest);
    }

    void ResetPinch()
    {
        indexPinchActive = false;
        transitionSince = double.NaN;
    }

    public bool TryGetTarget(string joint, out float degrees)
    {
        degrees = 0f;
        if (!UsesContinuousMapping) return false;
        switch (joint)
        {
            case "Thumb_J1_Yaw": degrees = -oppositionOutput; break;
            case "Thumb_J1_Pitch": break;
            case "Thumb_J2": degrees = intent[1]; break;
            case "Thumb_J3": degrees = -intent[1]; break;
            case "Index_Finger_J1":
            case "Index_Finger_J2": degrees = intent[2]; break;
            case "Middle_Finger_J1":
            case "Middle_Finger_J2": degrees = intent[3]; break;
            case "Ring_Finger_J1":
            case "Ring_Finger_J2": degrees = intent[4]; break;
            case "Little_Finger_J1":
            case "Little_Finger_J2": degrees = intent[5]; break;
            default: return false;
        }
        degrees *= TravelDegrees;
        return true;
    }
}
