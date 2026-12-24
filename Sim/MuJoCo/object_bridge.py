"""Run the scene's WA100 and free objects over loopback UDP."""

import argparse
from contextlib import nullcontext
from dataclasses import dataclass
import json
from pathlib import Path
import socket
import time
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from continuous_retarget import ContinuousRetarget, RIGHT_CHANNELS, WearingGuide
from handdriver_mujoco import PROJECT, load_profile
from pinch_trial import PIECE_GEOMS, REFERENCE_SCALE, TRIAL_NAME, install_trial
from u3_scene import build_scene
from u2_bridge import CLOSE_RAD_S, OPEN_RAD_S, WATCHDOG_S
from underwater import PADS, SLIDING_FRICTION, vec
from verify_wa100 import MODEL, read_mesh_assets


PORT = 5560
PROTOCOL = "wa100-objects-v1"
STEP_S = 0.001
SEND_EVERY_STEPS = 20
MAX_PACKET_BYTES = 8192
ACTIVE = ("Thumb_J1", "Thumb_J2", "Index_Finger_J1", "Middle_Finger_J1",
          "Ring_Finger_J1", "Little_Finger_J1")
HINGES = (ACTIVE[0], ACTIVE[1], "Thumb_J3",
          *(f"{finger}_Finger_J{axis}" for finger in ("Index", "Middle", "Ring", "Little") for axis in (1, 2)))


@dataclass(frozen=True)
class Pose:
    position: np.ndarray
    quaternion: np.ndarray


@dataclass(frozen=True)
class ObjectRegistration:
    id: str
    pose: Pose
    size: np.ndarray
    center: np.ndarray
    mass: float


@dataclass(frozen=True)
class HandSample:
    session: str
    sequence: int
    angles: np.ndarray
    wrist: Pose
    palm: Pose
    floor_height: float
    objects: tuple
    hand_scale: float = 1.0
    flange_position: np.ndarray | None = None
    thumb_mount: np.ndarray | None = None
    targets: np.ndarray | None = None
    glove_rx_us: int = 0
    unity_tx_us: int = 0
    continuous_retarget: bool = False
    glove_role: str = ""
    glove_angles: np.ndarray | None = None
    pinch_signal: float | None = None
    thumb_signal: tuple | None = None
    free_thumb: bool = False
    wearing: bool = False


def components(value, keys):
    numbers = np.array([value[key] for key in keys], dtype=float)
    if not np.isfinite(numbers).all():
        raise ValueError("Non-finite frame")
    return numbers


def position_from_unity(value):
    x, y, z = components(value, "xyz")
    return np.array((z, -x, y))


def position_to_unity(value):
    x, y, z = value
    return dict(x=-y, y=z, z=x)


def pose_from_unity(value):
    x, y, z, w = components(value["quaternion"], "xyzw")
    quat = np.array((w, -z, x, -y))
    length = np.linalg.norm(quat)
    if not 0.99 <= length <= 1.01:
        raise ValueError("Non-unit pose quaternion")
    return Pose(position_from_unity(value["position"]), quat / length)


def pose_to_unity(position, quat):
    w, x, y, z = quat
    return {"position": position_to_unity(position), "quaternion": dict(x=y, y=-z, z=-x, w=w)}


def hand_angles(values):
    angles = np.asarray(values, dtype=float)
    if angles.shape != (len(ACTIVE),) or not np.isfinite(angles).all() or np.any(np.abs(angles) > np.pi):
        raise ValueError("Expected six finite hand angles in radians")
    return angles


