"""Fully submerged, still-water forces and A3 contact fixtures for the WA100."""

from dataclasses import dataclass
import math
import struct
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from verify_wa100 import MODEL, read_mesh_assets


WATER_DENSITY = 1000.0  # kg/m³, nominal fresh water
ABS_DENSITY = 1040.0  # kg/m³, INEOS Styrolution Terluran GP-22, ISO 1183
ABS_SIDE = 0.035  # m
SLIDING_FRICTION = 0.6  # estimated underwater pad/ABS coefficient
CD_HAND = 1.1  # engineering estimates, based on box-projected areas
CD_CUBE = 1.05
PAD_RADIUS = 0.006
PAD_SITE_RADIUS = 0.008
ABS_BODY = "abs_cube"
PADS = {
    "thumb": ("Thumb_L3", (-0.002, -0.033, -0.00665)),
    **{finger: (f"{finger.title()}_Finger_L2", (0.003, 0.050, 0.00665))
       for finger in ("index", "middle", "ring", "little")},
}
PINCH_DEG = (58.0, 54.0, 0.0, 60.0, 0.0, 0.0)
GRIP_DEG = (62.0, 52.0, 0.0, 64.0, 0.0, 0.0)


def vec(values):
    return " ".join(f"{v:.16g}" for v in values)


def box_areas(extents):
    x, y, z = extents
    return np.array((y * z, x * z, x * y))


@dataclass(frozen=True)
class Displacement:
    name: str
    volume_m3: float
    center_m: np.ndarray
    projected_box_areas_m2: np.ndarray
    drag_coefficient: float
    multi_edges: int = 0


def mesh_displacement(name, stl):
    """Integrate an oriented binary STL surface in the original link frame."""
    n_faces = struct.unpack_from("<I", stl, 80)[0]
    dtype = np.dtype([("normal", "<f4", (3,)), ("triangle", "<f4", (3, 3)), ("attr", "<u2")])
    if len(stl) != 84 + n_faces * dtype.itemsize:
        raise ValueError(f"{name} is not a binary STL with a complete triangle list")
    triangles = np.frombuffer(stl, dtype=dtype, offset=84)["triangle"].astype(float)
    vertices = triangles.reshape(-1, 3)
    _, ids = np.unique(np.round(vertices / 1e-8).astype(np.int64), axis=0, return_inverse=True)
    faces = ids.reshape(-1, 3)
    distinct = ((faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0]))
    faces = faces[distinct]
    edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
    _, edge_ids, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    signed_incidence = np.bincount(edge_ids, weights=np.sign(edges[:, 1] - edges[:, 0]))
    if np.any(signed_incidence):
        raise ValueError(f"{name} has an unbalanced oriented STL boundary")
    origin = (vertices.min(axis=0) + vertices.max(axis=0)) / 2
    a, b, c = (triangles[distinct] - origin).transpose(1, 0, 2)
    dv = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
    signed_volume = float(dv.sum())
    if not math.isfinite(signed_volume) or abs(signed_volume) < 1e-10:
        raise ValueError(f"{name} has no usable signed volume")
    center = origin + np.sum(dv[:, None] * (a + b + c), axis=0) / (4 * signed_volume)
    return Displacement(name, abs(signed_volume), center, box_areas(np.ptp(vertices, axis=0)),
                        CD_HAND, int(np.count_nonzero(counts != 2)))


def hand_and_displacement():
    xml = MODEL.read_text(encoding="utf-8")
    scene = ET.fromstring(xml)
    _, assets = read_mesh_assets(scene)
    pieces = tuple(mesh_displacement(name.removesuffix(".STL"), stl) for name, stl in assets.items())
    if len(pieces) != 12:
        raise ValueError("Expected the palm and eleven link displacement estimates")
    return xml, assets, pieces


@dataclass(frozen=True)
class Cube:
    name: str
    side_m: float
    density_kg_m3: float

    @property
    def mass_kg(self):
        return self.density_kg_m3 * self.side_m**3

    @property
    def displacement(self):
        return Displacement(self.name, self.side_m**3, np.zeros(3), np.full(3, self.side_m**2), CD_CUBE)


