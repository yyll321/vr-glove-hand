"""Measure how the original U3 ABS cube rotated before losing contact."""

import argparse
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


LOGS = Path(__file__).resolve().parents[2] / "Logs" / "MuJoCo"
CONTACT_N = 0.10
ROTATION_DEG = 5.0


def angle_deg(quat, reference):
    dot = sum(a * b for a, b in zip(quat, reference, strict=True))
    scale = math.sqrt(sum(a * a for a in quat) * sum(b * b for b in reference))
    return math.degrees(2 * math.acos(min(1.0, abs(dot) / scale)))


def diagnose(rows):
    def abs_quat(row):
        return row["world"]["blocks"][0]["quat_wxyz"]

    grip = next(row for row in rows if row["phase"] == "abs_grip")
    lift = next(row for row in rows if row["phase"] == "abs_lift")
    loss = next(row for row in rows if row["phase"] == "abs_lift" and
                min(row["world"]["tip_n"][i] for i in (0, 2)) < CONTACT_N)
    loss_s = loss["time_s"]
    window = [{"time_s": row["time_s"], "angle_deg": angle_deg(abs_quat(row), abs_quat(grip))}
              for row in rows if loss_s - 0.500 - 1e-8 <= row["time_s"] <= loss_s]
    before = window[:-1]
    maximum = max(before, key=lambda point: point["angle_deg"])
    result = {
        "grasp_start_s": grip["time_s"],
        "lift_start_s": lift["time_s"],
        "first_contact_loss_s": loss_s,
        "loss_contact_threshold_n": CONTACT_N,
        "rotation_threshold_deg": ROTATION_DEG,
        "window_s": 0.5,
        "max_before_loss_deg": maximum["angle_deg"],
        "max_before_loss_s": maximum["time_s"],
        "angle_at_loss_deg": window[-1]["angle_deg"],
        "max_before_loss_from_lift_start_deg": max(angle_deg(abs_quat(row), abs_quat(lift))
            for row in rows if loss_s - 0.500 - 1e-8 <= row["time_s"] < loss_s),
        "classification": "rotated_out" if maximum["angle_deg"] > ROTATION_DEG else "no_rotation_over_threshold",
        "samples": window,
    }
    return result


def plot(result, output):
    width, height = 1050, 560
    image = Image.new("RGB", (width, height), "#111C28")
    canvas = ImageDraw.Draw(image)
    title = ImageFont.load_default(size=30)
    normal = ImageFont.load_default(size=19)
    small = ImageFont.load_default(size=16)
    ink, grid = "#ECF4FA", "#415365"
    left, top, right, bottom = 105, 132, 924, 476
    loss = result["first_contact_loss_s"]
    t0 = loss - result["window_s"]
    ceil_deg = max(10, 5 * math.ceil(result["angle_at_loss_deg"] / 5),
                   5 * math.ceil(result["max_before_loss_deg"] / 5))

    def x(value):
        return left + (value - t0) / (loss - t0) * (right - left)

    def y(value):
        return bottom - value / ceil_deg * (bottom - top)

    canvas.text((left, 23), "U3 ABS cube rotation before loss of contact", font=title, fill=ink)
    summary = (f"Reference at grasp start {result['grasp_start_s']:.3f} s"
               f"    |    Max before loss {result['max_before_loss_deg']:.2f} deg")
    canvas.text((left, 67), summary, font=normal, fill="#B9CCDA")
    canvas.text((left, top - 28), "Orientation change (deg)", font=small, fill=ink)
    for value in range(0, ceil_deg + 1, 5):
        canvas.line((left, y(value), right, y(value)), fill=grid)
        canvas.text((left - 12, y(value)), str(value), anchor="rm", font=small, fill=ink)
    for i in range(6):
        time_s = t0 + 0.1 * i
        canvas.line((x(time_s), top, x(time_s), bottom), fill=grid)
        canvas.text((x(time_s), bottom + 10), f"{time_s:.2f}", anchor="mt", font=small, fill=ink)
    for px in range(left, right, 12):
        canvas.line((px, y(ROTATION_DEG), min(px + 6, right), y(ROTATION_DEG)), fill="#FFA861", width=2)
    canvas.text((left + 9, y(ROTATION_DEG) - 24), "5 deg rotation criterion", font=small, fill="#FFA861")

    points = [(x(point["time_s"]), y(point["angle_deg"])) for point in result["samples"]]
    canvas.line(points, fill="#7CE1DA", width=4)
    canvas.line((right, top, right, bottom), fill="#FF8C93", width=3)
    px, py = points[-1]
    canvas.ellipse((px - 5, py - 5, px + 5, py + 5), fill="#FF8C93")
    canvas.text((right - 12, top + 4), f"First loss {loss:.3f} s", anchor="ra", font=normal, fill="#FF8C93")
    canvas.text((right - 12, top + 29), f"{result['angle_at_loss_deg']:.2f} deg at loss", anchor="ra", font=small,
                fill="#FF8C93")
    canvas.text(((left + right) / 2, 520), "MuJoCo time (s)", anchor="ma", font=normal, fill=ink)
    image.save(output, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, default=LOGS / "U3" / "trace.jsonl")
    parser.add_argument("--output", type=Path, default=LOGS / "U3b")
    args = parser.parse_args()
    source = args.trace.read_bytes()
    records = [json.loads(line) for line in source.decode("utf-8-sig").splitlines() if line.strip()]
    result = diagnose(records)
    result.update(trace=str(args.trace.resolve()), trace_sha256=hashlib.sha256(source).hexdigest())
    args.output.mkdir(parents=True, exist_ok=True)
    plot(result, args.output / "u3_rotation_before_loss.png")
    (args.output / "u3_rotation_diagnosis.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({name: value for name, value in result.items() if name != "samples"}))


if __name__ == "__main__":
    main()