def decode(packet):
    if not 0 < len(packet) <= MAX_PACKET_BYTES:
        raise ValueError("Packet length")
    frame = json.loads(packet)
    if frame["protocol"] != PROTOCOL:
        raise ValueError("Protocol")
    session, seq = frame["session"], frame["sequence"]
    if not isinstance(session, str) or not 0 < len(session) <= 64 or type(seq) is not int or seq < 1:
        raise ValueError("Session or sequence")
    angles = hand_angles(frame["qpos"])
    authority = frame.get("hand_control", "unity")
    if authority not in ("unity", "mujoco", "mujoco-retarget"):
        raise ValueError("Hand control mode")
    targets, glove_rx_us, unity_tx_us = None, 0, 0
    retarget = authority == "mujoco-retarget"
    glove_role, glove_angles = "", None
    pinch_signal = thumb_signal = None
    free_thumb = False
    wearing = False
    if authority != "unity":
        targets = np.zeros(len(ACTIVE)) if retarget else hand_angles(frame["target_rad"])
        glove_rx_us, unity_tx_us = (frame[key] for key in ("glove_rx_us", "unity_tx_us"))
        if any(type(stamp) is not int or not 0 <= stamp < 2**63 for stamp in (glove_rx_us, unity_tx_us)):
            raise ValueError("Timestamp")
        if retarget and glove_rx_us:
            glove_role = frame["glove_role"]
            glove_angles = np.asarray(frame["glove_angles_deg"], dtype=float)
            if (not isinstance(glove_role, str) or not 0 < len(glove_role) <= 128
                    or glove_angles.shape != (len(RIGHT_CHANNELS),)
                    or not np.isfinite(glove_angles).all() or np.any(np.abs(glove_angles) > 360)):
                raise ValueError("Continuous retargeting requires one complete right-glove frame")
            if frame.get("use_pinch_signal") is True:
                pinch_signal = frame["pinch_signal"]
                free_thumb = frame.get("free_thumb", False)
                wearing = frame.get("wearing_guide", False)
                if type(wearing) is not bool or (wearing and (free_thumb or pinch_signal != 0)):
                    raise ValueError("Wearing guide must be selected alone")
                if type(free_thumb) is not bool or (free_thumb and pinch_signal != 0):
                    raise ValueError("Free thumb mode requires zero pinch assistance")
                if type(pinch_signal) not in (float, int) or not 0 <= pinch_signal <= 1:
                    raise ValueError("Expected a pinch guide weight between zero and one")
                thumb_signal = tuple(frame.get(key, 0.) for key in
                                     ("thumb_opposition", "thumb_flexion", "thumb_confidence"))
                if any(type(v) not in (float, int) or not 0 <= v <= 1 for v in thumb_signal):
                    raise ValueError("Expected normalized personal thumb inputs")
    floor = float(frame["floor_y_m"])
    scale = float(frame.get("hand_scale", 1.0))
    if not np.isfinite(floor) or not 0.1 <= scale <= 5 or not 1 <= len(frame["objects"]) <= 8:
        raise ValueError("Object registration")
    flange_position = frame.get("palm_flange_position_m")
    thumb_mount = frame.get("thumb_mount_offset_m")
    if (flange_position is None) != (thumb_mount is None):
        raise ValueError("Incomplete hand mount registration")
    objects = []
    ids = set()
    for item in frame["objects"]:
        name = item["id"]
        mass = float(item["mass_kg"])
        size = np.abs(position_from_unity(item["size_m"]))
        if not isinstance(name, str) or not 0 < len(name) <= 128 or name in ids or not 0 < mass <= 100:
            raise ValueError("Object identity or mass")
        if np.any(size < 0.001) or np.any(size > 2):
            raise ValueError("Object dimensions")
        ids.add(name)
        objects.append(ObjectRegistration(name, pose_from_unity(item["pose"]), size,
                                          position_from_unity(item["center_m"]), mass))
    return HandSample(session, seq, angles, pose_from_unity(frame["wrist"]), pose_from_unity(frame["palm"]),
                      floor, tuple(objects), scale,
                      position_from_unity(flange_position) if flange_position is not None else None,
                      position_from_unity(thumb_mount) if thumb_mount is not None else None,
                      targets, glove_rx_us, unity_tx_us, retarget, glove_role, glove_angles, pinch_signal, thumb_signal,
                      free_thumb, wearing)


