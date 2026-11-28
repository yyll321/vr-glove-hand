"""Summarize U3b contacts and render the completed 60 s Play trace."""

import argparse
from bisect import bisect_right
import hashlib
import io
import json
import math
import struct

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from u3_diagnose import CONTACT_N, ROTATION_DEG, angle_deg
from u3_scene import BLOCKS, OUTPUT, build_scene


DURATION = 60
FPS = 20
WIDTH, HEIGHT = 800, 450
FINGERS = ("thumb", "index", "middle")


def chunk(tag, payload):
    return tag + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) % 2 else b"")


def write_avi(path, frames):
    count = DURATION * FPS
    buffer_size = WIDTH * HEIGHT * 3
    avi = struct.pack("<14I", 1000000 // FPS, buffer_size * FPS, 0, 0x10, count,
                      0, 1, buffer_size, WIDTH, HEIGHT, 0, 0, 0, 0)
    stream = struct.pack("<4s4sIHH8I4h", b"vids", b"MJPG", 0, 0, 0, 0, 1, FPS, 0, count,
                         buffer_size, 0xFFFFFFFF, 0, 0, 0, WIDTH, HEIGHT)
    bitmap = struct.pack("<IiiHH4sIiiII", 40, WIDTH, HEIGHT, 1, 24, b"MJPG", buffer_size, 0, 0, 0, 0)
    headers = chunk(b"LIST", b"hdrl" + chunk(b"avih", avi) +
                    chunk(b"LIST", b"strl" + chunk(b"strh", stream) + chunk(b"strf", bitmap)))
    index = bytearray()
    with path.open("wb") as file:
        file.write(b"RIFF\0\0\0\0AVI " + headers + b"LIST\0\0\0\0movi")
        origin = file.tell() - 4
        for i, frame in enumerate(frames):
            if i >= count:
                raise ValueError("Excess U3 video frames")
            offset = file.tell() - origin
            encoded = io.BytesIO()
            frame.save(encoded, format="JPEG", quality=79)
            jpeg = encoded.getvalue()
            file.write(chunk(b"00dc", jpeg))
            index.extend(struct.pack("<4sIII", b"00dc", 0x10, offset, len(jpeg)))
            if (i + 1) % 200 == 0:
                print(f"Rendered {i + 1}/{count} frames", flush=True)
        if len(index) != count * 16:
            raise ValueError("Incomplete U3 video")
        end = file.tell()
        file.write(chunk(b"idx1", index))
        full_length = file.tell()
        file.seek(origin - 4)
        file.write(struct.pack("<I", end - origin))
        file.seek(4)
        file.write(struct.pack("<I", full_length - 8))


def video_frames(records):
    times = [row["time_s"] for row in records]
    world = build_scene()
    data, model = world.data, world.model
    model.vis.global_.offwidth = max(model.vis.global_.offwidth, WIDTH)
    model.vis.global_.offheight = max(model.vis.global_.offheight, HEIGHT)
    free = [model.joint(block.name + "_free").qposadr[0] for block in BLOCKS]
    cam = mj.MjvCamera()
    cam.lookat[:] = (0.079, -0.015, 0.102)
    cam.azimuth = 104
    cam.elevation = -26
    cam.distance = 0.66
    heading = ImageFont.load_default(size=21)
    note = ImageFont.load_default(size=16)
    with mj.Renderer(model, height=HEIGHT, width=WIDTH) as renderer:
        for index in range(FPS * DURATION):
            t = index / FPS
            row = records[max(0, bisect_right(times, t) - 1)]
            state = row["world"]
            data.time = row["time_s"]
            data.qpos[world.addresses] = row["qpos_rad"]
            data.qpos[world.wrist_qpos] = state["wrist_m"]
            for address, pose in zip(free, state["blocks"], strict=True):
                data.qpos[address:address + 3] = pose["pos_m"]
                data.qpos[address + 3:address + 7] = pose["quat_wxyz"]
            mj.mj_forward(model, data)
            renderer.update_scene(data, camera=cam)
            frame = Image.fromarray(renderer.render())
            text = ImageDraw.Draw(frame)
            text.rectangle((0, 0, WIDTH, 57), fill="#111922")
            text.text((12, 7), f"WA100 U3b  |  {row['phase'].replace('_', ' ').upper()}", font=heading, fill="#F0F5FA")
            text.text((WIDTH - 13, 9), f"{t:05.2f} s", font=heading, fill="#F0F5FA", anchor="ra")
            text.text((12, 34), "Recorded MuJoCo states  /  Unity Play and HandDriver UDP replay", font=note, fill="#B2C4D2")
            text.rectangle((0, HEIGHT - 37, WIDTH, HEIGHT), fill="#111922")
            thumb, index_finger, middle, ring, little = state["tip_n"]
            values = f"T {thumb:.2f}   I {index_finger:.2f}   M {middle:.2f}   R {ring:.2f}   L {little:.2f}"
            text.text((12, HEIGHT - 28), values + f"    |    Sum {state['normal_sum_n']:.2f} N", font=note, fill="#F0F5FA")
            yield frame


