"""MuJoCo plant for the four-axis arm5 URDF and its fifth eRob channel."""

from pathlib import Path
import struct
import xml.etree.ElementTree as ET

import mujoco
import numpy as np


JOINT_NAMES = tuple(f"Joint{i}" for i in range(1, 6))
GRIPPER_LIMITS_DEGREES = (0.0, 400.0)
TIMESTEP = 0.002

# Driver defaults from erob_canopen.launch and erob_canopen_ros1.cpp.
_ENCODER_RESOLUTION = 524288
_PROFILE_ACCELERATION = np.array([10.0, 10.0, 10.0, 0.51, 60.0])
_POSITION_PROFILE_SPEED = np.array([5.72, 30.0])
_TORQUE_PER_AMPERE = np.array([0.132, 0.132, 0.126, 0.126, 0.132]) * 100 * 0.60
_RATED_CURRENT = np.array([18.0, 18.0, 12.0, 12.0, 6.0])
_SERVO_GAIN = np.array([320.0, 320.0, 240.0, 100.0, 1.0])

# The wrist STL contains two recognizable finger components. Their pin centers
# come from the CAD surfaces, but the encoder-to-finger travel is an estimate.
_FINGER_PIVOT_X = 0.0673
_FINGER_PIVOT_Z = -0.0313
_FINGER_ROTATION_PER_MOTOR_DEGREE = 10.0 / GRIPPER_LIMITS_DEGREES[1]


def drive_profile_degrees(value):
    """Use the source driver's /60 conversion and the encoder's 360° scale."""
    counts = np.trunc(np.asarray(value) / 60.0 * _ENCODER_RESOLUTION)
    return counts * (360.0 / _ENCODER_RESOLUTION)


def _fmt(values):
    return " ".join(format(float(value), ".16g") for value in values)


def _origin(element):
    origin = element.find("origin")
    if origin is None:
        return "0 0 0", "0 0 0"
    return origin.get("xyz", "0 0 0"), origin.get("rpy", "0 0 0")


def _quaternion(rpy):
    angles = np.fromstring(rpy, sep=" ") / 2.0
    cr, cp, cy = np.cos(angles)
    sr, sp, sy = np.sin(angles)
    return np.array([
        cr * cp * cy + sr * sp * sy,
        sr * cp * cy - cr * sp * sy,
        cr * sp * cy + sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
    ])


def _inertial(body, element):
    xyz, rpy = _origin(element)
    inertia = element.find("inertia").attrib
    local = np.array([[float(inertia[f"i{min(a, b)}{max(a, b)}"]) for b in "xyz"] for a in "xyz"])
    rotation = np.empty(9)
    mujoco.mju_quat2Mat(rotation, _quaternion(rpy))
    rotation = rotation.reshape(3, 3)
    tensor = rotation @ local @ rotation.T
    full = (tensor[0, 0], tensor[1, 1], tensor[2, 2], tensor[0, 1], tensor[0, 2], tensor[1, 2])
    ET.SubElement(body, "inertial", pos=xyz, mass=element.find("mass").get("value"), fullinertia=_fmt(full))