class ObjectWorld:
    def __init__(self, template, assets, sample, retarget_profile=None, pinch_trial=False):
        self.drives_hand = sample.targets is not None
        self.continuous_retarget = sample.continuous_retarget
        self.origin = sample.objects[0].pose.position.copy()
        self.origin[2] = sample.floor_height
        root = ET.fromstring(template)
        root.set("model", "WA100_scene_physics" if self.drives_hand else "WA100_tracked_objects")
        world = root.find("worldbody")
        carriage = world.find("body[@name='wrist_carriage']")
        palm = carriage.find("body[@name='base_link']")
        for body in world.findall("body"):
            world.remove(body)
        world.append(palm)
        palm.attrib.update(pos="0 0 0", quat="1 0 0 0")
        scale = sample.hand_scale
        for element in palm.iter():
            for key in ("pos", "size", "diaginertia", "fullinertia"):
                if key in element.attrib:
                    factor = scale ** 2 if key.endswith("inertia") else scale
                    element.set(key, vec(factor * np.fromstring(element.get(key), sep=" ")))
        for mesh in root.findall("asset/mesh"):
            mesh.set("scale", vec(scale * np.fromstring(mesh.get("scale", "1 1 1"), sep=" ")))
        if sample.thumb_mount is not None and not self.continuous_retarget:
            # Legacy mode follows the authored Unity thumb. Continuous mode
            # seats the thumb in the CAD palm using the scaled MJCF body origin.
            palm.find("body[@name='Thumb_L1']").set("pos", vec(sample.thumb_mount))
        ET.SubElement(palm, "freejoint", name="tracked_palm")
        keyframe = root.find("keyframe")
        if keyframe is not None:
            root.remove(keyframe)
        actuators = root.find("actuator")
        if self.drives_hand:
            for actuator in list(actuators):
                if actuator.get("joint") not in ACTIVE:
                    actuators.remove(actuator)
        else:
            root.remove(actuators)

        names = []
        for index, item in enumerate(sample.objects):
            name = f"target_{index}"
            names.append(name)
            body = ET.SubElement(world, "body", name=name, pos=vec(item.pose.position - self.origin),
                                 quat=vec(item.pose.quaternion))
            ET.SubElement(body, "freejoint", name=name)
            squared = item.size ** 2
            inertia = item.mass / 12 * (squared.sum() - squared)
            ET.SubElement(body, "inertial", pos=vec(item.center), mass=str(item.mass), diaginertia=vec(inertia))
            ET.SubElement(body, "geom", name=name, type="box", pos=vec(item.center),
                          size=vec(item.size / 2), contype="2", conaffinity="3", condim="4",
                          friction=f"{SLIDING_FRICTION} 0.001 0")

        fingertip = self.continuous_retarget and not pinch_trial and retarget_profile is not None
        if fingertip:
            # Constrain only the opposing distal CAD surfaces. The other mesh
            # masks and the pad/object contacts keep their original semantics.
            contact = root.find("contact")
            if contact is None:
                contact = ET.SubElement(root, "contact")
            ET.SubElement(contact, "pair", geom1="Thumb_L3_mesh", geom2="Index_Finger_L2_mesh",
                          condim="1", margin=str(.00031 * scale), solref="0.0025 1",
                          solimp="0.995 0.999 0.001")
        self.model = mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"), assets)
        self.trial = None
        if pinch_trial and self.continuous_retarget:
            root.set("model", "WA100_pinch_trial")
            palm_position = sample.palm.position if sample.flange_position is None else sample.flange_position
            self.trial = install_trial(world, self.model, palm_position - self.origin, sample.palm.quaternion, scale)
            # The registered scenery keeps its floor support. This trial gives
            # the two pads a single object without interference from the proxies.
            for name in names:
                world.find(f"body[@name='{name}']/geom").attrib.update(group="3", contype="32", conaffinity="4")
            self.model = mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"), assets)
        self.data = mj.MjData(self.model)
        self.active = np.array([self.model.joint(name).qposadr[0] for name in ACTIVE])
        self.hinges = np.array([self.model.joint(name).qposadr[0] for name in HINGES])
        self.couplings = self.model.jnt_qposadr[self.model.eq_obj1id], self.model.jnt_qposadr[self.model.eq_obj2id]
        self.hand_nq = self.model.joint(names[0]).qposadr[0]
        self.hand_nv = self.model.joint(names[0]).dofadr[0]
        self.object_qpos = [self.model.joint(name).qposadr[0] for name in names]
        self.object_geom = {self.model.geom(name).id: i for i, name in enumerate(names)}
        self.object_ids = [item.id for item in sample.objects]
        self.pad_geom = {self.model.geom("pad_" + finger).id: i for i, finger in enumerate(PADS)}
        if self.trial is not None:
            self.trial_qpos = self.model.joint(TRIAL_NAME).qposadr[0]
            self.object_geom.update({self.model.geom(name).id: len(names) for name in PIECE_GEOMS})
        # The wrist is prescribed in both modes. In the legacy mode all hand
        # joints were also prescribed and used numerical armature for contact.
        self.model.dof_armature[:6] = [5] * 3 + [0.25] * 3
        if not self.drives_hand:
            self.model.dof_armature[6:self.hand_nv] = 0.04
        self.previous = self.model.qpos0.copy()
        self.reference = self.previous.copy()
        self.velocity = np.zeros(self.model.nv)
        self.goal = self.hand_reference(sample)
        self.previous[:self.hand_nq] = self.goal
        self.data.qpos[:] = self.previous
        self.mount_offset = np.zeros(3)
        if sample.flange_position is not None:
            w, x, y, z = sample.palm.quaternion
            mj.mju_rotVecQuat(self.mount_offset, sample.palm.position - sample.flange_position,
                             np.array([w, -x, -y, -z]))
        self.tracking = False
        self.latest = sample
        self.retarget = None
        self.hand_target = None if self.continuous_retarget else sample.targets
        if self.drives_hand:
            if self.model.nu != len(ACTIVE) or self.model.neq != 5:
                raise ValueError("Expected six finger actuators and five couplings")
            self.actuators = np.array([self.model.actuator("drive_" + name).id for name in ACTIVE])
            self.limits = self.model.actuator_ctrlrange[self.actuators].T
            self.data.ctrl[self.actuators] = np.clip(self.data.qpos[self.active], *self.limits)
            if self.continuous_retarget and retarget_profile is not None:
                self.retarget = ContinuousRetarget(self.model, self.active, self.couplings, retarget_profile,
                                                   fingertip=fingertip)
        self.steps = 0
        self.progress = SEND_EVERY_STEPS
        self.start = self.goal
        mj.mj_forward(self.model, self.data)

    def hand_reference(self, sample):
        qpos = self.model.qpos0.copy()
        # Use the installation flange origin when the Unity frame provides it.
        palm_position = sample.palm.position if sample.flange_position is None else sample.flange_position
        qpos[:3] = palm_position - self.origin
        qpos[3:7] = sample.palm.quaternion
        qpos[self.active] = np.clip(sample.angles, 0, 1.57)
        follower, driver = self.couplings
        qpos[follower] = qpos[driver]
        return qpos[:self.hand_nq]

    def set_hand(self, sample):
        self.latest = sample
        if self.retarget is not None:
            age_us = time.time_ns() // 1000 - sample.glove_rx_us
            fresh = 0 <= age_us < WATCHDOG_S * 1_000_000
            self.hand_target = self.retarget.offer(sample.glove_role,
                                                   sample.glove_angles if fresh else None,
                                                   sample.glove_rx_us, self.data.ctrl[self.actuators],
                                                   self.data.qpos[self.active], sample.pinch_signal, sample.thumb_signal,
                                                   sample.free_thumb, sample.wearing)
        elif not self.continuous_retarget:
            self.hand_target = sample.targets
        self.start = self.previous[:self.hand_nq].copy()
        self.goal = self.hand_reference(sample)
        if np.dot(self.start[3:7], self.goal[3:7]) < 0:
            self.goal[3:7] *= -1
        self.progress = 0

    def step(self):
        self.progress = min(self.progress + 1, SEND_EVERY_STEPS)
        ratio = self.progress / SEND_EVERY_STEPS
        hand = self.reference[:self.hand_nq]
        hand[:] = self.start + ratio * (self.goal - self.start)
        hand[3:7] /= np.linalg.norm(hand[3:7])
        mj.mj_differentiatePos(self.model, self.velocity, STEP_S, self.previous, self.reference)
        # Preserve wrist velocity in contact. Only the legacy mode overwrites
        # finger positions. In shared physics mode the hinges react to forces.
        nq, nv = (7, 6) if self.drives_hand else (self.hand_nq, self.hand_nv)
        self.data.qpos[:nq] = hand[:nq]
        self.data.qvel[:nv] = self.velocity[:nv]
        self.previous[:self.hand_nq] = hand
        held = None
        if self.drives_hand:
            age_us = time.time_ns() // 1000 - self.latest.glove_rx_us
            self.tracking = self.hand_target is not None and 0 <= age_us < WATCHDOG_S * 1_000_000
            if self.tracking:
                target = np.clip(self.hand_target, *self.limits)
                current = self.data.ctrl[self.actuators]
                delta = np.clip(target - current, -OPEN_RAD_S * STEP_S, CLOSE_RAD_S * STEP_S)
                command = current + delta
                if self.retarget is not None and np.any(delta):
                    command = self.retarget.limit_step(command, current)
                self.data.ctrl[self.actuators] = command
            else:
                held = self.data.qpos[7:self.hand_nq].copy()
                self.data.qvel[6:self.hand_nv] = 0
                self.data.ctrl[self.actuators] = np.clip(self.data.qpos[self.active], *self.limits)
        mj.mj_step(self.model, self.data)
        if held is not None:
            self.data.qpos[7:self.hand_nq] = held
            self.data.qvel[6:self.hand_nv] = 0
        self.steps += 1
        if np.any(self.data.warning.number) or not np.isfinite(self.data.qpos).all():
            raise RuntimeError("MuJoCo warning or non-finite object simulation")

    def hand_state(self):
        quat = self.data.qpos[3:7]
        offset = np.empty(3)
        mj.mju_rotVecQuat(offset, self.mount_offset, quat)
        state = {"hand_qpos_rad": self.data.qpos[self.hinges].tolist(),
                 "palm": pose_to_unity(self.data.qpos[:3] + self.origin + offset, quat),
                 "sim_step": self.steps, "sequence": self.latest.sequence,
                 "glove_rx_us": self.latest.glove_rx_us, "unity_tx_us": self.latest.unity_tx_us,
                 "tracking": self.tracking}
        if self.continuous_retarget:
            state["has_thumb_root"] = True
            state["thumb_root_position_m"] = position_to_unity(self.data.body("Thumb_L1").xpos + self.origin)
            state["retarget_status"] = "profile_missing"
            if self.retarget is not None:
                pad_gap, hull_gap = self.retarget.gaps(self.data)
                state.update(retarget_status=self.retarget.status if self.tracking or self.hand_target is None else "stale_glove",
                             pinch_progress=self.retarget.progress if self.tracking else 0,
                             wearing_ready=self.retarget.wearing_guide is not None and self.retarget.fingertip,
                             wearing_weight=self.retarget.wearing_confidence if self.retarget.wearing else 0.,
                             tip_contact=self.retarget.tip_contact_distance(self.data) is not None,
                             pad_gap_m=pad_gap, distal_gap_m=hull_gap,
                             hand_target_rad=(self.hand_target if self.tracking else self.data.ctrl[self.actuators]).tolist())
        return state

    def pad_forces(self):
        forces = np.zeros((len(self.object_ids) + (self.trial is not None), len(self.pad_geom)))
        wrench = np.zeros(6)
        for i, contact in enumerate(self.data.contact):
            a, b = contact.geom
            if a in self.object_geom and b in self.pad_geom:
                obj, pad = self.object_geom[a], self.pad_geom[b]
            elif b in self.object_geom and a in self.pad_geom:
                obj, pad = self.object_geom[b], self.pad_geom[a]
            else:
                continue
            mj.mj_contactForce(self.model, self.data, i, wrench)
            forces[obj, pad] += max(0.0, wrench[0])
        return forces

    def object_states(self, forces=None):
        if forces is None:
            forces = self.pad_forces()
        states = []
        for index, address in enumerate(self.object_qpos):
            position = self.data.qpos[address:address + 3] + self.origin
            quat = self.data.qpos[address + 3:address + 7]
            states.append({"id": self.object_ids[index], "pose": pose_to_unity(position, quat),
                           "contact_n": forces[index].tolist()})
        return states

    def trial_state(self, forces):
        start = self.trial_qpos
        position = self.data.qpos[start:start + 3]
        quat = self.data.qpos[start + 3:start + 7]
        waist, rim = self.trial.waist_size, self.trial.rim_size
        return {"pose": pose_to_unity(position + self.origin, quat),
                "waist_size_m": dict(x=waist[1], y=waist[2], z=waist[0]),
                "rim_size_m": dict(x=rim[1], y=rim[2], z=rim[0]),
                "lift_m": float(position[2] - self.trial.center[2]),
                "thumb_n": float(forces[-1, 0]), "index_n": float(forces[-1, 1])}


