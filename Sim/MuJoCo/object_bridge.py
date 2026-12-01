"""Prescribe the Unity hand and return only free-body poses over loopback UDP."""

import argparse
from dataclasses import dataclass
import json
import socket
import time
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from u3_scene import build_scene
from underwater import PADS, SLIDING_FRICTION, vec
from verify_wa100 import MODEL, read_mesh_assets


PORT = 5560
PROTOCOL = "wa100-objects-v1"
STEP_S = 0.001
SEND_EVERY_STEPS = 20
MAX_PACKET_BYTES = 8192
ACTIVE = ("Thumb_J1", "Thumb_J2", "Index_Finger_J1", "Middle_Finger_J1",
          "Ring_Finger_J1", "Little_Finger_J1")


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


def decode(packet):
    if not 0 < len(packet) <= MAX_PACKET_BYTES:
        raise ValueError("Packet length")
    frame = json.loads(packet)
    if frame["protocol"] != PROTOCOL:
        raise ValueError("Protocol")
    session, seq = frame["session"], frame["sequence"]
    if not isinstance(session, str) or not 0 < len(session) <= 64 or type(seq) is not int or seq < 1:
        raise ValueError("Session or sequence")
    angles = np.asarray(frame["qpos"], dtype=float)
    if angles.shape != (len(ACTIVE),) or not np.isfinite(angles).all() or np.any(np.abs(angles) > np.pi):
        raise ValueError("Expected six finite hand angles in radians")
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
                      position_from_unity(thumb_mount) if thumb_mount is not None else None)


class ObjectWorld:
    def __init__(self, template, assets, sample):
        self.origin = sample.objects[0].pose.position.copy()
        self.origin[2] = sample.floor_height
        root = ET.fromstring(template)
        root.set("model", "WA100_tracked_objects")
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
        if sample.thumb_mount is not None:
            # Unity supplies this observed attachment in scene metres, including scale.
            palm.find("body[@name='Thumb_L1']").set("pos", vec(sample.thumb_mount))
        ET.SubElement(palm, "freejoint", name="tracked_palm")
        for tag in ("keyframe", "actuator"):
            element = root.find(tag)
            if element is not None:
                root.remove(element)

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

        # The CAD hand keeps its articulated kinematics and U3 pad locations.
        # Only the free objects are integrated across samples. Every 1 ms the
        # hand pose and velocity are prescribed from the Unity observations.
        self.model = mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"), assets)
        self.data = mj.MjData(self.model)
        self.active = np.array([self.model.joint(name).qposadr[0] for name in ACTIVE])
        self.couplings = self.model.jnt_qposadr[self.model.eq_obj1id], self.model.jnt_qposadr[self.model.eq_obj2id]
        self.hand_nq = self.model.joint(names[0]).qposadr[0]
        self.hand_nv = self.model.joint(names[0]).dofadr[0]
        self.object_qpos = [self.model.joint(name).qposadr[0] for name in names]
        self.object_geom = {self.model.geom(name).id: i for i, name in enumerate(names)}
        self.object_ids = [item.id for item in sample.objects]
        self.pad_geom = {self.model.geom("pad_" + finger).id: i for i, finger in enumerate(PADS)}
        # Numerical inertia of the prescribed hand, within the contact solve
        # only. Object masses are taken unchanged from the Unity registration.
        self.model.dof_armature[:self.hand_nv] = [5] * 3 + [0.25] * 3 + [0.04] * (self.hand_nv - 6)
        self.previous = self.model.qpos0.copy()
        self.reference = self.previous.copy()
        self.velocity = np.zeros(self.model.nv)
        self.goal = self.hand_reference(sample)
        self.previous[:self.hand_nq] = self.goal
        self.data.qpos[:] = self.previous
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
        self.data.qpos[:self.hand_nq] = hand
        self.data.qvel[:self.hand_nv] = self.velocity[:self.hand_nv]
        self.previous[:self.hand_nq] = hand
        mj.mj_step(self.model, self.data)
        self.steps += 1
        if np.any(self.data.warning.number) or not np.isfinite(self.data.qpos).all():
            raise RuntimeError("MuJoCo warning or non-finite object simulation")

    def object_states(self):
        forces = np.zeros((len(self.object_ids), len(self.pad_geom)))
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
        states = []
        for index, address in enumerate(self.object_qpos):
            position = self.data.qpos[address:address + 3] + self.origin
            quat = self.data.qpos[address + 3:address + 7]
            states.append({"id": self.object_ids[index], "pose": pose_to_unity(position, quat),
                           "contact_n": forces[index].tolist()})
        return states


def serve(duration=None):
    # Reuse the U3 geometry. This reads/builds the template without stepping it.
    template = build_scene().xml
    _, assets = read_mesh_assets(ET.parse(MODEL).getroot())
    world = peer = session = None
    last_sequence = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as relay:
        relay.bind(("127.0.0.1", PORT))
        relay.setblocking(False)
        print(f"WA100 object service listening on 127.0.0.1:{PORT}", flush=True)
        started = deadline = time.monotonic()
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
                    world = ObjectWorld(template, assets, sample)
                    peer, session = source, sample.session
                    last_sequence = 0
                    deadline = time.monotonic()
                    print(f"Registered {len(world.object_ids)} object(s) for {session}", flush=True)
                if sample.sequence > last_sequence:
                    last_sequence = sample.sequence
                    world.set_hand(sample)

            now = time.monotonic()
            if world is None:
                time.sleep(STEP_S)
                continue
            # Nip unbounded catch-up if the host was suspended.
            deadline = max(deadline, now - 0.020)
            while deadline <= now:
                world.step()
                deadline += STEP_S
                if world.steps % SEND_EVERY_STEPS == 0:
                    response = {"protocol": PROTOCOL, "session": session, "sim_time": world.data.time,
                                "objects": world.object_states(), "sent_utc_us": time.time_ns() // 1000}
                    try:
                        relay.sendto(json.dumps(response, allow_nan=False, separators=(",", ":")).encode(), peer)
                    except (BlockingIOError, ConnectionResetError):
                        pass
            time.sleep(max(0, min(STEP_S, deadline - time.monotonic())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, help="Exit after this many wall-clock seconds")
    args = parser.parse_args()
    if args.duration is not None and (not np.isfinite(args.duration) or args.duration <= 0):
        parser.error("--duration must be positive")
    try:
        serve(args.duration)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
