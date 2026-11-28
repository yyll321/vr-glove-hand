"""Render the completed U3 state trace into one 60 s AVI and its force/height timeline."""

from bisect import bisect_right
import io
import json
import math
import struct

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from u3_scene import BLOCKS, OUTPUT, build_scene


DURATION = 60
FPS = 20
WIDTH, HEIGHT = 800, 450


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
            text.text((12, 7), f"WA100 U3  |  {row['phase'].replace('_', ' ').upper()}", font=heading, fill="#F0F5FA")
            text.text((WIDTH - 13, 9), f"{t:05.2f} s", font=heading, fill="#F0F5FA", anchor="ra")
            text.text((12, 34), "Recorded MuJoCo states  /  Unity Play and HandDriver UDP replay", font=note, fill="#B2C4D2")
            text.rectangle((0, HEIGHT - 37, WIDTH, HEIGHT), fill="#111922")
            thumb, index_finger, middle, ring, little = state["tip_n"]
            values = f"T {thumb:.2f}   I {index_finger:.2f}   M {middle:.2f}   R {ring:.2f}   L {little:.2f}"
            text.text((12, HEIGHT - 28), values + f"    |    Sum {state['normal_sum_n']:.2f} N", font=note, fill="#F0F5FA")
            yield frame


def plot(path, records):
    times = np.asarray([row["time_s"] for row in records])
    forces = np.array([row["world"]["tip_n"] + [row["world"]["normal_sum_n"]] for row in records])
    heights = np.array([[block["pos_m"][2] for block in row["world"]["blocks"]] for row in records])
    heights = (heights - heights[0]) * 1000
    highlights = [(next(row["time_s"] for row in records if row["phase"] == phase), title)
                  for phase, title in (("abs_lift", "ABS lift"), ("steel_lift", "Steel lift"))]
    canvas = Image.new("RGB", (1440, 862), "#101923")
    draw = ImageDraw.Draw(canvas)
    title = ImageFont.load_default(size=32)
    font = ImageFont.load_default(size=22)
    small = ImageFont.load_default(size=18)
    foreground, grid = "#EDF4FB", "#304152"
    palette = ("#FFAA63", "#64DDE2", "#BDB1FF", "#80D093", "#7BAEFF", "#FFFFFF")
    draw.text((88, 21), "U3 grasp  |  contact normals and block rise", font=title, fill=foreground)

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
                draw.text((x(t) + 8, top + 8), label, font=small, fill=foreground)
        if height_floor is not None:
            for x0 in range(left, right, 15):
                draw.line((x0, y(height_floor), min(x0 + 8, right), y(height_floor)), fill="#CDD9E4", width=2)
        for i, color in enumerate(colors):
            draw.line(list(zip(x(times), y(values[:, i]))), fill=color, width=3)
        for i, (label, color) in enumerate(zip(names, colors, strict=True)):
            x0 = right - len(names) * 115 + i * 115
            draw.line((x0, top - 24, x0 + 28, top - 24), fill=color, width=4)
            draw.text((x0 + 32, top - 33), label, font=small, fill=foreground)

    upper = max(1.0, math.ceil(forces.max()))
    panel(106, 410, forces, (0, upper), ("Thumb", "Index", "Middle", "Ring", "Little", "Sum"), palette,
          np.linspace(0, upper, 5), "Normal force (N)")
    panel(505, 797, heights, (min(-5, math.floor(heights.min())), 130), ("ABS", "Steel"), ("#FFAA63", "#64DDE2"),
          (0, 30, 60, 90, 120), "Rise from rest (mm)", height_floor=120)
    draw.text((745, 830), "MuJoCo time (s)", font=font, fill=foreground, anchor="ma")
    canvas.save(path, optimize=True)


def main():
    static = json.loads((OUTPUT / "gate1_static.json").read_text(encoding="utf-8"))
    native = json.loads((OUTPUT / "unity_report.json").read_text(encoding="utf-8-sig"))
    if static["status"] != "pass" or native["status"] != "physical_gates_passed" or any(
            native[name]["status"] != "pass" for name in ("gate2_contact", "gate3_abs", "gate4_steel")):
        raise RuntimeError("Complete gates 1–4 before generating U3 media")
    with (OUTPUT / "trace.jsonl").open(encoding="utf-8-sig") as stream:
        data = [json.loads(line) for line in stream if line.strip()]
    times = np.array([row["time_s"] for row in data])
    if times[-1] < DURATION - 1e-8 or times[0] != 0 or not np.all(np.diff(times) > 0) or np.diff(times).max() > 0.25:
        raise ValueError("The 60 s U3 trace is incomplete or out of order")
    temporary = OUTPUT / "u3_trial.avi.partial"
    final = OUTPUT / "u3_trial.avi"
    timeline = OUTPUT / "u3_timeline.png"
    write_avi(temporary, video_frames(data))
    plot(timeline, data)
    with Image.open(timeline) as image:
        image.verify()
    temporary.replace(final)
    native["gate5_media"] = {"status": "pass", "video": final.name, "timeline": timeline.name,
                             "duration_s": DURATION, "fps": FPS, "frames": DURATION * FPS,
                             "video_bytes": final.stat().st_size, "timeline_bytes": timeline.stat().st_size,
                             "max_trace_gap_s": float(np.diff(times).max())}
    report = {"status": "pass", "scope": "MuJoCo free-body physics in air, HandDriver software replay",
              "gate1_static": static, **{k: v for k, v in native.items() if k != "status"}}
    (OUTPUT / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(native["gate5_media"]))


if __name__ == "__main__":
    main()
