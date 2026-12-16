"""Standalone WA100 tabletop experiments. Build from the tracked CAD, in SI units."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import math
import os
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np


HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "Logs" / "MuJoCo" / "DexterityLab"
TIPS = ("Thumb_L3_mesh", "Index_Finger_L2_mesh")
PITCH = .003 / (2 * math.pi)  # metres per radian, illustrative thread


@dataclass(frozen=True)
class Fixture:
    task: str
    radius_mm: float = 0
    friction: float = 1
    drag_nm: float = 0
    x_mm: float = 0
    y_mm: float = 0


def vec(values):
    return " ".join(f"{v:.10g}" for v in values)


def solid(body, name, size, pos, rgba, shape="cylinder", visual=False, **extra):
    """Collision group 2 interacts with CAD group 1. Indicator marks carry no mass."""
    mask = ("0", "0") if visual else ("2", "1")
    return ET.SubElement(body, "geom", name=name, type=shape, size=vec(size), pos=vec(pos),
                         rgba=rgba, contype=mask[0], conaffinity=mask[1], **extra)


def scene(cfg):
    tree = ET.parse(HERE / "wa100.xml").getroot()
    tree.set("model", "WA100 | " + cfg.task)
    tree.remove(tree.find("keyframe"))  # original qpos layout excludes the stage and fixtures
    tree.find("compiler").attrib.pop("meshdir")
    tree.find("option").attrib.update(cone="elliptic", impratio="10")
    tree.find("visual/global").attrib.update(offwidth="1000", offheight="760", fovy="34")
    tree.find("visual/headlight").attrib.update(ambient=".45 .45 .5", diffuse=".61 .61 .62")
    tree.find("asset/material[@name='thumb']").set("rgba", ".98 .58 .19 1")
    world = tree.find("worldbody")
    ET.SubElement(world, "light", pos="-.22 -.25 .66", dir=".26 .38 -1", diffuse=".47 .47 .47")
    hand = world.find("body[@name='base_link']")
    world.remove(hand)
    # Palm facing down. The rotary fixture is external to the six actuators.
    mount = ET.SubElement(world, "body", name="mount", pos="-.037 .114 .22", quat="1 1 0 0")
    stage = ET.SubElement(mount, "body", name="stage")
    ET.SubElement(stage, "joint", name="wrist", type="hinge", axis="0 1 0", pos=".037 -.075 .114",
                  range="-2 2", armature=".005", damping=".04")
    ET.SubElement(stage, "inertial", mass=".05", pos="0 0 0", diaginertia=".0002 .0002 .0002")
    stage.append(hand)
    ET.SubElement(tree.find("actuator"), "position", name="drive_wrist", joint="wrist", kp="20", kv="1",
                  ctrlrange="-2 2", forcerange="-3 3")
    # Keep the existing CAD collision masks, but prevent the opposed tips passing through each other.
    ET.SubElement(ET.SubElement(tree, "contact"), "pair", geom1=TIPS[0], geom2=TIPS[1],
                  margin=".0003", condim="1", solref=".0025 1", solimp=".99 .999 .0005")
    solid(world, "bench", (.45, .45, .01), (0, 0, -.012), ".10 .15 .21 1", "box")
    solid(world, "plinth", (.078, .003), (0, 0, .001), ".22 .31 .39 1")
    for n in range(36):
        phi = n * math.pi / 18
        solid(world, f"tick{n}", (.005 if n % 3 == 0 else .0026, .00055, .0002),
              (.069 * math.cos(phi), .069 * math.sin(phi), .0041), ".59 .76 .80 1", "box",
              visual=True, euler=f"0 0 {phi}")
    if cfg.task in ("gap", "axes"):
        return tree
    if cfg.task not in ("cap", "pen"):
        raise ValueError(cfg.task)
    cap = cfg.task == "cap"
    r = cfg.radius_mm * .001
    x, y = cfg.x_mm * .001, cfg.y_mm * .001
    z, half = (.145, .0075) if cap else (.105, .052)
    if cap:
        solid(world, "glass", (.027, .050), (x, y, .054), ".10 .41 .52 1")
        solid(world, "neck", (r - .003, .015), (x, y, .119), ".13 .54 .61 1")
        for at in (.023, .085):
            solid(world, f"band{at}", (.0272, .0015), (x, y, at), ".42 .86 .83 1", visual=True)
        solid(world, "fixed_index", (.0007, .001, .021), (x, y - .027, .069),
              ".94 .97 .94 1", "box", visual=True)
    else:
        solid(world, "stand", (.010, .023), (x, y, .027), ".17 .41 .48 1")
        solid(world, "bearing", (.003, .002), (x, y, .051), ".58 .68 .74 1")
    obj = ET.SubElement(world, "body", name="part", pos=vec((x, y, z)))
    # There is no actuator or wrist/part equality on this passive object.
    ET.SubElement(obj, "joint", name="twist", type="hinge", axis="0 0 1", limited="false",
                  frictionloss=str(cfg.drag_nm), damping=".0005" if cap else ".00005",
                  solreffriction=".003 1", solimpfriction=".9999 .9999 .0001")
    if cap:
        ET.SubElement(obj, "joint", name="rise", type="slide", axis="0 0 1", limited="false")
        ET.SubElement(tree.find("equality"), "joint", joint1="rise", joint2="twist",
                      polycoef=vec([0, PITCH, 0, 0, 0]), solref=".002 1", solimp=".9999 .9999 .0001")
    mass = .012
    lateral = mass * (3 * r*r + 4 * half*half) / 12
    ET.SubElement(obj, "inertial", mass=str(mass), pos="0 0 0",
                  diaginertia=vec([lateral, lateral, .5 * mass * r*r]))
    solid(obj, "workpiece", (r, half), (0, 0, 0), ".10 .77 .69 1" if cap else ".20 .58 .93 1",
          condim="4", friction=vec([cfg.friction, .0005, .00001]), priority="1", solref=".004 1")
    for j in range(20 if cap else 4):
        phi = j * math.pi * 2 / (20 if cap else 4)
        solid(obj, f"stripe{j}", (.0007, .0002, half), (r * math.sin(phi), -r * math.cos(phi), 0),
              ".98 .35 .12 1" if j == 0 else ".66 .95 .91 1", "box", visual=True, euler=f"0 0 {phi}")
    solid(obj, "pointer", (.0008, r*.44, .00025), (0, -r*.44, half), ".98 .35 .12 1", "box", visual=True)
    return tree


@lru_cache(maxsize=1)
def assets():
    folder = HERE.parents[1] / "Assets" / "meshes"
    return {a.get("file"): (folder / a.get("file")).read_bytes()
            for a in ET.parse(HERE / "wa100.xml").findall("./asset/mesh")}


def compile_scene(cfg):
    model = mj.MjModel.from_xml_string(ET.tostring(scene(cfg), encoding="unicode"), assets())
    if model.nu != 7 or not np.isclose(model.opt.timestep, .001):
        raise RuntimeError("Expected six hand drives, a wrist stage and a 1 ms step")
    return model


def save_scene(cfg, data, path):
    """Export portable MJCF with a keyframe, sharing the project's single mesh directory."""
    tree = scene(cfg)
    meshdir = os.path.relpath(HERE.parents[1] / "Assets" / "meshes", path.parent)
    tree.find("compiler").set("meshdir", Path(meshdir).as_posix())
    ET.SubElement(ET.SubElement(tree, "keyframe"), "key", name="demo_pose",
                  qpos=vec(data.qpos), ctrl=vec(data.ctrl))
    ET.indent(tree)
    ET.ElementTree(tree).write(path, encoding="utf-8", xml_declaration=True)


def camera(cam, task, close=False):
    cam.lookat[:] = (0, 0, .161) if close else (0, .035, .138)
    if task == "axes":
        cam.lookat[:] = (0, .035, .2)
    cam.azimuth = {"cap": 217, "pen": 152, "gap": 154, "axes": 133}[task]
    cam.elevation = -11 if close else -21
    cam.distance = .323 if close else .581