def _split_wrist_mesh(payload):
    """Extract connected left/right finger surfaces from the exported binary STL."""
    triangle_type = np.dtype([("normal", "<f4", (3,)), ("vertices", "<f4", (3, 3)), ("flags", "<u2")])
    (face_count,) = struct.unpack_from("<I", payload, 80)
    triangles = np.frombuffer(payload, dtype=triangle_type, count=face_count, offset=84)
    coordinates, vertex_ids = np.unique(triangles["vertices"].reshape(-1, 3).round(5), axis=0, return_inverse=True)
    face_ids = vertex_ids.reshape(-1, 3)
    sets = list(range(len(coordinates)))

    def root(index):
        while sets[index] != index:
            sets[index] = sets[sets[index]]
            index = sets[index]
        return index

    for a, b, c in face_ids.tolist():
        component = root(a)
        sets[root(b)] = component
        sets[root(c)] = component
    groups = np.array([root(index) for index in range(len(sets))])
    faces_by_group = groups[face_ids[:, 0]]
    fingers = {}
    for group in np.unique(faces_by_group):
        points = coordinates[groups == group]
        lower, upper = points.min(axis=0), points.max(axis=0)
        # Only the two opposed finger bodies extend this far past the wrist.
        if upper[2] > 0.055 and lower[2] < 0.0:
            if lower[0] > 0.0:
                fingers["right"] = group
            elif upper[0] < 0.0:
                fingers["left"] = group
    if fingers.keys() != {"left", "right"}:
        raise ValueError("Could not identify both finger surfaces in the original link4.STL")

    def encode(mask):
        selected = triangles[mask]
        return payload[:80] + struct.pack("<I", len(selected)) + selected.tobytes()

    fixed_wrist = encode(~np.isin(faces_by_group, list(fingers.values())))
    return fixed_wrist, {name: encode(faces_by_group == group) for name, group in fingers.items()}


def _make_fingers(wrist, asset, equalities, assets, payload):
    fixed_wrist, fingers = _split_wrist_mesh(payload)
    rotor = ET.SubElement(wrist, "body", name="gripper_motor")
    ET.SubElement(rotor, "inertial", pos="0 0 0", mass="0.1", diaginertia="0.002 0.002 0.002")
    ET.SubElement(rotor, "joint", name="Joint5", type="hinge", axis="0 0 1", limited="true",
                  range=_fmt(np.deg2rad(GRIPPER_LIMITS_DEGREES)), damping="0.003")
    for name, side in (("left", -1), ("right", 1)):
        finger_name = f"{name}_finger"
        file_name = f"{finger_name}.stl"
        assets[file_name] = fingers[name]
        ET.SubElement(asset, "mesh", name=finger_name, file=file_name)
        finger = ET.SubElement(wrist, "body", name=finger_name)
        ET.SubElement(finger, "inertial", pos=_fmt((side * 0.045, 0.0, 0.016)),
                      mass="0.09", diaginertia="0.00011 0.00014 0.00003")
        ET.SubElement(finger, "joint", name=finger_name, type="hinge", axis="0 1 0", limited="false",
                      pos=_fmt((side * _FINGER_PIVOT_X, 0.0005, _FINGER_PIVOT_Z)), damping="0.002")
        ET.SubElement(finger, "geom", type="mesh", mesh=finger_name, rgba="0.30 0.53 0.65 1")
        ET.SubElement(equalities, "joint", name=f"{name}_transmission", joint1=finger_name, joint2="Joint5",
                      polycoef=_fmt((0, -side * _FINGER_ROTATION_PER_MOTOR_DEGREE, 0, 0, 0)), solref="0.01 1")
    return fixed_wrist


