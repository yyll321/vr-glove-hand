"""Two free blocks and a three-finger grasp over one support plane."""

import json
import math
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from u1_stream import LOGS, TIMESTEP, load_hand
from u2_bridge import CLOSE_RAD_S, OPEN_RAD_S
from underwater import (
    ABS_CUBE, PADS, PINCH_DEG, SLIDING_FRICTION,
    contact_scene, pad_center, set_hand_pose, touch_normals, vec,
)
from verify_a3_extensions import STEEL, STEEL_PINCH_DEG
from verify_wa100 import MODEL, read_mesh_assets


OUTPUT = LOGS.parent / "U3b"
BLOCKS = (ABS_CUBE, STEEL)
GRIPS = (
    ((57, 54, 71, 59, 0, 0), (68, 46, 63, 68, 0, 0)),
    ((52, 54, 73, 56, 0, 0), (82, 48, 64, 77, 0, 0)),
)
PAD_RADIUS_M = 0.0045
PAD_HALF_THICKNESS_M = 0.001
PAD_CONTACT_AXES = {"thumb": (1, 0, 0), "index": (0, 1, 0), "middle": (-1, 0, 0)}
PAD_POSITION_POSE = (60, 54, 69, 61, 61, 61)
PAD_FACE_POSE = (62, 51, 66.5, 60.5, 61, 61)
PICK_HEIGHTS_M = (0.005, 0.0)
FRICTION_IMPEDANCE_RATIO = 15
CONTACT_POINT_SEPARATION_M = 0.00025
CONTACT_THRESHOLD_N = 0.01
TRAVEL_M = 0.18
PARK_Z_M = 0.10
STATIC_TOLERANCE_M = 0.0001
WRIST_SPEED_M_S = 0.045


def unit(vector):
    return vector / np.linalg.norm(vector)


def geometry():
    """Use the U3 wrist frame, then fit flat pads at the cube midplane."""
    mapping, hand, _ = load_hand()
    data = mj.MjData(hand)
    centers, lines = [], []
    for pinch in (PINCH_DEG, STEEL_PINCH_DEG):
        set_hand_pose(hand, data, pinch)
        thumb, middle = (pad_center(data, hand, finger) for finger in ("thumb", "middle"))
        centers.append((thumb + middle) / 2)
        lines.append(middle - thumb)
    x = unit(lines[0])
    # The 19-degree tilt keeps the palm and open fingers clear of the tabletop.
    horizontal = unit(np.cross(x, (0, 0, 1)))
    tilt = math.radians(19)
    up = horizontal * math.cos(tilt) + np.cross(x, horizontal) * math.sin(tilt)
    rotation = np.stack((x, np.cross(up, x), up))
    orientation = np.empty(4)
    mj.mju_mat2Quat(orientation, rotation.ravel())
    origin = np.array((0, 0, ABS_CUBE.side_m / 2)) - rotation @ centers[0]
    positions, wrists, headings = [], [], []
    for i, block in enumerate(BLOCKS):
        target = origin + rotation @ centers[i]
        wrist = (i * TRAVEL_M, PICK_HEIGHTS_M[i])
        positions.append((target[0] + wrist[0], target[1], block.side_m / 2 + 0.0002))
        wrists.append(wrist)
        direction = rotation @ lines[i]
        yaw = math.atan2(direction[1], direction[0])
        headings.append((math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)))
    return mapping, origin, orientation, positions, wrists, headings, pad_mounts(hand, data, rotation, origin)


def pad_mounts(hand, data, rotation, origin):
    """Place the three loaded faces at the same height, each facing a cube side."""
    cube_center = np.array((0, 0, ABS_CUBE.side_m / 2))
    set_hand_pose(hand, data, PAD_POSITION_POSE)
    mounts = {}
    for finger, (body, original) in PADS.items():
        center = origin + rotation @ pad_center(data, hand, finger)
        normal = np.array(PAD_CONTACT_AXES.get(finger, (-1, 0, 0)), dtype=float)
        local_from_world = (rotation @ data.body(body).xmat.reshape(3, 3)).T
        if finger in PAD_CONTACT_AXES:
            # Keep the original tangential position while placing the working face at the cube side.
            depth = normal @ (cube_center - center) - ABS_CUBE.side_m / 2 - PAD_HALF_THICKNESS_M
            shift = normal * depth + (0, 0, cube_center[2] - center[2])
        else:
            shift = normal * 0.004
        mounts[finger] = (original + local_from_world @ shift, normal)

    set_hand_pose(hand, data, PAD_FACE_POSE)
    for finger, (body, _) in PADS.items():
        offset, normal = mounts[finger]
        local_from_world = (rotation @ data.body(body).xmat.reshape(3, 3)).T
        quat = np.empty(4)
        mj.mju_quatZ2Vec(quat, local_from_world @ normal)
        mounts[finger] = offset, quat
    return mounts