ABS_CUBE = Cube(ABS_BODY, ABS_SIDE, ABS_DENSITY)
ABS_MASS = ABS_CUBE.mass_kg
CUBE_DISPLACEMENT = ABS_CUBE.displacement


def quadratic_drag(velocity_world, rotation, projected_areas, density, cd):
    speed = np.linalg.norm(velocity_world)
    if speed == 0:
        return np.zeros(3)
    area = np.abs(rotation.T @ (velocity_world / speed)) @ projected_areas
    return -0.5 * density * cd * area * speed * velocity_world


class StillWater:
    """Apply buoyancy and quadratic drag at each link's center of displacement."""

    def __init__(self, model, pieces, density=WATER_DENSITY):
        self.model = model
        self.density = density
        self.pieces = pieces
        self.bodies = tuple(model.body(piece.name).id for piece in pieces)
        self.jacp = np.empty((3, model.nv))
        self.jacr = np.empty((3, model.nv))
        self.last_generalized = np.zeros(model.nv)
        self.buoyancy = np.array([-density * piece.volume_m3 * model.opt.gravity for piece in pieces])
        self.last_drag_N = np.zeros(len(pieces))
        self.peak_drag_N = self.last_drag_N.copy()
        self.torsional_drag = np.array([
            0.5 * density * piece.drag_coefficient * piece.projected_box_areas_m2.mean()
            * (3 * piece.volume_m3 / (4 * math.pi)) for piece in pieces
        ])

    def apply(self, data):
        self.last_generalized.fill(0.0)
        for i, (body, piece) in enumerate(zip(self.bodies, self.pieces, strict=True)):
            rotation = data.xmat[body].reshape(3, 3)
            center = data.xpos[body] + rotation @ piece.center_m
            mj.mj_jac(self.model, data, self.jacp, self.jacr, center, body)
            velocity = self.jacp @ data.qvel
            omega = self.jacr @ data.qvel
            drag = quadratic_drag(velocity, rotation, piece.projected_box_areas_m2,
                                  self.density, piece.drag_coefficient)
            drag_moment = -self.torsional_drag[i] * np.linalg.norm(omega) * omega
            self.last_generalized += self.jacp.T @ (self.buoyancy[i] + drag) + self.jacr.T @ drag_moment
            self.last_drag_N[i] = np.linalg.norm(drag)
        np.maximum(self.peak_drag_N, self.last_drag_N, out=self.peak_drag_N)
        data.qfrc_applied += self.last_generalized


def step_water(model, data, water, *, apply_external=None):
    mj.mj_step1(model, data)
    data.qfrc_applied[:] = 0.0
    water.apply(data)
    if apply_external is not None:
        apply_external(data)
    mj.mj_step2(model, data)


def set_hand_pose(model, data, degrees):
    """Set the six native drives and initialize their five equality followers."""
    data.ctrl[:6] = np.deg2rad(degrees)
    drivers = model.actuator_trnid[:6, 0]
    data.qpos[model.jnt_qposadr[drivers]] = data.ctrl[:6]
    for e in range(model.neq):
        first, second = model.jnt_qposadr[[model.eq_obj1id[e], model.eq_obj2id[e]]]
        data.qpos[first] = model.qpos0[first] + np.polynomial.polynomial.polyval(
            data.qpos[second] - model.qpos0[second], model.eq_data[e, :5]
        )
    mj.mj_forward(model, data)


def pad_center(data, model, finger):
    name, offset = PADS[finger]
    b = model.body(name).id
    return data.xpos[b] + data.xmat[b].reshape(3, 3) @ offset


def pickup_geometry(hand, pinch_deg=PINCH_DEG):
    data = mj.MjData(hand)
    set_hand_pose(hand, data, pinch_deg)
    thumb = pad_center(data, hand, "thumb")
    middle = pad_center(data, hand, "middle")
    delta = middle - thumb
    yaw = math.atan2(delta[1], delta[0])
    return (thumb + middle) / 2, (math.cos(yaw / 2), 0, 0, math.sin(yaw / 2))


