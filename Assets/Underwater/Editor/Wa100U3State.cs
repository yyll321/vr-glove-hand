using System;
using System.IO;
using System.Runtime.Serialization;

namespace UnderwaterBaseline
{
    [Serializable, DataContract]
    public sealed class Wa100U3Pose
    {
        [DataMember] public string name;
        [DataMember] public double[] pos_m, quat_wxyz;

        internal bool Valid(string expected) => name == expected && Wa100U3State.Finite(pos_m, 3) && Wa100U3State.Finite(quat_wxyz, 4) &&
            Math.Abs(quat_wxyz[0] * quat_wxyz[0] + quat_wxyz[1] * quat_wxyz[1] + quat_wxyz[2] * quat_wxyz[2] + quat_wxyz[3] * quat_wxyz[3] - 1) < 0.001;
    }

    [Serializable, DataContract]
    public sealed class Wa100U3State
    {
        [DataMember] public Wa100U3Pose palm;
        [DataMember] public Wa100U3Pose[] blocks;
        [DataMember] public double[] tip_n, touch_n, wrist_m;
        [DataMember] public double normal_sum_n;
        [DataMember] public int loaded_fingers;
        [DataMember] public bool[] on_plane;
        [DataMember] public double[][] pick_wrist_m;
        [DataMember] public int[] point_count;
        [DataMember] public double[] point_z_mm, point_span_mm;

        internal static bool Finite(double[] values, int count)
        {
            if (values?.Length != count) return false;
            foreach (double value in values) if (!double.IsFinite(value)) return false;
            return true;
        }

        internal void Validate()
        {
            if (palm == null || !palm.Valid("base_link") || blocks?.Length != 2 ||
                blocks[0] == null || !blocks[0].Valid("abs_cube") || blocks[1] == null || !blocks[1].Valid("steel_cube") ||
                !Finite(tip_n, 5) || !Finite(touch_n, 5) || !Finite(wrist_m, 2) || !double.IsFinite(normal_sum_n) ||
                loaded_fingers < 0 || loaded_fingers > 5 || on_plane?.Length != 2 || pick_wrist_m?.Length != 2 ||
                !Finite(pick_wrist_m[0], 2) || !Finite(pick_wrist_m[1], 2) || point_count?.Length != 5 ||
                !Finite(point_z_mm, 5) || !Finite(point_span_mm, 5))
                throw new InvalidDataException("Invalid U3 world packet.");
            double sum = 0;
            int active = 0;
            for (int finger = 0; finger < tip_n.Length; finger++)
            {
                double value = tip_n[finger];
                if (value < 0 || point_count[finger] < 0 || point_span_mm[finger] < 0)
                    throw new InvalidDataException("Negative U3 contact force, count, or span.");
                sum += value;
                if (value >= 0.01) active++;
            }
            if (Math.Abs(sum - normal_sum_n) > 1e-6 || active != loaded_fingers)
                throw new InvalidDataException("Inconsistent U3 contact channels.");
        }
    }
}
