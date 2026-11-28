"""Advance WA100 in MuJoCo and publish measured qpos to Unity over loopback UDP."""

import argparse
import json
import math
from pathlib import Path
import re
import socket
import time
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from poses import control_at_percent
from verify_wa100 import MAPPER_META, MODEL, REVERSED, SCENE, field, read_mesh_assets, sha


HERE = Path(__file__).resolve().parent
LOGS = HERE.parents[1] / "Logs" / "MuJoCo" / "U1"
TIMESTEP = 0.001
PUBLISH_EVERY = 20
DEFAULT_PORT = 15001


def load_hand():
    mapping = json.loads((HERE / "u1_joint_map.json").read_text(encoding="utf-8"))
    xml = MODEL.read_text(encoding="utf-8")
    _, assets = read_mesh_assets(ET.fromstring(xml))
    model = mj.MjModel.from_xml_string(xml, assets)
    if model.opt.timestep != TIMESTEP or mapping["timestep_s"] != TIMESTEP:
        raise ValueError("U1 requires a fixed MuJoCo timestep of 0.001 s")
    joints = [row for row in mapping["joints"] if row["status"] == "mapped"]
    ids = [model.joint(row["mjcf_joint"]).id for row in joints]
    if len(ids) != 11 or set(ids) != set(range(model.njnt)) or model.nq != 11:
        raise ValueError("U1 must map every WA100 hinge once")
    if any(model.jnt_type[joint] != mj.mjtJoint.mjJNT_HINGE for joint in ids):
        raise ValueError("U1 joint positions must be hinge angles in radians")
    return mapping, model, model.jnt_qposadr[ids]


def frame(mapping, data, addresses, run, step, pose):
    return {"protocol": mapping["protocol"], "run": run, "step": step,
            "sim_time_s": data.time, "pose": pose, "qpos_rad": data.qpos[addresses].tolist()}


def tick(model, data, step):
    # The pose cycle is a function of MuJoCo steps. Wall time only paces the display.
    phase = step * TIMESTEP % 4
    closing = min(1, phase / 1.25, max(0, (3.5 - phase) / 1.25))
    data.ctrl[:] = np.deg2rad(control_at_percent(100 * closing))
    mj.mj_step(model, data)


def unity_anchor_fixture(mapping):
    """Export authored anchors for the managed check when the Editor cannot run."""
    documents = re.split(r"^--- !u!(\d+) &(-?\d+)[^\n]*\n", SCENE.read_text(encoding="utf-8-sig"),
                         flags=re.MULTILINE)[1:]
    records = {file_id: (class_id, body) for class_id, file_id, body in
               zip(documents[::3], documents[1::3], documents[2::3], strict=True)}

    def file_id(value):
        return re.search(r"fileID: (-?\d+)", value)[1]

    def quaternion(record, key):
        values = [float(value) for value in re.findall(r"(?<=[xyzw]: )[^ ,}]+", field(record, key))]
        if len(values) != 4:
            raise ValueError(f"Invalid Unity quaternion: {key}")
        return values

    transforms = {file_id(field(body, "m_GameObject")): body for class_id, body in records.values() if class_id == "4"}
    guid = field(MAPPER_META.read_text(encoding="utf-8"), "guid", indent=0)
    hands = []
    for mapper_id, (class_id, mapper) in records.items():
        if class_id != "114" or guid not in mapper:
            continue
        joints = {}
        for row in re.split(r"^  - JointName: ", mapper, flags=re.MULTILINE)[1:]:
            name = row.splitlines()[0]
            body = records[file_id(field(row, "Joint", 4))][1]
            if field(row, "Axis", 4) != "0" or field(body, "m_ArticulationJointType") != "2":
                raise ValueError(f"Expected an X-axis revolute joint: {name}")
            transform = transforms[file_id(field(body, "m_GameObject"))]
            joints[name] = {"child_anchor_xyzw": quaternion(body, "m_AnchorRotation"),
                            "parent_anchor_xyzw": quaternion(body, "m_ParentAnchorRotation"),
                            "saved_rest_xyzw": quaternion(transform, "m_LocalRotation")}
        if set(joints) != {joint["unity_joint"] for joint in mapping["joints"]}:
            raise ValueError(f"U1 mapping names differ from scene mapper {mapper_id}")
        hands.append({"mapper_file_id": mapper_id, "joints": joints})
    if len(hands) != 2:
        raise ValueError("Expected both A1b WA100 scene hands")
    for row in mapping["joints"]:
        if row["status"] == "mapped":
            expected_name = "Thumb_J1_Yaw" if row["mjcf_joint"] == "Thumb_J1" else row["mjcf_joint"]
            expected_sign = -1 if row["mjcf_joint"] in REVERSED else 1
            if (row["unity_joint"], row["sign"]) != (expected_name, expected_sign):
                raise ValueError(f"U1 name or sign disagrees with A1b: {row}")
    return {"scene_absolute_path": str(SCENE), "scene_sha256": sha(SCENE), "hands": hands}