def build_scene():
    mapping, origin, orientation, positions, wrists, headings, pads = geometry()
    base_xml = MODEL.read_text(encoding="utf-8")
    _, assets = read_mesh_assets(ET.fromstring(base_xml))
    root = ET.fromstring(contact_scene(base_xml, moving_wrist=True))
    root.set("model", "WA100_U3b")
    root.find("compiler").set("meshdir", "../../../Assets/meshes")
    option = root.find("option")
    option.attrib.update(cone="elliptic", impratio=str(FRICTION_IMPEDANCE_RATIO))
    ET.SubElement(option, "flag", multiccd="enable")
    world = root.find("worldbody")
    world.remove(world.find("geom[@name='support']"))
    floor = world.find("geom[@name='floor']")
    floor.attrib.update(name="support_plane", pos="0 0 0", size="0.30 0.24 0.02", conaffinity="11",
                        solref="0.012 1")
    carriage = world.find("body[@name='wrist_carriage']")
    carriage.set("pos", vec(origin))
    carriage.find("joint[@name='wrist_lift']").set("range", "-0.02 0.22")
    ET.SubElement(carriage, "joint", name="wrist_travel", type="slide", axis="1 0 0", range="-0.02 0.20")
    palm = carriage.find("body[@name='base_link']")
    palm.set("quat", vec(orientation))
    for finger, (offset, quat) in pads.items():
        palm.find(f".//geom[@name='pad_{finger}']").attrib.update(
            type="cylinder", pos=vec(offset), size=vec((PAD_RADIUS_M, PAD_HALF_THICKNESS_M)), quat=vec(quat))
        palm.find(f".//site[@name='tip_{finger}']").set("pos", vec(offset))
    # Fingertip pads grasp the blocks. The CAD hulls can still collide with the table.
    for geom in palm.iter("geom"):
        if "mesh" in geom.attrib:
            geom.attrib.update(contype="8", conaffinity="4")
    actuator = root.find("actuator")
    actuator.find("position[@name='fixture_lift']").set("ctrlrange", "-0.02 0.22")
    ET.SubElement(actuator, "position", name="fixture_travel", joint="wrist_travel", kp="5000", kv="100",
                  ctrlrange="-0.02 0.20", forcerange="-100 100")
    for i, block in enumerate(BLOCKS):
        if i == 0:
            body = world.find(f"body[@name='{block.name}']")
        else:
            steel = ET.fromstring(contact_scene(base_xml, block=block))
            body = steel.find(f"worldbody/body[@name='{block.name}']")
            world.append(body)
        body.attrib.update(pos=vec(positions[i]), quat=vec(headings[i]))
        body.find("freejoint").set("name", block.name + "_free")
        body.find("geom").attrib.update(conaffinity="3", rgba="1 0.58 0.17 1" if i == 0 else "0.58 0.70 0.78 1")
    ET.indent(root)
    xml = ET.tostring(root, encoding="unicode")
    model = mj.MjModel.from_xml_string(xml, assets)
    return U3World(mapping, xml, model, wrists)