def block_series(records, index):
    label = BLOCKS[index].name.split("_")[0]
    grip = [row for row in records if row["phase"] == f"{label}_grip"]
    lifting = [row for row in records if row["phase"] in (f"{label}_lift", f"{label}_hold")]
    hold = [row for row in records if row["phase"] == f"{label}_hold"]
    if not grip or not lifting:
        return None, np.full(len(records), np.nan)

    reference = grip[0]["world"]["blocks"][index]["quat_wxyz"]
    angles = np.array([angle_deg(row["world"]["blocks"][index]["quat_wxyz"], reference) for row in records])
    by_time = {row["time_s"]: angle for row, angle in zip(records, angles, strict=True)}
    phases = {f"{label}_{phase}" for phase in ("grip", "lift", "hold", "lower", "release", "retreat")}
    manipulation = [row for row in records if row["phase"] in phases]
    loss = next((row for row in lifting if min(row["world"]["tip_n"][:3]) < CONTACT_N), None)
    max_row = max(manipulation, key=lambda row: by_time[row["time_s"]])
    contact = grip[-1]["world"]
    stats = {
        "orientation_reference_s": grip[0]["time_s"],
        "max_rotation_deg": by_time[max_row["time_s"]],
        "max_rotation_s": max_row["time_s"],
        "max_rotation_lift_hold_deg": max(by_time[row["time_s"]] for row in lifting),
        "first_required_finger_loss_s": loss["time_s"] if loss else None,
        "rotation_at_loss_deg": by_time[loss["time_s"]] if loss else None,
        "rotation_before_loss_deg": max((by_time[row["time_s"]] for row in lifting
            if loss and loss["time_s"] - 0.5 <= row["time_s"] < loss["time_s"]), default=None),
        "regained_support_before_lowering": any(row["world"]["on_plane"][index] for row in lifting
                                                if loss and row["time_s"] > loss["time_s"]),
        "force_channels": {},
    }
    stats["rotated_out"] = (stats["rotation_before_loss_deg"] or 0) > ROTATION_DEG
    hold_worlds = [row["world"] for row in hold]
    for finger, name in enumerate(FINGERS):
        normal = [row["tip_n"][finger] for row in hold_worlds]
        depths = [row["point_z_mm"][finger] for row in hold_worlds if row["point_count"][finger]]
        stats["force_channels"][name] = {
            "prelift_n": contact["tip_n"][finger],
            "min_lift_hold_n": min(row["world"]["tip_n"][finger] for row in lifting),
            "hold_range_n": [min(normal), max(normal)] if normal else None,
            "prelift_point_count": contact["point_count"][finger],
            "median_hold_point_count": float(np.median([row["point_count"][finger] for row in hold_worlds])) if hold else None,
            "median_hold_span_mm": float(np.median([row["point_span_mm"][finger] for row in hold_worlds])) if hold else None,
            "median_hold_height_from_com_mm": float(np.median(depths)) if depths else None,
        }
    display = np.where([row["time_s"] >= grip[0]["time_s"] for row in records], angles, np.nan)
    return stats, display