def contact_scene(hand_xml, *, center=None, block=ABS_CUBE,
                  quat=(1, 0, 0, 0), guided=False, moving_wrist=False, friction=SLIDING_FRICTION):
    half_side = block.side_m / 2
    if center is None:
        center = (0.18, 0, 0.003 + half_side)
    root = ET.fromstring(hand_xml)
    root.set("model", "WA100_underwater")
    root.remove(root.find("keyframe"))
    world = root.find("worldbody")
    palm = world.find("body[@name='base_link']")
    for elem in palm.iter("geom"):
        elem.attrib.update(contype="0", conaffinity="0")
    sensors = ET.SubElement(root, "sensor")
    contact_friction = f"{friction} {0.001 if friction else 0} 0"
    for finger, (name, offset) in PADS.items():
        body = palm.find(f".//body[@name='{name}']")
        ET.SubElement(body, "geom", name=f"pad_{finger}", type="sphere", size=str(PAD_RADIUS), pos=vec(offset),
                      contype="1", conaffinity="2", condim="4", friction=contact_friction,
                      rgba="0.12 0.65 0.72 1")
        ET.SubElement(body, "site", name=f"tip_{finger}", type="sphere", size=str(PAD_SITE_RADIUS),
                      pos=vec(offset), rgba="0.12 0.65 0.72 0")
        ET.SubElement(sensors, "touch", name=f"touch_{finger}", site=f"tip_{finger}")

    if moving_wrist:
        carriage = ET.Element("body", name="wrist_carriage")
        ET.SubElement(carriage, "inertial", pos="0 0 0", mass="0.1", diaginertia="0.001 0.001 0.001")
        ET.SubElement(carriage, "joint", name="wrist_lift", type="slide", axis="0 0 1", range="-0.01 0.2")
        world.remove(palm)
        carriage.append(palm)
        # Keep palm descendants before the free cube for predictable qpos ordering.
        world.append(carriage)
        ET.SubElement(root.find("actuator"), "position", name="fixture_lift", joint="wrist_lift",
                      kp="5000", kv="100", ctrlrange="-0.01 0.2", forcerange="-100 100")
        support_z = center[2] - half_side - 0.008
        ET.SubElement(world, "geom", name="support", type="box", size="0.012 0.012 0.008",
                      pos=vec((center[0], center[1], support_z)), contype="4", conaffinity="2",
                      friction=contact_friction, rgba="0.23 0.38 0.46 1")
    if not guided:
        ET.SubElement(world, "geom", name="floor", type="plane", size="0.35 0.35 0.02",
                      pos=vec((0, 0, -0.21 if moving_wrist else 0.0)), contype="4", conaffinity="2",
                      friction=contact_friction, rgba="0.13 0.20 0.28 1")

    cube = ET.SubElement(world, "body", name=block.name, pos=vec(center), quat=vec(quat))
    inertia = block.mass_kg * block.side_m**2 / 6
    ET.SubElement(cube, "inertial", pos="0 0 0", mass=str(block.mass_kg), diaginertia=vec((inertia,) * 3))
    if guided:
        ET.SubElement(cube, "joint", name="weighing_guide", type="slide", axis="0 0 1")
    else:
        ET.SubElement(cube, "freejoint", name="cube_free")
    ET.SubElement(cube, "geom", name=block.name, type="box", size=vec((half_side,) * 3),
                  contype="2", conaffinity="1", condim="4", friction=contact_friction,
                  rgba="1 0.60 0.20 1")
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


def touch_normals(data):
    return {finger: float(data.sensor(f"touch_{finger}").data[0]) for finger in PADS}


def contact_forces(model, data, geom_id):
    """Yield the other geom, force on geom_id in world coordinates, and normal magnitude."""
    wrench = np.empty(6)
    for i in range(data.ncon):
        contact = data.contact[i]
        if geom_id not in contact.geom:
            continue
        mj.mj_contactForce(model, data, i, wrench)
        first, second = contact.geom
        sign = 1 if second == geom_id else -1
        yield (first if second == geom_id else second,
               sign * contact.frame.reshape(3, 3).T @ wrench[:3], float(wrench[0]))