class U3World:
    def __init__(self, mapping, xml, model, wrists, *, blocks=BLOCKS, pad_groups=None):
        self.mapping, self.xml, self.model, self.pick_wrist = mapping, xml, model, wrists
        self.blocks = blocks
        self.pad_groups = ({finger: (f"pad_{finger}",) for finger in PADS} if pad_groups is None else pad_groups)
        self.data = mj.MjData(model)
        feedback_names = [row["mjcf_joint"] for row in mapping["joints"] if row["status"] == "mapped"]
        self.addresses = np.array([model.joint(name).qposadr[0] for name in feedback_names])
        self.names = [model.joint(joint).name for joint in model.actuator_trnid[:6, 0]]
        self.active = model.jnt_qposadr[model.actuator_trnid[:6, 0]]
        self.wrist_act = np.array([model.actuator(name).id for name in ("fixture_travel", "fixture_lift")])
        wrist_joints = model.actuator_trnid[self.wrist_act, 0]
        self.wrist_qpos = model.jnt_qposadr[wrist_joints]
        self.wrist_bias = -model.opt.gravity[2] * model.body_subtreemass[model.body("wrist_carriage").id] / 5000
        self.wrist_target = np.array((0.0, PARK_Z_M))
        self.pad_ids = {model.geom(name).id: i for i, finger in enumerate(PADS) for name in self.pad_groups[finger]}
        self.block_ids = [model.geom(block.name).id for block in self.blocks]
        self.block_bodies = [model.geom_bodyid[geom] for geom in self.block_ids]
        self.floor_id = model.geom("support_plane").id
        self.steps = self.clamped_packets = 0
        self.reason = "awaiting_input"
        self.guard_pair = None
        self.data.qpos[self.wrist_qpos] = self.wrist_target
        self.set_wrist_control()
        mj.mj_forward(model, self.data)

    def set_wrist_control(self):
        self.data.ctrl[self.wrist_act] = self.wrist_target + (0, self.wrist_bias)

    def clip_command(self, command):
        limited = np.clip(command, [0] * 6 + [-0.02, -0.015], [1.57] * 6 + [0.20, 0.21])
        self.clamped_packets += int(not np.array_equal(command, limited))
        return limited

    def tick(self, target):
        if target is None:
            if self.reason == "tracking":
                # Stop the command ramps while both free blocks continue under gravity and contact.
                self.wrist_target[:] = self.data.qpos[self.wrist_qpos]
                self.set_wrist_control()
                self.data.ctrl[:6] = np.clip(self.data.qpos[self.active], 0, 1.57)
            self.reason = "input_timeout"
        else:
            self.reason = "tracking"
            self.data.ctrl[:6] += np.clip(target[:6] - self.data.ctrl[:6], -OPEN_RAD_S * TIMESTEP, CLOSE_RAD_S * TIMESTEP)
            travel = WRIST_SPEED_M_S * TIMESTEP
            self.wrist_target += np.clip(target[6:] - self.wrist_target, -travel, travel)
            self.set_wrist_control()
        mj.mj_step(self.model, self.data)
        self.steps += 1

    def block_position(self, block):
        return self.data.qpos[self.model.joint(block.name + "_free").qposadr[0]:][:3].copy()

    def block_bottom(self, block):
        center = self.data.xpos[self.model.body(block.name).id, 2]
        extent = np.abs(self.data.xmat[self.model.body(block.name).id].reshape(3, 3)[2]).sum() * block.side_m / 2
        return float(center - extent)

    def contacts(self):
        """Accumulate normal forces and the locations of load-bearing pad contacts."""
        values = np.zeros((len(self.blocks), len(PADS)))
        supports = np.zeros(len(self.blocks), dtype=bool)
        pad_points = [[] for _ in PADS]
        force = np.zeros(6)
        for i in range(self.data.ncon):
            contact = self.data.contact[i]
            first, second = contact.geom
            for block, geom in enumerate(self.block_ids):
                if geom == first or geom == second:
                    other = second if geom == first else first
                    mj.mj_contactForce(self.model, self.data, i, force)
                    if other == self.floor_id and force[0] > 1e-6:
                        supports[block] = True
                    if other in self.pad_ids and force[0] > 0:
                        finger = self.pad_ids[other]
                        values[block, finger] += force[0]
                        if force[0] > 1e-4:
                            center = self.data.xipos[self.block_bodies[block]]
                            pad_points[finger].append((contact.pos - center, float(force[0])))
        return values, supports, pad_points

    def state(self):
        readings, supports, points = self.contacts()
        native = np.array(list(touch_normals(self.data).values()))
        counts, heights, spans = [], [], []
        for loaded_points in points:
            unique = []
            for xyz, _ in loaded_points:
                if all(np.linalg.norm(xyz - point) >= CONTACT_POINT_SEPARATION_M for point in unique):
                    unique.append(xyz)
            counts.append(len(unique))
            span = max((np.linalg.norm(a - b) for i, a in enumerate(unique) for b in unique[:i]), default=0)
            weight = sum(force for _, force in loaded_points)
            center_height = sum(point[2] * force for point, force in loaded_points) / weight if weight else 0
            spans.append(round(1000 * float(span), 3))
            heights.append(round(1000 * float(center_height), 3))
        mj.mj_kinematics(self.model, self.data)
        readings = readings.sum(axis=0)

        def pose(name):
            body = self.data.body(name)
            return {"name": name, "pos_m": body.xpos.tolist(), "quat_wxyz": body.xquat.tolist()}

        return {"palm": pose("base_link"), "blocks": [pose(block.name) for block in self.blocks],
                "tip_n": readings.tolist(), "normal_sum_n": float(readings.sum()),
                "loaded_fingers": int(np.count_nonzero(readings >= CONTACT_THRESHOLD_N)),
                "on_plane": supports.tolist(), "pick_wrist_m": self.pick_wrist,
                "touch_n": native.tolist(), "wrist_m": self.data.qpos[self.wrist_qpos].tolist(),
                "point_count": counts, "point_z_mm": heights, "point_span_mm": spans}

    def evidence(self):
        return {"model": self.model.names.decode().split("\x00", 1)[0],
                "steps": self.steps, "sim_time_s": self.data.time, "step_s": TIMESTEP,
                "clamped_packets": self.clamped_packets, "warnings": int(self.data.warning.number.sum()),
                "sliding_friction_estimate": SLIDING_FRICTION,
                "pad_radius_m": PAD_RADIUS_M, "pad_thickness_m": 2 * PAD_HALF_THICKNESS_M,
                "friction_impedance_ratio": FRICTION_IMPEDANCE_RATIO}