def plot(path, records, rotations, failures):
    times = np.asarray([row["time_s"] for row in records])
    forces = np.array([row["world"]["tip_n"] + [row["world"]["normal_sum_n"]] for row in records])
    heights = np.array([[block["pos_m"][2] for block in row["world"]["blocks"]] for row in records])
    heights = (heights - heights[0]) * 1000
    highlights = [(next(row["time_s"] for row in records if row["phase"] == phase), title)
                  for phase, title in (("abs_lift", "ABS lift"), ("steel_lift", "Steel lift"))]
    canvas = Image.new("RGB", (1440, 1082), "#101923")
    draw = ImageDraw.Draw(canvas)
    title = ImageFont.load_default(size=32)
    font = ImageFont.load_default(size=22)
    small = ImageFont.load_default(size=18)
    foreground, grid = "#EDF4FB", "#304152"
    palette = ("#FFAA63", "#64DDE2", "#BDB1FF", "#80D093", "#7BAEFF", "#FFFFFF")
    draw.text((88, 21), "U3b three-finger grasp  |  force, block rise and rotation", font=title, fill=foreground)

    def panel(top, bottom, values, limits, names, colors, ticks, name, height_floor=None):
        left, right = 90, 1406
        y_min, y_max = limits
        x = lambda t: left + t / DURATION * (right - left)
        y = lambda value: bottom - (value - y_min) / (y_max - y_min) * (bottom - top)
        draw.text((left, top - 37), name, font=font, fill=foreground)
        for value in ticks:
            draw.line((left, y(value), right, y(value)), fill=grid, width=1)
            draw.text((left - 9, y(value)), f"{value:g}", font=small, fill=foreground, anchor="rm")
        for t in range(0, 61, 10):
            draw.line((x(t), top, x(t), bottom), fill=grid, width=1)
            draw.text((x(t), bottom + 8), f"{t}", font=small, fill=foreground, anchor="mt")
        for t, label in highlights:
            draw.line((x(t), top, x(t), bottom), fill="#63768B", width=2)
            if height_floor is not None:
                draw.text((x(t) + 8, top - 26), label, font=small, fill=foreground)
        for t in failures:
            draw.line((x(t), top, x(t), bottom), fill="#FF8C93", width=2)
        if height_floor is not None:
            for x0 in range(left, right, 15):
                draw.line((x0, y(height_floor), min(x0 + 8, right), y(height_floor)), fill="#CDD9E4", width=2)
        for i, color in enumerate(colors):
            valid = np.isfinite(values[:, i])
            draw.line(list(zip(x(times[valid]), y(values[valid, i]))), fill=color, width=3)
        for i, (label, color) in enumerate(zip(names, colors, strict=True)):
            x0 = right - len(names) * 115 + i * 115
            draw.line((x0, top - 24, x0 + 28, top - 24), fill=color, width=4)
            draw.text((x0 + 32, top - 33), label, font=small, fill=foreground)

    upper = max(1.0, math.ceil(forces.max()))
    panel(101, 325, forces, (0, upper), ("Thumb", "Index", "Middle", "Ring", "Little", "Sum"), palette,
          np.linspace(0, upper, 5), "Normal force (N)")
    block_colors = ("#FFAA63", "#64DDE2")
    panel(403, 660, heights, (min(-5, math.floor(heights.min())), 130), ("ABS", "Steel"), block_colors,
          (0, 30, 60, 90, 120), "Rise from rest (mm)", height_floor=120)
    turn_limit = max(5, 5 * math.ceil(np.nanmax(rotations) / 5))
    panel(750, 1004, rotations, (0, turn_limit), ("ABS", "Steel"), block_colors,
          np.linspace(0, turn_limit, 5), "Rotation from grasp start (deg)")
    draw.text((745, 1048), "MuJoCo time (s)", font=font, fill=foreground, anchor="ma")
    canvas.save(path, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-only", action="store_true", help="summarize the available trace, including stopped tests")
    args = parser.parse_args()
    static = json.loads((OUTPUT / "gate1_static.json").read_text(encoding="utf-8"))
    native = json.loads((OUTPUT / "unity_report.json").read_text(encoding="utf-8-sig"))
    trace = (OUTPUT / "trace.jsonl").read_bytes()
    data = [json.loads(line) for line in trace.decode("utf-8-sig").splitlines() if line.strip()]
    times = np.array([row["time_s"] for row in data])
    if len(times) != native["frames"] or times[0] != 0 or not np.all(np.diff(times) > 0):
        raise ValueError("The Unity trace is incomplete or out of order")
    cases, rotations = zip(*(block_series(data, index) for index in range(len(BLOCKS))), strict=True)
    summary = {
        **native,
        "scope": "MuJoCo free-body physics in air with Unity Play and isolated HandDriver replay",
        "gate1_static": static,
        "service": json.loads((OUTPUT / "service_report.json").read_text(encoding="utf-8")),
        "trace_sha256": hashlib.sha256(trace).hexdigest(),
        "grasp_metrics": {block.name: case for block, case in zip(BLOCKS, cases, strict=True)},
    }
    report = OUTPUT / "report.json"
    report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if args.report_only:
        print(json.dumps(summary["grasp_metrics"]))
        return
    if static["status"] != "pass" or native["status"] != "physical_gates_passed" or any(
            native[name]["status"] != "pass" for name in ("gate2_contact", "gate3_abs", "gate4_steel")):
        raise RuntimeError("Complete gates 1–4 before generating U3b media")
    if times[-1] < DURATION - 1e-8 or np.diff(times).max() > 0.25:
        raise ValueError("The 60 s U3b trace is incomplete")
    temporary = OUTPUT / "u3_trial.avi.partial"
    final = OUTPUT / "u3_trial.avi"
    timeline = OUTPUT / "u3_timeline.png"
    write_avi(temporary, video_frames(data))
    losses = [case["first_required_finger_loss_s"] for case in cases if case["first_required_finger_loss_s"] is not None]
    plot(timeline, data, np.column_stack(rotations), losses)
    with Image.open(timeline) as image:
        image.verify()
    temporary.replace(final)
    summary["gate5_media"] = {"status": "pass", "video": final.name, "timeline": timeline.name,
                             "duration_s": DURATION, "fps": FPS, "frames": DURATION * FPS,
                             "video_bytes": final.stat().st_size, "timeline_bytes": timeline.stat().st_size,
                             "max_trace_gap_s": float(np.diff(times).max())}
    summary["status"] = "pass"
    report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["gate5_media"]))


if __name__ == "__main__":
    main()