def _compile_model(source_workspace):
    package = Path(source_workspace) / "src" / "arm5_urdf"
    robot = ET.parse(package / "urdf" / "arm5_urdf.urdf").getroot()
    xml = ET.Element("mujoco", model="Shenhao arm5")
    ET.SubElement(xml, "compiler", angle="radian", inertiafromgeom="false")
    ET.SubElement(xml, "option", timestep=str(TIMESTEP), integrator="implicitfast")
    defaults = ET.SubElement(xml, "default")
    # The CAD meshes are reused for external contact. Adjacent/overlapping
    # CAD hulls are not used as unverified self-collision limits.
    ET.SubElement(defaults, "geom", contype="1", conaffinity="2")
    asset = ET.SubElement(xml, "asset")
    ET.SubElement(asset, "texture", name="floor_tiles", type="2d", builtin="checker",
                  rgb1="0.12 0.16 0.20", rgb2="0.15 0.20 0.24", width="128", height="128")
    ET.SubElement(asset, "material", name="floor", texture="floor_tiles", texrepeat="4 4", reflectance="0")
    world = ET.SubElement(xml, "worldbody")
    ET.SubElement(world, "light", pos="0.5 -0.7 2", dir="-0.25 0.25 -1", diffuse="0.8 0.8 0.8")
    ET.SubElement(world, "light", pos="-1 0.9 1.5", dir="0.7 -0.4 -1", diffuse="0.5 0.5 0.5")
    ET.SubElement(world, "geom", name="floor", type="plane", pos="0 0 -0.80", size="2 2 0.1",
                  material="floor", contype="0", conaffinity="0")
    equalities = ET.SubElement(xml, "equality")
    actuators = ET.SubElement(xml, "actuator")

    definitions = {link.get("name"): link for link in robot.findall("link")}
    bodies = {"base_link": ET.SubElement(world, "body", name="base_link")}
    for index, joint in enumerate(robot.findall("joint")):
        parent = joint.find("parent").get("link")
        child = joint.find("child").get("link")
        xyz, rpy = _origin(joint)
        body = ET.SubElement(bodies[parent], "body", name=child, pos=xyz, quat=_fmt(_quaternion(rpy)))
        bodies[child] = body
        limits = joint.find("limit")
        lower, upper = float(limits.get("lower")), float(limits.get("upper"))
        # SolidWorks filled all four limit records with zero. Read real bounds
        # if present, otherwise keep the corresponding hinge movable.
        attrs = {"limited": "true", "range": _fmt((lower, upper))} if lower < upper else {"limited": "false"}
        ET.SubElement(body, "joint", name=JOINT_NAMES[index], type="hinge", axis=joint.find("axis").get("xyz"),
                      **attrs)

    assets = {}
    for link_name, body in bodies.items():
        definition = definitions[link_name]
        _inertial(body, definition.find("inertial"))
        visual = definition.find("visual")
        xyz, rpy = _origin(visual)
        mesh = visual.find("geometry/mesh")
        mesh_path = package / mesh.get("filename").replace("package://arm5_urdf/", "", 1)
        filename = mesh_path.name.lower()
        payload = mesh_path.read_bytes()
        if link_name == "link4":
            payload = _make_fingers(body, asset, equalities, assets, payload)
        assets[filename] = payload
        ET.SubElement(asset, "mesh", name=link_name, file=filename, scale=mesh.get("scale", "1 1 1"))
        ET.SubElement(body, "geom", type="mesh", name=link_name, mesh=link_name, pos=xyz,
                      quat=_fmt(_quaternion(rpy)), rgba=visual.find("material/color").get("rgba"))

    for name, gain, max_force in zip(JOINT_NAMES, _SERVO_GAIN, _RATED_CURRENT * _TORQUE_PER_AMPERE):
        ET.SubElement(actuators, "velocity", name=name, joint=name, kv=str(gain),
                      forcelimited="true", forcerange=_fmt((-max_force, max_force)))
    return mujoco.MjModel.from_xml_string(ET.tostring(xml, encoding="unicode"), assets=assets)


