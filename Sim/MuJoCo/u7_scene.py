"""Build the U7 aluminum block and the optional compliant ABS pad layer."""

from functools import cache
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

import u4_trials as u4
from u3_scene import GRIPS, U3World
from u5_levels import LEVELS
from u6_envelope import FINGERS, PLAN as U6_PLAN, envelope_model
from underwater import ABS_CUBE, PADS, Cube, vec
from verify_wa100 import MODEL, read_mesh_assets


ALUMINUM = Cube("aluminum_cube", 0.035, 2700.0)
STEEL = u4.BLOCKS[1]
RIGID = (("A", STEEL.name), ("B", STEEL.name), ("A", ALUMINUM.name), ("B", ALUMINUM.name))
SOFT_PLAN = Path(__file__).with_name("u7_soft_layer.json")
LAYER_THICKNESS_M = 0.002
CELL_RADIUS_M = LAYER_THICKNESS_M / 2
SUPPORT_RADIUS_M = 0.008
FINGER_LOAD_N = 0.10
POINT_LOAD_N = 0.0001


def digest(xml):
    return hashlib.sha256(xml.encode("utf-8")).hexdigest()


@cache
def mesh_assets():
    return read_mesh_assets(ET.fromstring(MODEL.read_text(encoding="utf-8")))[1]


def compile_variant(root, template, *, blocks=None, pad_groups=None):
    ET.indent(root)
    xml = ET.tostring(root, encoding="unicode")
    model = mj.MjModel.from_xml_string(xml, mesh_assets())
    return U3World(template.mapping, xml, model, template.pick_wrist,
                   blocks=template.blocks if blocks is None else blocks,
                   pad_groups=template.pad_groups if pad_groups is None else pad_groups)


def with_aluminum(bundle):
    template, hand, cubes = bundle
    root = ET.fromstring(template.xml)
    root.set("model", root.get("model") + "_Al35")
    body = root.find(f"worldbody/body[@name='{ABS_CUBE.name}']")
    body.set("name", ALUMINUM.name)
    body.find("freejoint").set("name", ALUMINUM.name + "_free")
    body.find("geom").attrib.update(name=ALUMINUM.name, rgba="0.71 0.75 0.79 1")
    inertia = ALUMINUM.mass_kg * ALUMINUM.side_m ** 2 / 6
    body.find("inertial").attrib.update(mass=str(ALUMINUM.mass_kg), diaginertia=vec((inertia,) * 3))
    world = compile_variant(root, template, blocks=(ALUMINUM, STEEL))
    return world, hand, (ALUMINUM.displacement, cubes[1])


@cache
def rigid_bundle(grasp, block):
    geometry = ABS_CUBE.name if block == ALUMINUM.name else block
    bundle = u4.experiment_model() if grasp == "A" else envelope_model(geometry)
    return with_aluminum(bundle) if block == ALUMINUM.name else bundle


@cache
def commands_for(grasp, block):
    geometry = ABS_CUBE.name if block == ALUMINUM.name else block
    if grasp == "A":
        plan = json.loads(LEVELS.read_text(encoding="utf-8"))
        return GRIPS[int(geometry == STEEL.name)][0], plan["levels"][geometry]
    path = SOFT_PLAN if grasp == "soft" else U6_PLAN
    doc = json.loads(path.read_text(encoding="utf-8"))
    plan = doc if grasp == "soft" else doc["blocks"][geometry]
    return plan["preshape_deg"], plan["levels"]


def cell_offsets(ring_m, phase_deg):
    angle = np.deg2rad(phase_deg + np.arange(0, 360, 60))
    return np.vstack((np.zeros((1, 3)), ring_m * np.column_stack((np.cos(angle), np.sin(angle), np.zeros(6)))))


def layer_cells(parent, finger, positions, settings):
    material = dict(type="sphere", size=str(CELL_RADIUS_M), contype="1", conaffinity="2", condim="3",
                    friction="0.6 0 0", priority="1", solimp=settings.get("solimp", "0.85 0.85 0.001 0.5 2"),
                    solref=f"{settings['timeconst_s']} 1", rgba="0.18 0.60 0.57 1")
    names = tuple(f"layer_{finger}_{i}" for i in range(len(positions)))
    for name, point in zip(names, positions, strict=True):
        ET.SubElement(parent, "geom", name=name, pos=vec(point), **material)
    return names


