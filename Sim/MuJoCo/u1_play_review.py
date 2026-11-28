"""Prepare WA100 keyframe inputs and arrange native Unity Play captures next to A1b images."""

import argparse
import json
from pathlib import Path
import time

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from u1_stream import LOGS, frame, load_hand
from verify_wa100 import PALM_FRAME


PLAY = LOGS / "Play"
REFERENCE = Path(__file__).resolve().parent / "poses"
POSES = ("open", "half", "full", "grasp")
AREAS = ("pool", "seabed")


def xyz(vector):
    return dict(zip("xyz", map(float, vector), strict=True))


def unity_quat(rotation):
    rotation = PALM_FRAME @ rotation.reshape(3, 3) @ PALM_FRAME.T
    q = np.empty(4)
    mj.mju_mat2Quat(q, rotation.reshape(-1))
    return dict(zip("xyzw", map(float, q[[1, 2, 3, 0]]), strict=True))


def prepare():
    PLAY.mkdir(parents=True, exist_ok=True)
    mapping, model, addresses = load_hand()
    data = mj.MjData(model)
    run = time.time_ns()
    frames = []
    for pose in POSES:
        mj.mj_resetDataKeyframe(model, data, model.key(pose).id)
        mj.mj_forward(model, data)
        (PLAY / f"{pose}_frame.json").write_text(
            json.dumps(frame(mapping, data, addresses, run, 0, pose)) + "\n", encoding="utf-8")
        frames.append({"pose": pose, "thumb": [unity_quat(data.body(f"Thumb_L{i}").xmat) for i in (1, 2, 3)]})

    cameras = []
    for name in ("oblique", "thumb_axis"):
        camera_id = model.camera(name).id
        rotation = data.cam_xmat[camera_id].reshape(3, 3)
        cameras.append({"position": xyz(PALM_FRAME @ data.cam_xpos[camera_id]),
                        "forward": xyz(PALM_FRAME @ -rotation[:, 2]),
                        "up": xyz(PALM_FRAME @ rotation[:, 1]), "fovy": float(model.cam_fovy[camera_id])})
    condition = {"poses": frames, "cameras": cameras,
                 "middle_origin": xyz(PALM_FRAME @ data.body("Middle_Finger_L1").xpos)}
    (PLAY / "reference.json").write_text(json.dumps(condition, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared four authoritative MuJoCo frames in {PLAY}")


def assemble():
    report = json.loads((PLAY / "report.json").read_text(encoding="utf-8-sig"))
    if not report["unity_play"] or len(report["hands"]) != 2:
        raise ValueError("Native Unity Play report for both hands is required")
    title = ImageFont.load_default(size=32)
    font = ImageFont.load_default(size=22)
    ink, quiet, background = "#eff5fa", "#b6c1cc", "#111922"

    for pose in POSES:
        with Image.open(REFERENCE / f"{pose}.png") as reference:
            reference = reference.convert("RGB")
        panels = [reference]
        for area in AREAS:
            panel = Image.new("RGB", reference.size, background)
            draw = ImageDraw.Draw(panel)
            draw.text((22, 18), f"UNITY PLAY  /  {area.upper()}  /  {pose.upper()}", font=title, fill=ink)
            draw.text((23, 64), "Palm and fingers", font=font, fill=ink)
            draw.text((638, 64), "Thumb opposition axis", font=font, fill=ink)
            for view, offset in (("oblique", 16), ("thumb", 632)):
                with Image.open(PLAY / f"{area}_{pose}_{view}.png") as capture:
                    panel.paste(capture.convert("RGB"), (offset, 102))
            hand = next(hand for hand in report["hands"] if hand["area"] == area)
            result = next(row for row in hand["poses"] if row["pose"] == pose)
            draw.text((23, 686), f"Unity thumb yaw {result['angles']['joints'][0]['unity_deg']:+.2f} deg"
                      f"   |   Pitch {result['angles']['pitch_deg']:.2f} deg", font=font, fill=quiet)
            panel.save(PLAY / f"{area}_{pose}.png", optimize=True)
            panels.append(panel)
        comparison = Image.new("RGB", (sum(panel.width for panel in panels) + 24, reference.height), background)
        for i, panel in enumerate(panels):
            comparison.paste(panel, (i * (reference.width + 12), 0))
        comparison.save(PLAY / f"compare_{pose}.png", optimize=True)

    pitch_grid = Image.new("RGB", (1236, 1244), background)
    draw = ImageDraw.Draw(pitch_grid)
    draw.text((12, 10), "UNITY PLAY  /  THUMB PITCH = 0 deg", font=title, fill=ink)
    for row, area in enumerate(AREAS):
        for column, pose in enumerate(("open", "full")):
            x, y = 12 + column * 612, 54 + row * 594
            draw.text((x, y), f"{area.upper()}  /  {pose.upper()}", font=font, fill=ink)
            with Image.open(PLAY / f"{area}_{pose}_pitch_zero.png") as capture:
                pitch_grid.paste(capture.convert("RGB"), (x, y + 30))
    pitch_grid.save(PLAY / "pitch_zero_comparison.png", optimize=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "assemble"))
    {"prepare": prepare, "assemble": assemble}[parser.parse_args().action]()