class ArmSimulation:
    """Five real-interface channels backed by seven mechanical coordinates."""

    joint_names = JOINT_NAMES

    def __init__(self, source_workspace):
        self.model = _compile_model(source_workspace)
        self.data = mujoco.MjData(self.model)
        joints = [self.model.joint(name) for name in JOINT_NAMES]
        self._position_index = np.array([joint.qposadr.item() for joint in joints])
        self._velocity_index = np.array([joint.dofadr.item() for joint in joints])
        self._passive_index = [self.model.joint(name).qposadr.item() for name in ("left_finger", "right_finger")]
        self._acceleration = np.deg2rad(drive_profile_degrees(_PROFILE_ACCELERATION))
        self._position_speed = np.deg2rad(np.r_[12.0, 12.0, 12.0, drive_profile_degrees(_POSITION_PROFILE_SPEED)])
        self._profile_velocity = np.zeros(5)
        self._velocity_target = np.zeros(3)
        self._position_target = np.zeros(5)
        self._position_start = 3
        self.reset()

    def positions(self):
        return np.rad2deg(self.data.qpos[self._position_index])

    def velocities(self):
        return np.rad2deg(self.data.qvel[self._velocity_index])

    def efforts(self):
        return self.data.actuator_force.copy()

    def currents(self):
        return self.efforts() / _TORQUE_PER_AMPERE

    def current_feedback(self):
        # eRob TPDO2: a signed per-mille reading multiplied by the raw 0x6075
        # rated current in mA. erob_joint_state_real.effort forwards that mA value.
        milliamps_per_count = _RATED_CURRENT
        return np.rint(self.currents() * 1000.0 / milliamps_per_count) * milliamps_per_count

    def reset(self, position_degrees=None):
        positions = np.zeros(5) if position_degrees is None else np.array(position_degrees, dtype=float)
        if positions.shape != (5,) or not np.isfinite(positions).all():
            raise ValueError("reset requires five finite joint angles in degrees")
        mujoco.mj_resetData(self.model, self.data)
        positions[4] = np.clip(positions[4], *GRIPPER_LIMITS_DEGREES)
        self.data.qpos[self._position_index] = np.deg2rad(positions)
        self.data.qpos[self._passive_index] = np.deg2rad(positions[4]) * np.array([1.0, -1.0]) * _FINGER_ROTATION_PER_MOTOR_DEGREE
        self._profile_velocity.fill(0.0)
        self._velocity_target.fill(0.0)
        self._position_target[:] = self.data.qpos[self._position_index]
        self._position_start = 3
        mujoco.mj_forward(self.model, self.data)
        self._set_actuator_control()
        mujoco.mj_forward(self.model, self.data)

    def _set_actuator_control(self):
        # Track the drive profile with ideal model feed-forward. The embedded
        # eRob servo gains and measured currents are not supplied in the export.
        bias = self.data.qfrc_bias[self._velocity_index]
        self.data.ctrl[:] = self._profile_velocity + bias / _SERVO_GAIN

    def step(self, velocity_degrees=None, position_degrees=None):
        """Step legacy velocity plus J4/J5 position, or all five absolute positions."""
        if velocity_degrees is not None:
            velocity_degrees = np.asarray(velocity_degrees, dtype=float)
            if velocity_degrees.shape != (3,) or not np.isfinite(velocity_degrees).all():
                raise ValueError("velocity command requires three finite values in degrees per second")
        if position_degrees is not None:
            position_degrees = np.asarray(position_degrees, dtype=float)
            if position_degrees.shape not in ((2,), (5,)) or not np.isfinite(position_degrees).all():
                raise ValueError("position command requires two or five finite values in degrees")
            if position_degrees.size == 5 and velocity_degrees is not None:
                raise ValueError("five absolute positions replace the velocity command")
        if velocity_degrees is not None:
            self._velocity_target[:] = np.deg2rad(drive_profile_degrees(velocity_degrees))
            self._position_start = 3
        if position_degrees is not None:
            self._position_start = 5 - position_degrees.size
            target = np.deg2rad(position_degrees)
            target[-1] = np.deg2rad(np.clip(position_degrees[-1], *GRIPPER_LIMITS_DEGREES))
            self._position_target[self._position_start:] = target

        axes = slice(self._position_start, None)
        position_error = self._position_target[axes] - self.data.qpos[self._position_index[axes]]
        braking_speed = np.sqrt(2.0 * self._acceleration[axes] * np.abs(position_error))
        position_velocity = np.sign(position_error) * np.minimum(self._position_speed[axes], braking_speed)
        # Bound the final position step so the ideal motion profile settles
        # without toggling its direction around the target.
        last_step_speed = np.abs(position_error) / self.model.opt.timestep
        position_velocity = np.clip(position_velocity, -last_step_speed, last_step_speed)
        velocity_target = np.concatenate((self._velocity_target[:self._position_start], position_velocity))
        delta = self._acceleration * self.model.opt.timestep
        self._profile_velocity += np.clip(velocity_target - self._profile_velocity, -delta, delta)
        self._set_actuator_control()
        mujoco.mj_step(self.model, self.data)
