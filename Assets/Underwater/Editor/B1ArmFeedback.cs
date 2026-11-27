using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

namespace UnderwaterBaseline
{
    public readonly struct B1ArmFeedback
    {
        public const string Topic = "/JXB_data";
        public const string CsvHeader = "Timestamp,carX,carY,carZ,arm1,arm2,arm3,flag1,ROS_Connected";
        const double DegreesPerRadian = 180 / Math.PI;
        static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;

        public readonly double Arm1Rad, Arm2Rad, Arm3Rad, Flag;
        public float Joint1Deg => (float)(-Arm1Rad * DegreesPerRadian - 90);
        public float Joint2Deg => (float)(Arm2Rad * DegreesPerRadian - 90);
        public float Joint3Deg => (float)(-Arm3Rad * DegreesPerRadian);

        B1ArmFeedback(double arm1, double arm2, double arm3, double flag)
        {
            Arm1Rad = arm1;
            Arm2Rad = arm2;
            Arm3Rad = arm3;
            Flag = flag;
        }

        public static bool TryRead(double[] data, out B1ArmFeedback feedback)
        {
            feedback = default;
            if (data == null || data.Length < 4 || !double.IsFinite(data[3])) return false;
            var candidate = new B1ArmFeedback(data[0], data[1], data[2], data[3]);
            if (!float.IsFinite(candidate.Joint1Deg) || !float.IsFinite(candidate.Joint2Deg) ||
                !float.IsFinite(candidate.Joint3Deg)) return false;
            feedback = candidate;
            return true;
        }

        public readonly struct Frame
        {
            public readonly double Seconds;
            public readonly B1ArmFeedback Feedback;

            internal Frame(double seconds, B1ArmFeedback feedback)
            {
                Seconds = seconds;
                Feedback = feedback;
            }
        }

        public static Frame[] ReadCsv(TextReader reader)
        {
            if (reader.ReadLine() != CsvHeader) throw new FormatException("CSV 列名与旧版 ROS_Data 格式不符。");
            var frames = new List<Frame>();
            DateTime first = default, previous = default;
            int lineNumber = 1;
            string line;
            while ((line = reader.ReadLine()) != null)
            {
                lineNumber++;
                if (string.IsNullOrWhiteSpace(line)) continue;
                string[] fields = line.Split(',');
                if (fields.Length != 9 || !bool.TryParse(fields[8], out bool connected))
                    throw new FormatException($"CSV 第 {lineNumber} 行格式无效。");
                if (!connected) continue;
                var values = new double[4];
                for (int i = 0; i < values.Length; i++)
                    if (!double.TryParse(fields[4+i], NumberStyles.Float, Invariant, out values[i]))
                        throw new FormatException($"CSV 第 {lineNumber} 行关节数据无效。");
                if (!DateTime.TryParseExact(fields[0], "yyyy-MM-dd HH:mm:ss.fff", Invariant,
                        DateTimeStyles.None, out DateTime timestamp) || timestamp < previous ||
                    !TryRead(values, out B1ArmFeedback feedback))
                    throw new FormatException($"CSV 第 {lineNumber} 行的时间或角度无效。");
                if (frames.Count == 0) first = timestamp;
                previous = timestamp;
                frames.Add(new Frame((timestamp - first).TotalSeconds, feedback));
            }
            if (frames.Count == 0) throw new FormatException("CSV 没有 ROS_Connected=True 的有效记录。");
            return frames.ToArray();
        }

        internal static Frame[] Demo()
        {
            var frames = new Frame[81];
            for (int i = 0; i < frames.Length; i++)
            {
                double seconds = i * 0.05;
                double cycle = Math.PI * seconds / 2;
                frames[i] = new Frame(seconds, new B1ArmFeedback(
                    -Math.PI/2 - 0.26*Math.Sin(cycle), Math.PI/2 + 0.16*(1-Math.Cos(cycle)),
                    0.19*Math.Sin(cycle), 0));
            }
            return frames;
        }
    }
}