def verify(mapping, model, addresses):
    LOGS.mkdir(parents=True, exist_ok=True)
    data = mj.MjData(model)
    full_key = model.key("full").id
    mj.mj_resetDataKeyframe(model, data, full_key)
    mj.mj_forward(model, data)
    full = frame(mapping, data, addresses, time.time_ns(), 0, "full")
    (LOGS / "full_frame.json").write_text(json.dumps(full, indent=2) + "\n", encoding="utf-8")
    anchors = unity_anchor_fixture(mapping)
    (LOGS / "unity_scene_anchors.json").write_text(json.dumps(anchors, indent=2) + "\n", encoding="utf-8")
    for row, value in zip((j for j in mapping["joints"] if j["status"] == "mapped"),
                          full["qpos_rad"], strict=True):
        print(f"{row['mjcf_joint']:18}  {value: .9f} rad  {math.degrees(value): .6f} deg")

    steps = 5000
    max_error = 0.0
    mj.mj_resetData(model, data)
    for step in range(1, steps + 1):
        tick(model, data, step)
        if not np.isfinite(data.qpos).all() or not np.isfinite(data.qvel).all():
            raise RuntimeError(f"Invalid state at MuJoCo step {step}")
        max_error = max(max_error, abs(data.time - step * TIMESTEP))
    warnings = sum(entry.number for entry in data.warning)
    passed = bool(max_error < 1e-9 and warnings == 0)
    report = {"status": "pass" if passed else "fail", "mujoco_version": mj.__version__,
              "timestep_s": model.opt.timestep, "steps": steps, "final_sim_time_s": data.time,
              "max_clock_error_s": max_error, "warnings": warnings}
    (LOGS / "clock_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not passed:
        raise RuntimeError(f"U1 clock check failed: {report}")
    print(f"U1 clock PASS: {steps} steps, {data.time:.6f} s, {warnings} warnings")


def stream(mapping, model, addresses, port, steps):
    data = mj.MjData(model)
    run = time.time_ns()
    start = time.perf_counter()
    step = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        print(f"WA100 U1 UDP 127.0.0.1:{port}, MuJoCo 1 ms, publish every {PUBLISH_EVERY} steps", flush=True)
        while steps is None or step <= steps:
            if step % PUBLISH_EVERY == 0:
                packet = frame(mapping, data, addresses, run, step, "demo")
                sender.sendto(json.dumps(packet, allow_nan=False, separators=(",", ":")).encode("utf-8"),
                              ("127.0.0.1", port))
            if steps is not None and step >= steps:
                break
            step += 1
            delay = start + step * TIMESTEP - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            tick(model, data, step)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--steps", type=int, help="Stop the demo after this many MuJoCo steps")
    parser.add_argument("--verify", action="store_true", help="Write the full keyframe and run the 5000-step clock check")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.steps is not None and args.steps < 0:
        parser.error("port must be in 1–65535 and steps must be nonnegative")
    hand = load_hand()
    if args.verify:
        verify(*hand)
    else:
        try:
            stream(*hand, args.port, args.steps)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