def build_soft_layer(settings, *, template_bundle=None, fingers=FINGERS):
    if not 2 * CELL_RADIUS_M <= settings["ring_m"] <= SUPPORT_RADIUS_M - CELL_RADIUS_M:
        raise ValueError("Layer cells must be spatially separated and fit on the pad")
    template, hand, cubes = envelope_model(ABS_CUBE.name) if template_bundle is None else template_bundle
    root = ET.fromstring(template.xml)
    root.set("model", "WA100_U7_compliant_layer" if template_bundle is None else root.get("model") + "_compliant")
    palm = root.find("worldbody/body[@name='wrist_carriage']/body[@name='base_link']")
    groups = {}
    for finger in FINGERS:
        parent = palm.find(f".//body[@name='{PADS[finger][0]}']")
        pad = parent.find(f"geom[@name='pad_{finger}']")
        mount = settings.get("mounts", {}).get(finger, {})
        pos = np.array(mount.get("pos_m", pad.get("pos").split()), dtype=float)
        quat = np.array(mount.get("quat_wxyz", pad.get("quat").split()), dtype=float)
        rotation = np.empty(9)
        mj.mju_quat2Mat(rotation, quat)
        rotation = rotation.reshape(3, 3)
        offsets = cell_offsets(settings["ring_m"], settings["phase_deg"])
        offsets[:, 2] += settings.get("front_delta_m", 0.0)
        positions = pos + offsets @ rotation.T
        groups[finger] = layer_cells(parent, finger, positions, settings) if finger in fingers else ()
        backing = pos + rotation @ np.array((0.0, 0.0, settings.get("front_delta_m", 0.0) - 0.002))
        pad.attrib.update(pos=vec(backing), quat=vec(quat), size=vec((SUPPORT_RADIUS_M, CELL_RADIUS_M)),
                          contype="0", conaffinity="0", rgba="0.13 0.23 0.25 1")
    return compile_variant(root, template, pad_groups=groups), hand, cubes


@cache
def soft_bundle():
    plan = json.loads(SOFT_PLAN.read_text(encoding="utf-8"))
    bundle = build_soft_layer(plan["settings"])
    if digest(bundle[0].xml) != plan["scene_sha256"]:
        raise ValueError("The compliant scene differs from the frozen model")
    return bundle


def indentation_bench(settings):
    """Load the whole numerical layer with a flat guided ABS-mass platen."""
    root = ET.fromstring("""<mujoco>
      <option timestep="0.001" gravity="0 0 0" cone="elliptic" impratio="15" integrator="implicitfast"/>
      <worldbody>
        <body name="coupon"/>
        <body name="platen" pos="0 0 0.001">
          <joint name="compression" type="slide" axis="0 0 1"/>
          <geom name="flat" type="box" pos="0 0 0.002" size="0.013 0.013 0.002" contype="2" conaffinity="1" />
        </body>
      </worldbody>
    </mujoco>""")
    root.find(".//geom[@name='flat']").set("mass", str(ABS_CUBE.mass_kg))
    layer_cells(root.find(".//body[@name='coupon']"), "coupon",
                cell_offsets(settings["ring_m"], settings["phase_deg"]), settings)
    model = mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
    data = mj.MjData(model)
    rows = []
    force = np.empty(6)
    for load in (0.25, 0.5, 1.0, 2.0, 4.0):
        mj.mj_resetData(model, data)
        data.qfrc_applied[0] = -load
        mj.mj_step(model, data, nstep=2500)
        normal = 0.0
        for i in range(data.ncon):
            mj.mj_contactForce(model, data, i, force)
            normal += force[0]
        displacement = -float(data.qpos[0])
        rows.append({"load_n": load, "normal_n": float(normal), "compression_mm": 1000 * displacement,
                     "stiffness_n_m": load / displacement, "contact_cells": data.ncon,
                     "pass": bool(abs(normal-load) < 0.01*load and 0 < displacement < LAYER_THICKNESS_M
                                  and not np.any(data.warning.number))})
    return rows


def layer_contact_frame(world, block_index=0):
    """Check active soft cells and maximum geometric indentation on the test block.

    The sphere–box collider contributes one contact per cell and face. The
    separate spatial point count still uses the standard distance filter.
    """
    cube = world.block_ids[block_index]
    cells = [set() for _ in FINGERS]
    compression = 0.0
    force = np.empty(6)
    for i, contact in enumerate(world.data.contact):
        if cube not in contact.geom:
            continue
        first, second = contact.geom
        pad = second if first == cube else first
        if pad not in world.pad_ids:
            continue
        mj.mj_contactForce(world.model, world.data, i, force)
        if force[0] > POINT_LOAD_N:
            cells[world.pad_ids[pad]].add(int(pad))
            compression = max(compression, -float(contact.dist))
    return tuple(map(len, cells)), compression
