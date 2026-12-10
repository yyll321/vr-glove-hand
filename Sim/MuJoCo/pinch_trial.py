"""Fit one free two-finger test piece to the registered WA100."""

from dataclasses import dataclass
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from continuous_retarget import GUIDE_RAD
from underwater import SLIDING_FRICTION, vec


TRIAL_NAME = "wa100_pinch_trial"
PIECE_GEOMS = ("pinch_waist", "pinch_lower_rim", "pinch_upper_rim")
TRIAL_MASK = 16
REFERENCE_SCALE = 2.592
# Reference dimensions in scene metres, measured against the installed pads.
FIT_CLOSURE = .99
APPROACH_M = .025
PINCH_AXIS_TILT = .4
WAIST_MARGIN_M = .007
MASS_KG = .006
RIM_EXTENSION_M = .012
SEAT_DROP_M = .001
MIN_WIDTH_M = .032
MIN_HEIGHT_M = .020


@dataclass(frozen=True)
class TrialFixture:
    center: np.ndarray
    quaternion: np.ndarray
    waist_size: np.ndarray
    rim_size: np.ndarray
    mass: float


def install_trial(world, model, palm_position, palm_quat, hand_scale):
    """Fit the waist at the first-contact pose and rest the piece on a fixed cradle."""
    data = mj.MjData(model)
    data.qpos[:3] = palm_position
    data.qpos[3:7] = palm_quat
    for name, angle in zip(("Thumb_J1", "Thumb_J2", "Index_Finger_J1"), GUIDE_RAD * FIT_CLOSURE, strict=True):
        data.joint(name).qpos[0] = angle
    follower = model.jnt_qposadr[model.eq_obj1id]
    driver = model.jnt_qposadr[model.eq_obj2id]
    data.qpos[follower] = data.qpos[driver]
    mj.mj_kinematics(model, data)

    thumb, index = (model.geom("pad_" + finger).id for finger in ("thumb", "index"))
    points = np.empty(6)
    separation = mj.mj_geomDistance(model, data, thumb, index, 2., points)
    thumb_face, index_face = points.reshape(2, 3)
    span = index_face - thumb_face
    if separation <= 1e-6:
        thumb_face, index_face = data.geom_xpos[[thumb, index]]
        span = index_face - thumb_face
    # Partly follow the pad slope. This supports both tips while keeping
    # the piece shallow enough to lift vertically out of the cradle.
    span[2] *= PINCH_AXIS_TILT
    norm = np.linalg.norm(span)
    axis = span / norm if norm > 1e-6 else np.array([1., 0., 0.])
    up = np.array([0., 0., 1.])
    side = np.cross(up, axis)
    if np.linalg.norm(side) < 1e-6:
        side = np.array([0., 1., 0.])
    side /= np.linalg.norm(side)
    lift_axis = np.cross(axis, side)
    rotation = np.column_stack((axis, side, lift_axis))
    extent = rotation.T @ (index_face - thumb_face)

    scale = hand_scale / REFERENCE_SCALE
    depth = float(np.clip(extent[0] + WAIST_MARGIN_M * scale, .025 * scale, .075 * scale))
    width = max(MIN_WIDTH_M * scale, abs(extent[1]) + .012 * scale)
    height = max(MIN_HEIGHT_M * scale, abs(extent[2]) + .012 * scale)
    waist_size = np.array([depth, width, height])
    rim_size = np.array([depth + 2 * RIM_EXTENSION_M * scale, width, .004 * scale])
    center = (thumb_face + index_face) * .5 - APPROACH_M * scale * up
    center -= SEAT_DROP_M * scale * lift_axis
    ext_z = height / 2 + rim_size[2]
    floor_clearance = np.abs(rotation[2]) @ np.array([*(rim_size[:2] / 2), ext_z + .012 * scale])
    center[2] = max(center[2], floor_clearance)
    quaternion = np.empty(4)
    mj.mju_mat2Quat(quaternion, rotation.ravel())

    piece_mass = MASS_KG * scale ** 3
    body = ET.SubElement(world, "body", name=TRIAL_NAME, pos=vec(center), quat=vec(quaternion))
    ET.SubElement(body, "freejoint", name=TRIAL_NAME)
    # The parent model requires explicit inertials. The two rims are symmetric
    # about the waist, so the body origin is also its center of mass.
    dimensions_by_part = (waist_size, rim_size, rim_size)
    rim_center_z = (height + rim_size[2]) / 2
    centers_z = (0., -rim_center_z, rim_center_z)
    volume = sum(np.prod(dimensions) for dimensions in dimensions_by_part)
    inertia = np.zeros(3)
    friction = f"{SLIDING_FRICTION} 0.001 0"
    for name, dimensions, z, color in zip(
            PIECE_GEOMS, dimensions_by_part, centers_z,
            ("0.10 0.68 0.54 1", "0.32 0.92 0.69 1", "0.32 0.92 0.69 1"), strict=True):
        part_mass = piece_mass * np.prod(dimensions) / volume
        squared = dimensions ** 2
        inertia += part_mass * ((squared.sum() - squared) / 12 + np.array([z * z, z * z, 0.]))
        ET.SubElement(body, "geom", name=name, type="box", pos=vec((0, 0, z)), size=vec(dimensions / 2),
                      contype=str(2 | TRIAL_MASK), conaffinity="1", condim="4", friction=friction, rgba=color)
    ET.SubElement(body, "inertial", pos="0 0 0", mass=str(piece_mass), diaginertia=vec(inertia))

    base = center - (ext_z + .006 * scale) * lift_axis
    edge_half_size = rim_size[:2] / 2
    ET.SubElement(world, "geom", name="pinch_cradle", type="box", pos=vec(base), quat=vec(quaternion),
                  size=vec([*(edge_half_size + .013 * scale), .006 * scale]),
                  contype="0", conaffinity=str(TRIAL_MASK), friction=friction, rgba="0.25 0.34 0.40 1")
    for i in range(2):
        for sign in (-1, 1):
            # Leave the uphill edge open so vertical lifting clears the fixture.
            if i == 0 and sign * axis[2] > .05:
                continue
            lip_center = center - (ext_z - .002 * scale) * lift_axis
            lip_center += sign * (edge_half_size[i] + .0045 * scale) * rotation[:, i]
            lip_size = edge_half_size + .004 * scale
            lip_size[i] = .003 * scale
            ET.SubElement(world, "geom", name=f"pinch_cradle_lip_{i}_{sign}", type="box",
                          pos=vec(lip_center), quat=vec(quaternion), size=vec([*lip_size, .002 * scale]),
                          contype="0", conaffinity=str(TRIAL_MASK), friction=friction, rgba="0.34 0.43 0.48 1")
    pillar = base.copy()
    pillar[2] = max(0., base[2] - .006 * scale) / 2
    if pillar[2] > 1e-4:
        ET.SubElement(world, "geom", name="pinch_stand", type="cylinder",
                      pos=vec(pillar), size=vec([.015 * scale, pillar[2]]),
                      contype="0", conaffinity="0", rgba="0.16 0.22 0.27 1")
    return TrialFixture(center, quaternion, waist_size, rim_size, piece_mass)
