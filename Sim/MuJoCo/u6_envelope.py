"""Build the frozen five-finger envelope with the existing WA100 links and pads."""

import hashlib
import json
from functools import cache
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from u3_scene import BLOCKS, U3World, TRAVEL_M
from u4_trials import experiment_model
from underwater import PADS, set_hand_pose, vec
from verify_wa100 import MODEL, read_mesh_assets


PLAN = Path(__file__).with_name("u6_envelope.json")
FINGERS = tuple(PADS)


def build_envelope(plan):
    baseline, hand, cubes = experiment_model()
    root = ET.fromstring(baseline.xml)
    root.set("model", "WA100_U6_envelope")
    world = root.find("worldbody")
    carriage = world.find("body[@name='wrist_carriage']")
    carriage.set("pos", vec(plan["origin_m"]))
    palm = carriage.find("body[@name='base_link']")
    palm.set("quat", vec(plan["palm_quat_wxyz"]))
    for finger in FINGERS:
        mount = plan["mounts"][finger]
        geom = palm.find(f".//geom[@name='pad_{finger}']")
        geom.attrib.update(pos=vec(mount["pos_m"]), quat=vec(mount["quat_wxyz"]))
        palm.find(f".//site[@name='tip_{finger}']").set("pos", vec(mount["pos_m"]))
    picks = []
    for index, block in enumerate(BLOCKS):
        x = index * TRAVEL_M
        adjustment = (block.side_m - BLOCKS[0].side_m) / 2
        picks.append((x, adjustment))
        body = world.find(f"body[@name='{block.name}']")
        body.attrib.update(pos=vec((x, 0, block.side_m / 2 + 0.0002)), quat="1 0 0 0")
    ET.indent(root)
    xml = ET.tostring(root, encoding="unicode")
    _, meshes = read_mesh_assets(ET.fromstring(MODEL.read_text(encoding="utf-8")))
    return U3World(baseline.mapping, xml, mj.MjModel.from_xml_string(xml, meshes), picks), hand, cubes


@cache
def envelope_model(block):
    plan = json.loads(PLAN.read_text(encoding="utf-8"))["blocks"][block]
    model = build_envelope(plan)
    digest = hashlib.sha256(model[0].xml.encode("utf-8")).hexdigest()
    if digest != plan["scene_sha256"]:
        raise ValueError("Envelope scene differs from the frozen calibration")
    return model


def nominal_depths(world, index, degrees, data):
    data.qpos[world.wrist_qpos] = world.pick_wrist[index]
    body = BLOCKS[index]
    address = world.model.joint(body.name + "_free").qposadr[0]
    data.qpos[address + 2] = body.side_m / 2
    set_hand_pose(world.model, data, degrees)
    return np.array([-1000 * mj.mj_geomDistance(world.model, data, pad, world.block_ids[index], 0.30, None)
                     for pad in world.pad_ids])


def calibrate_levels(world, index, preshape, endpoint, *, first_level_mm=0.0):
    start = np.array(preshape, dtype=float)
    stroke = np.asarray(endpoint) - start
    data = mj.MjData(world.model)

    def depths(s):
        return nominal_depths(world, index, start + s * stroke, data)

    span = [depths(s)[0] for s in np.linspace(0, 1, 161)]
    if min(start.min(), np.min(endpoint)) < 0 or max(start.max(), np.max(endpoint)) > np.rad2deg(1.57):
        raise ValueError("Envelope commands exceed the joint limits")
    if span[0] >= 0 or span[-1] <= 0 or np.min(np.diff(span)) < -0.002:
        raise ValueError("Envelope thumb interference is not increasing across contact")
    if not span[0] <= first_level_mm <= 0:
        raise ValueError("The first interference level falls outside the approach to contact")
    rows = []
    for level, target in enumerate(np.linspace(first_level_mm, span[-1], 8), 1):
        low, high = 0.0, 1.0
        for _ in range(40):
            midpoint = (low + high) / 2
            if depths(midpoint)[0] < target:
                low = midpoint
            else:
                high = midpoint
        fraction = 1.0 if level == 8 else (low + high) / 2
        rows.append({"level": level, "interference_mm": float(target),
                     "command_deg": (start + fraction * stroke).tolist(), "virtual_pad_overlap_mm": depths(fraction).tolist()})
    return rows