def static_gate(world):
    model, data = world.model, world.data
    mj.mj_step(model, data, nstep=1000)
    mj.mj_forward(model, data)
    reference = np.array([world.block_position(block) for block in BLOCKS])
    min_bottom = np.array([world.block_bottom(block) for block in BLOCKS])
    xy_drift = np.zeros(2)
    sinking = np.zeros(2)
    contact = False
    supported_all = np.ones(2, dtype=bool)
    start = data.time
    for _ in range(3000):
        mj.mj_step(model, data, nstep=100)
        pos = np.array([world.block_position(block) for block in BLOCKS])
        xy_drift = np.maximum(xy_drift, np.linalg.norm(pos[:, :2] - reference[:, :2], axis=1))
        sinking = np.maximum(sinking, reference[:, 2] - pos[:, 2])
        min_bottom = np.minimum(min_bottom, [world.block_bottom(block) for block in BLOCKS])
        forces, supported, _ = world.contacts()
        contact |= bool(np.any(forces >= CONTACT_THRESHOLD_N))
        supported_all &= supported
    rows = [{"name": block.name, "side_m": block.side_m, "mass_kg": block.mass_kg,
             "max_xy_drift_m": float(xy_drift[i]), "max_sinking_m": float(sinking[i]),
             "maximum_plane_penetration_m": max(0.0, -float(min_bottom[i])),
             "supported_at_every_check": bool(supported_all[i])} for i, block in enumerate(BLOCKS)]
    warnings = int(data.warning.number.sum())
    passed = (not contact and warnings == 0 and np.isfinite(data.qpos).all() and supported_all.all() and
              max(xy_drift.max(), sinking.max(), -min_bottom.min()) < STATIC_TOLERANCE_M and
              abs(data.time - start - 300) < 1e-6)
    return {"status": "pass" if passed else "fail", "timestep_s": TIMESTEP, "steps": 300000,
            "elapsed_sim_s": data.time - start, "sample_every_steps": 100, "tolerance_m": STATIC_TOLERANCE_M,
            "any_fingertip_block_contact": contact, "warnings": warnings, "blocks": rows}


if __name__ == "__main__":
    OUTPUT.mkdir(parents=True, exist_ok=True)
    trial = build_scene()
    (OUTPUT / "wa100_u3b.xml").write_text(trial.xml, encoding="utf-8")
    (OUTPUT / "grip_inputs.json").write_text(json.dumps({"blocks": [{"pinch_deg": pinch, "grip_deg": grip}
        for pinch, grip in GRIPS]}, indent=2) + "\n", encoding="utf-8")
    result = static_gate(trial)
    (OUTPUT / "gate1_static.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
    raise SystemExit(0 if result["status"] == "pass" else 1)