def open_viewer(world, key_callback=None):
    from mujoco import viewer

    window = viewer.launch_passive(world.model, world.data, key_callback=key_callback)
    with window.lock():
        if world.trial is not None:
            window.opt.geomgroup[3] = 0
            window.cam.lookat[:] = .35 * world.data.qpos[:3] + .65 * world.trial.center
            window.cam.distance = .70 * world.latest.hand_scale / REFERENCE_SCALE
            window.cam.azimuth = 134
            window.cam.elevation = -23
        else:
            window.cam.lookat[:] = (world.data.qpos[:3] + world.data.qpos[world.object_qpos[0]:][:3]) * 0.5
            window.cam.distance = max(0.48, float(np.linalg.norm(world.data.qpos[:3])))
            window.cam.elevation = -25
    return window


def serve(duration=None, port=PORT, show_viewer=False, retarget_profile=None, pinch_trial=False):
    # Reuse the U3 geometry. This reads/builds the template without stepping it.
    template = build_scene().xml
    _, assets = read_mesh_assets(ET.parse(MODEL).getroot())
    world = peer = session = viewer = panel = None
    last_sequence = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as relay:
        relay.bind(("127.0.0.1", port))
        relay.setblocking(False)
        print(f"WA100 scene service listening on 127.0.0.1:{port}", flush=True)
        if retarget_profile is not None:
            print("Waiting for Unity Play > Tools > Underwater > WA100 > Glove Anchor Mapping", flush=True)
        started = deadline = time.monotonic()
        try:
            while duration is None or time.monotonic() - started < duration:
                for _ in range(32):
                    try:
                        packet, source = relay.recvfrom(MAX_PACKET_BYTES + 1)
                    except (BlockingIOError, ConnectionResetError):
                        break
                    try:
                        sample = decode(packet)
                    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
                        continue
                    if (source, sample.session) != (peer, session):
                        if viewer is not None:
                            panel.close()
                            viewer.close()
                            viewer = None
                        world = ObjectWorld(template, assets, sample, retarget_profile, pinch_trial)
                        if show_viewer:
                            from wa100_monitor import CurrentPanel
                            panel = CurrentPanel(world.model)
                            viewer = open_viewer(world, panel.key)
                        peer, session = source, sample.session
                        last_sequence = 0
                        deadline = time.monotonic()
                        mode = "MuJoCo hand" if world.drives_hand else "Unity hand"
                        print(f"Registered {len(world.object_ids)} object(s) with {mode} for {session}", flush=True)
                    if (sample.sequence > last_sequence and world.drives_hand == (sample.targets is not None)
                            and world.continuous_retarget == sample.continuous_retarget):
                        last_sequence = sample.sequence
                        world.set_hand(sample)

                now = time.monotonic()
                if world is None:
                    time.sleep(STEP_S)
                    continue
                redraw = False
                trial = None
                deadline = max(deadline, now - 0.020)
                visible = viewer is not None and viewer.is_running()
                with viewer.lock() if visible else nullcontext():
                    while deadline <= now:
                        world.step()
                        deadline += STEP_S
                        if world.steps % SEND_EVERY_STEPS != 0:
                            continue
                        if world.drives_hand:
                            # Calculate viewer transforms and contact forces at the returned qpos.
                            mj.mj_forward(world.model, world.data)
                        forces = world.pad_forces()
                        response = {"protocol": PROTOCOL, "session": session, "sim_time": world.data.time,
                                    "objects": world.object_states(forces), "sent_utc_us": time.time_ns() // 1000}
                        if world.drives_hand:
                            response.update(world.hand_state())
                        if world.trial is not None:
                            trial = response["pinch_trial"] = world.trial_state(forces)
                        try:
                            relay.sendto(json.dumps(response, allow_nan=False, separators=(",", ":")).encode(), peer)
                        except (BlockingIOError, ConnectionResetError):
                            pass
                        redraw = True
                if visible and redraw:
                    panel.update(viewer, world.data, status="联动仿真")
                    if trial is not None:
                        viewer.set_texts((None, mj.mjtGridPos.mjGRID_TOPLEFT, "Pinch trial\nThumb / Index\nLift",
                                          f"Free test piece\n{trial['thumb_n']:.2f} / {trial['index_n']:.2f} N\n"
                                          f"{1000 * trial['lift_m']:.0f} mm"))
                    viewer.sync()
                time.sleep(max(0, min(STEP_S, deadline - time.monotonic())))
        finally:
            if viewer is not None:
                panel.close()
                viewer.close()


def continuous_profile(path=None):
    """Prefer the latest valid right-hand travel calibration, then the base fit."""
    sessions = PROJECT / "Logs/MuJoCo/ObjectBridge/GloveAnchorsLive"
    if path is None:
        candidates = (p for name in ("profile-opposition-range.json", "profile.json")
                      for p in sorted(sessions.rglob(name), key=lambda p: p.stat().st_mtime, reverse=True))
    else:
        candidates = (path,)
    for candidate in candidates:
        try:
            profile = load_profile(candidate)
            if profile["side"] != "r" or not {"r0", "r1", "r5", "r6"} <= set(profile["channels"]):
                raise ValueError("Expected a right-hand profile with thumb and index channels")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            if path is not None:
                raise ValueError(f"Invalid profile {path}: {error}") from error
            continue
        print(f"WA100 right glove role {profile['role']} | {candidate.parent.name}/{candidate.name}", flush=True)
        guide = PROJECT / "Logs/MuJoCo/ObjectBridge/GlovePrecision/working-guide.json"
        if guide.is_file():
            try:
                profile["wearingGuide"] = WearingGuide(json.loads(guide.read_text(encoding="utf-8")), profile["role"])
            except (ValueError, TypeError, KeyError, OSError) as exc:
                print("Skipping optional wearing guide:", exc, flush=True)
        return profile
    raise ValueError(f"No valid right-hand calibration in {sessions}. Supply --retarget-profile PATH.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, help="Exit after this many wall-clock seconds")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--viewer", action=argparse.BooleanOptionalAction, default=False,
                        help="Display the same physics state sent to Unity")
    parser.add_argument("--continuous-retarget", action="store_true", help="Use the latest right-hand calibration")
    parser.add_argument("--retarget-profile", type=Path, help="Use existing right-hand calibration for the continuous scene mode")
    parser.add_argument("--pinch-trial", action="store_true", help="Add a fitted free pinch piece to the continuous scene mode")
    args = parser.parse_args()
    if args.duration is not None and (not np.isfinite(args.duration) or args.duration <= 0):
        parser.error("--duration must be positive")
    profile = None
    if args.continuous_retarget or args.retarget_profile is not None:
        try:
            profile = continuous_profile(args.retarget_profile)
        except ValueError as error:
            parser.error(str(error))
    if args.pinch_trial and profile is None:
        parser.error("--pinch-trial needs --continuous-retarget or --retarget-profile")
    try:
        serve(args.duration, args.port, args.viewer, profile, args.pinch_trial)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
