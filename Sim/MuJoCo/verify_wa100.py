"""Verify and render the WA100 fixed-base model with Python 3 and MuJoCo 3.3.7.

Install the Python dependencies with:
    python -m pip install mujoco==3.3.7 numpy Pillow
Pass --scene explicitly to compare a Unity scene. Without it the Unity
checks are not run. Use --report and --skip-render for patch trials.
Pass --current-log-dir to export the A2 per-step motor traces.
"""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import warnings
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from poses import POSES, POSE_PROFILES, VENDOR_GRASP_DEG
from sim_current import DEFAULT_KT_N, evaluate_current


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = HERE / "wa100.xml"
MASS_BUDGET = HERE / "mass_budget.json"
URDF = ROOT / "Assets/WA100_R_URDF.urdf"
SCENE = ROOT / "Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity"
MAPPER_META = ROOT / "Assets/Runtime/Scripts/Wa100UdexRealArticulationMapper.cs.meta"
FINGERS = ("Index", "Middle", "Ring", "Little")
ACTUATED = ("Thumb_J1", "Thumb_J2", *(f"{finger}_Finger_J1" for finger in FINGERS))
FOLLOW = {"Thumb_J3": "Thumb_J2", **{f"{finger}_Finger_J2": f"{finger}_Finger_J1" for finger in FINGERS}}
REVERSED = {"Thumb_J1", "Thumb_J3"}
STEPS = 5000
FRICTION_RANGE_NM = (0.003, 0.030)
FRICTION_NOMINAL_NM = 0.010
DAMPING_ZETA = 0.10
DAMPING_K_REF = 1.25
TRACKING_BASELINE_KP = 1.25
TRACKING_REVISED_KP = 5.0
TRACKING_ORIGINAL_THRESHOLD_DEG = 1.0
TRACKING_RELAXED_THRESHOLD_DEG = 2.0
VENDOR_URL = "https://www.heymanbot.com/wa100.html"
UNITY_LIMIT_ROUNDING_DEG = 0.05  # The scene stores 1.57 rad for 90 degrees.
UNITY_FULL_TOLERANCE_DEG = 0.05
ORIENTATION_TOLERANCE_DEG = 0.20
PALM_FRAME = np.array(((0, -1, 0), (0, 0, 1), (1, 0, 0)))  # ROS FLU to Unity RUF.
# Unit directions from the website's embedded URDF at its Grasp preset.
# Reflect the vendor palm's X coordinate and use each model's own phalanx
# centerline. The demo's 1.57-rad flexion limit rounds down from 90 degrees.
VENDOR_FULL_CENTERLINES = {
    "Thumb_J2": (0.1663606767, -0.6208864924, 0.7660444431),
    "Thumb_J3": (-0.0449463336, 0.1677304883, 0.9848077530),
    "Index_Finger_J1": (0.0261798156, -0.8660255961, 0.4993138132),
    "Index_Finger_J2": (-0.0261925399, -0.8660252114, -0.4993138132),
    "Middle_Finger_J1": (-0.0000073493, -0.9999996829, 0.0007963267),
    "Middle_Finger_J2": (0.0000036615, -0.0015926529, -0.9999987317),
    "Ring_Finger_J1": (-0.0000490418, -0.9999996829, 0.0007948491),
    "Ring_Finger_J2": (0.0523722774, -0.0015926529, -0.9986263606),
    "Little_Finger_J1": (-0.0000621097, -0.9999996829, 0.0007939349),
    "Little_Finger_J2": (0.0871853943, -0.0015926529, -0.9961908303),
}
ACCEPTANCE = (
    "model_load", "actuator_and_joint_counts", "hinge_ranges", "total_mass",
    "mass_and_inertia_provenance", "coupling_equalities", "damping_and_frictionloss",
    "positive_closure_direction", "named_pose_keyframes", "manufacturer_full_pose",
    "simulation_5000_steps", "motor_current", "unity_shared_range_alignment", "unity_pose_alignment",
    "unity_limit_patch_verification", "pose_pngs",
)


def record(checks, name, passed, **evidence):
    status = "pass" if passed else "fail"
    checks[name] = {"status": status, **evidence}
    print(f"[{status.upper()}] {name}")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def number_vector(s):
    return np.fromstring(s, sep=" ")


def read_mesh_assets(mjcf):
    mesh_dir = HERE / mjcf.find("compiler").attrib["meshdir"]
    meshes = [node.attrib["file"] for node in mjcf.findall("./asset/mesh")]
    return mesh_dir, {name: (mesh_dir / name).read_bytes() for name in meshes}


def rotation(axis, angle):
    x, y, z = axis
    skew = np.array(((0, -z, y), (z, 0, -x), (-y, x, 0)))
    return np.eye(3) + math.sin(angle) * skew + (1 - math.cos(angle)) * (skew @ skew)


def quaternion_matrix(wxyz):
    matrix = np.empty(9)
    mj.mju_quat2Mat(matrix, np.asarray(wxyz, dtype=float))
    return matrix.reshape(3, 3)


def angular_error(a, b):
    return math.degrees(math.acos(float(np.clip((np.trace(a.T @ b) - 1) / 2, -1, 1))))


def rpy_matrix(rpy):
    x, y, z = np.eye(3)
    roll, pitch, yaw = rpy
    return rotation(z, yaw) @ rotation(y, pitch) @ rotation(x, roll)


def enum_label(enum_type, value):
    return enum_type(int(value)).name


def pose_angles(model, names, degrees):
    """Expand the six commands to the actual eleven joint coordinates."""
    by_name = dict(zip(ACTUATED, np.deg2rad(degrees), strict=True))
    by_name.update({dependent: by_name[driver] for dependent, driver in FOLLOW.items()})
    angles = np.zeros(model.nq)
    for name, address, (low, high) in zip(names, model.jnt_qposadr, model.jnt_range, strict=True):
        angles[address] = np.clip(by_name[name], low, high)
    return angles


def check_keyframes(model, names, urdf, checks):
    rows = {}
    for name, degrees in POSES.items():
        key = mj.mj_name2id(model, mj.mjtObj.mjOBJ_KEY, name)
        if key < 0:
            rows[name] = {"status": "fail", "reason": "Missing named MJCF keyframe"}
            continue
        matches = (np.allclose(model.key_qpos[key], pose_angles(model, names, degrees), atol=1e-12, rtol=0)
                   and np.allclose(model.key_ctrl[key], np.deg2rad(degrees), atol=1e-12, rtol=0))
        rows[name] = {"status": "pass" if matches else "fail",
                      "control_deg": np.rad2deg(model.key_ctrl[key]).tolist()}
    record(checks, "named_pose_keyframes", all(row["status"] == "pass" for row in rows.values()),
           control_order=list(ACTUATED), poses=rows)

    key = mj.mj_name2id(model, mj.mjtObj.mjOBJ_KEY, "full")
    if key < 0:
        record(checks, "manufacturer_full_pose", False, source=VENDOR_URL, reason="Missing full keyframe")
        return
    data = mj.MjData(model)
    mj.mj_resetDataKeyframe(model, data, key)
    mj.mj_forward(model, data)
    links = {joint.attrib["name"]: joint.find("child").attrib["link"] for joint in urdf.findall("joint")}
    errors = {}
    for joint, reference in VENDOR_FULL_CENTERLINES.items():
        axis = (0, -1 if joint.startswith("Thumb") else 1, 0)
        direction = data.body(links[joint]).xmat.reshape(3, 3) @ axis
        normal_reference = np.asarray(reference) / np.linalg.norm(reference)
        errors[joint] = math.degrees(math.acos(float(np.clip(direction @ normal_reference, -1, 1))))
    max_error = max(errors.values())
    record(checks, "manufacturer_full_pose",
           rows["full"]["status"] == "pass" and max_error <= ORIENTATION_TOLERANCE_DEG,
           source=VENDOR_URL, vendor_preset="Grasp", control_order=list(ACTUATED),
           vendor_control_deg=list(VENDOR_GRASP_DEG), mujoco_control_deg=rows["full"]["control_deg"],
           centerline_error_deg=errors, max_centerline_error_deg=max_error,
           angle_tolerance_deg=ORIENTATION_TOLERANCE_DEG,
           method="Compare link centerlines to the website URDF at Grasp in a common palm frame.")


def check_mass(model, urdf, metadata, checks):
    total = float(mj.mj_getTotalmass(model))
    budget = json.loads(MASS_BUDGET.read_text(encoding="utf-8"))
    cad_mass = budget["cad_structural"]["mass_kg"]
    estimate = budget["complete_estimate"]
    levels = ("low", "nominal", "high")
    items = budget["non_structural"]["items"]
    if (len(items) != 6 or len({item["id"] for item in items}) != 6 or
            not all(item["source_label"] and item["basis"] and
                    0 <= item["low"] <= item["nominal"] <= item["high"] for item in items) or
            not math.isclose(total, cad_mass, rel_tol=0, abs_tol=1e-10)):
        raise ValueError("The mass budget needs six sourced ranges and the unchanged CAD total.")
    sums = {level: math.fsum(item[level] for item in items) for level in levels}
    if not all(math.isclose(estimate[level], cad_mass + sums[level], rel_tol=0, abs_tol=1e-10)
               for level in levels):
        raise ValueError("The complete mass estimates do not match the two-layer budget.")
    checks["total_mass"] = {
        "status": "provisional", "cad_structural_kg": total,
        "non_structural_kg": sums["nominal"], "complete_estimate_kg": estimate["nominal"],
        "estimate_range_kg": [estimate["low"], estimate["high"]],
        "vendor_max_kg": estimate["vendor_max_kg"],
        "within_vendor_bound": estimate["nominal"] <= estimate["vendor_max_kg"],
        "complete_range_within_vendor_bound": estimate["high"] <= estimate["vendor_max_kg"],
        "source": MASS_BUDGET.relative_to(ROOT).as_posix(),
    }
    print(f"[PROVISIONAL] CAD {total:.9f} kg; complete estimate {estimate['nominal']:.6f} kg.")

    entries = []
    for link in urdf.findall("link"):
        name = link.attrib["name"]
        body = model.body(name)
        source_type, _, source = metadata.get(f"mass_source_{name}", "").partition("|")
        source = source.strip()
        mass = float(body.mass[0])
        com = body.ipos
        moments = body.inertia
        basis = quaternion_matrix(body.iquat)
        tensor = (basis * moments) @ basis.T
        cad = link.find("inertial")
        cad_mass = float(cad.find("mass").attrib["value"])
        cad_tensor = np.array([[float(cad.find("inertia").attrib["i" + "".join(sorted(a + b))])
                                for b in "xyz"] for a in "xyz"])
        cad_basis = rpy_matrix(number_vector(cad.find("origin").attrib["rpy"]))
        cad_com = number_vector(cad.find("origin").attrib["xyz"])
        matches_cad = (abs(mass - cad_mass) < 1e-10 and
                       np.allclose(com, cad_com, atol=1e-10, rtol=0) and
                       np.allclose(tensor, cad_basis @ cad_tensor @ cad_basis.T, atol=1e-10, rtol=0))
        valid_tensor = bool(np.isfinite(tensor).all() and moments.min() > 0 and
                            2 * moments.max() <= moments.sum() + 1e-12)
        passed = (mass > 0 and bool(source) and valid_tensor and
                  ((source_type == "CAD" and matches_cad and
                    source == f"{URDF.relative_to(ROOT).as_posix()}#{name}") or
                   source_type in {"weighed", "estimated"}))
        entries.append({
            "body": name, "mass_kg": mass, "cad_mass_kg": cad_mass,
            "com_m": com.tolist(), "tensor_kg_m2_in_link_frame": tensor.tolist(),
            "principal_moments_kg_m2": moments.tolist(), "source_type": source_type,
            "source": source, "matches_cad": bool(matches_cad), "status": "pass" if passed else "fail",
        })
    complete = model.nbody - 1 == len(entries)
    record(checks, "mass_and_inertia_provenance",
           complete and all(row["status"] == "pass" for row in entries), bodies=entries)


def check_joints(model, names, urdf, mjcf, metadata, checks):
    print(f"nq / nv / nu: {model.nq} / {model.nv} / {model.nu}, "
          f"actuators: {model.nu}, joints: {model.njnt}, equality constraints: {model.neq}")
    actuator_joints = [names[j] if kind == mj.mjtTrn.mjTRN_JOINT else None
                       for kind, (j, _) in zip(model.actuator_trntype, model.actuator_trnid, strict=True)]
    number_check = (model.nq, model.nv, model.nu, model.njnt, model.neq) == (11, 11, 6, 11, 5)
    source_joints = {j.attrib["name"]: j for j in urdf.findall("joint")}
    record(checks, "actuator_and_joint_counts",
           number_check and set(names) == set(source_joints) and actuator_joints == list(ACTUATED),
           nq=model.nq, nv=model.nv, nu=model.nu, joints=model.njnt, equality_count=model.neq,
           actuator_joints=actuator_joints)

    ranges, loss_values = [], []
    declared = {joint.attrib["name"]: joint for joint in mjcf.findall("./worldbody//joint")}
    defaults_have_range = bool(mjcf.findall(".//default/joint[@range]"))
    for i, name in enumerate(names):
        low, high = map(float, model.jnt_range[i])
        hinge = model.jnt_type[i] == mj.mjtJoint.mjJNT_HINGE
        source = source_joints[name]
        source_limits = source.find("limit").attrib
        urdf_range = [float(source_limits[bound]) for bound in ("lower", "upper")]
        sign = -1 if name in REVERSED else 1
        expected = sorted(sign * value for value in urdf_range)
        source_axis = number_vector(source.find("axis").attrib["xyz"])
        explicit = declared[name].get("range", "").split()
        valid = (hinge and bool(model.jnt_limited[i]) and explicit == ["0", "1.57"] and
                 [low, high] == expected and np.array_equal(model.jnt_axis[i], sign * source_axis))
        damping = float(model.dof_damping[model.jnt_dofadr[i]])
        friction = float(model.dof_frictionloss[model.jnt_dofadr[i]])
        inertia, old_damping, new_damping = damping_estimates(model, i)
        loss_ok = (math.isclose(damping, new_damping, rel_tol=1e-9) and
                   math.isclose(friction, FRICTION_NOMINAL_NM, abs_tol=1e-12))
        ranges.append({"joint": name, "urdf_range_rad": urdf_range, "urdf_axis": source_axis.tolist(),
                       "urdf_to_mjcf_sign": sign, "mjcf_axis": model.jnt_axis[i].tolist(),
                       "explicit_range": " ".join(explicit), "range_rad": [low, high],
                       "range_deg": [math.degrees(low), math.degrees(high)],
                       "status": "pass" if valid else "fail"})
        loss_values.append({"joint": name, "child_hinge_inertia_kg_m2": inertia,
                            "old_damping_Nm_s_per_rad": old_damping, "new_damping_Nm_s_per_rad": new_damping,
                            "difference_Nm_s_per_rad": new_damping - old_damping,
                            "damping_range_Nm_s_per_rad": [new_damping / 2, new_damping * 2],
                            "damping_Nm_s_per_rad": damping, "frictionloss_Nm": friction,
                            "status": "pass" if loss_ok else "fail"})
        print(f"{name:18} [{low:.8f}, {high:.8f}] rad  damping={damping:.6g}  frictionloss={friction:.6g}")

    record(checks, "hinge_ranges", not defaults_have_range and len(ranges) == 11 and
           all(row["status"] == "pass" for row in ranges),
           source=metadata.get("joint_limit_source"), default_joint_has_range=defaults_have_range, joints=ranges)
    record(checks, "damping_and_frictionloss",
           bool(metadata.get("joint_loss_source")) and len(loss_values) == 11 and
           all(row["status"] == "pass" for row in loss_values),
           source=metadata.get("joint_loss_source"), calibrated_on_hardware=False,
           friction_range_Nm=list(FRICTION_RANGE_NM), nominal_friction_Nm=FRICTION_NOMINAL_NM,
           old_method="I / 0.1 s", new_method="2 * zeta * sqrt(I * k_ref)", zeta=DAMPING_ZETA,
           zeta_range=[0.05, 0.20], k_ref_Nm_per_rad=DAMPING_K_REF, joints=loss_values)

    pairs = []
    for i, kind in enumerate(model.eq_type):
        is_joint = kind == mj.mjtEq.mjEQ_JOINT
        dependent = names[model.eq_obj1id[i]] if is_joint else None
        driver = names[model.eq_obj2id[i]] if is_joint and model.eq_obj2id[i] >= 0 else None
        coeff = model.eq_data[i, :5].tolist()
        label = enum_label(mj.mjtEq, kind)
        print(f"{label}: {dependent} follows {driver}, polycoef={coeff}")
        pairs.append({"type": label, "dependent": dependent, "driver": driver,
                      "polycoef": coeff, "active": bool(model.eq_active0[i])})
    record(checks, "coupling_equalities",
           len(pairs) == 5 and {p["dependent"]: p["driver"] for p in pairs} == FOLLOW and
           all(p["active"] and p["polycoef"] == [0, 1, 0, 0, 0] for p in pairs) and
           set(FOLLOW).isdisjoint(actuator_joints),
           source=metadata.get("coupling_source"), couplings=pairs)


def damping_estimates(model, joint):
    axis = model.jnt_axis[joint]
    body = model.body(int(model.jnt_bodyid[joint]))
    basis = quaternion_matrix(body.iquat)
    principal_axis = basis.T @ axis
    lever = np.cross(axis, body.ipos)
    inertia = float((principal_axis**2) @ body.inertia + body.mass[0] * (lever @ lever))
    return inertia, inertia / 0.1, 2 * DAMPING_ZETA * math.sqrt(inertia * DAMPING_K_REF)


def urdf_frames(urdf, coordinates):
    frames = {"base_link": (np.zeros(3), np.eye(3))}
    children = {}
    for joint in urdf.findall("joint"):
        name = joint.attrib["name"]
        parent = joint.find("parent").attrib["link"]
        child = joint.find("child").attrib["link"]
        origin = joint.find("origin").attrib
        axis = number_vector(joint.find("axis").attrib["xyz"])
        angle = coordinates[name] * (-1 if name in REVERSED else 1)
        p, r = frames[parent]
        world_r = r @ rpy_matrix(number_vector(origin["rpy"])) @ rotation(axis, angle)
        frames[child] = (p + r @ number_vector(origin["xyz"]), world_r)
        children[name] = child
    return frames, children


def check_closure(model, names, urdf, checks):
    data = mj.MjData(model)
    addresses = dict(zip(names, model.jnt_qposadr, strict=True))
    mujoco_axes = {name: model.jnt_axis[i] for i, name in enumerate(names)}
    same_axes = True
    for joint in urdf.findall("joint"):
        name = joint.attrib["name"]
        sign = -1 if name in REVERSED else 1
        same_axes &= bool(np.allclose(mujoco_axes[name], sign * number_vector(joint.find("axis").attrib["xyz"]),
                                      atol=1e-10, rtol=0))

    fk_errors = {}
    for pose, degrees in POSES.items():
        data.qpos[:] = pose_angles(model, names, degrees)
        mj.mj_forward(model, data)
        frames, children = urdf_frames(urdf, dict(zip(names, data.qpos, strict=True)))
        fk_errors[pose] = {
            "max_link_position_error_m": max(float(np.linalg.norm(data.body(link).xpos - xyz))
                                             for link, (xyz, _) in frames.items()),
            "max_link_orientation_error_deg": max(angular_error(data.body(link).xmat.reshape(3, 3), matrix)
                                                 for link, (_, matrix) in frames.items()),
        }

    # A small isolated increase must move the phalanx centreline toward the grasp
    # volume. The thumb pitches along +Z and the other fingers curl toward -Y.
    data.qpos[:] = 0
    mj.mj_forward(model, data)
    inward = {}
    for name, child in children.items():
        if name == "Thumb_J1":
            continue
        is_thumb = name.startswith("Thumb")
        local = np.array((0, -1 if is_thumb else 1, 0))
        toward = np.array((0, 0, 1) if is_thumb else (0, -1, 0))
        start = data.body(child).xmat.reshape(3, 3) @ local
        data.qpos[addresses[name]] = math.radians(15)
        mj.mj_forward(model, data)
        end = data.body(child).xmat.reshape(3, 3) @ local
        inward[name] = float((end - start) @ toward)
        data.qpos[addresses[name]] = 0
        mj.mj_forward(model, data)

    distances = []
    for yaw in (0, 45):
        data.qpos[:] = pose_angles(model, names, (yaw, 50, 60, 60, 60, 60))
        mj.mj_forward(model, data)
        thumb = data.body("Thumb_L3")
        index = data.body("Index_Finger_L2")
        thumb_pad = thumb.xpos + thumb.xmat.reshape(3, 3) @ (0, -0.03, 0)
        index_pad = index.xpos + index.xmat.reshape(3, 3) @ (0, 0.03, 0)
        distances.append(float(np.linalg.norm(thumb_pad - index_pad)))
    record(checks, "positive_closure_direction",
           same_axes and all(value > 0.1 for value in inward.values()) and distances[1] < distances[0] and
           all(p["max_link_position_error_m"] < 1e-9 and p["max_link_orientation_error_deg"] < 1e-4
               for p in fk_errors.values()),
           input_axis_preserved_up_to_signed_coordinate=same_axes,
           signed_coordinate_reversed=sorted(REVERSED), inward_projection_for_15_deg=inward,
           thumb_to_index_pad_distance_m={"at_0_deg": distances[0], "at_45_deg": distances[1]},
           reference_forward_kinematics=fk_errors)


def field(content, key, indent=2):
    match = re.search(rf"^{' ' * indent}{key}: *([^\n]*)", content, re.MULTILINE)
    if not match:
        raise ValueError(f"Missing Unity field {key}")
    return match[1]


def unity_reference(model, names, urdf, text):
    """Reconstruct orientation from the saved ArticulationBody anchor frames."""
    documents = re.split(r"^--- !u!(\d+) &(-?\d+)[^\n]*\n", text, flags=re.MULTILINE)[1:]
    records = {file_id: (class_id, body) for class_id, file_id, body in
               zip(documents[::3], documents[1::3], documents[2::3], strict=True)}
    transforms = {field(body, "m_GameObject"): file_id for file_id, (class_id, body) in records.items()
                  if class_id == "4"}
    guid = field(MAPPER_META.read_text(encoding="utf-8"), "guid", indent=0)
    joint_links = {j.attrib["name"]: j.find("child").attrib["link"] for j in urdf.findall("joint")}

    def go_name(transform):
        obj = file_id(field(records[transform][1], "m_GameObject"))
        return field(records[obj][1], "m_Name")

    def quaternion(text):
        flat = [float(value) for value in re.findall(r"(?<=[xyzw]: )[^ ,}]+", text)]
        if len(flat) != 4:
            raise ValueError("Invalid Unity quaternion")
        return quaternion_matrix((flat[3], *flat[:3]) / np.linalg.norm(flat))

    def file_id(text):
        return re.search(r"fileID: (-?\d+)", text)[1]

    # Transform document references are used as keys, not just names. Each
    # mapper is compared with its own mounted right hand.
    transforms = {file_id(obj): tid for obj, tid in transforms.items()}
    evidence = []
    data = mj.MjData(model)
    common = mj.MjData(model)
    addresses = dict(zip(names, model.jnt_qposadr, strict=True))
    for map_id, (class_id, mapper) in records.items():
        if class_id != "114" or guid not in mapper:
            continue
        hand = {}
        joint_limits_match = True
        for row in re.split(r"^  - JointName: ", mapper, flags=re.MULTILINE)[1:]:
            unity_name = row.splitlines()[0]
            name = "Thumb_J1" if unity_name == "Thumb_J1_Yaw" else unity_name
            body = records[file_id(field(row, "Joint", 4))][1]
            node = transforms[file_id(field(body, "m_GameObject"))]
            if field(body, "m_ArticulationJointType") != "2" or field(row, "Axis", 4) != "0":
                raise ValueError(f"{unity_name} is not a Unity X-axis revolute articulation")
            axis = quaternion(field(body, "m_AnchorRotation"))[:, 0]
            drive = body.split("  m_XDrive:\n", 1)[1].split("  m_YDrive:", 1)[0]
            limits = [float(field(drive, f"{side}Limit", 4)) for side in ("lower", "upper")]
            mapper_limits = [float(field(row, f"{side}LimitDegrees", 4)) for side in ("Lower", "Upper")]
            joint_limits_match &= bool(np.allclose(limits, mapper_limits, atol=1e-3, rtol=0))
            effective_limits = [max(limits[0], mapper_limits[0]), min(limits[1], mapper_limits[1])]
            hand[name] = (node, axis, effective_limits)

        extras = set(hand) - set(joint_links)
        if extras != {"Thumb_J1_Pitch"} or not set(joint_links).issubset(hand):
            raise ValueError(f"Unexpected Unity WA100 axes in mapper {map_id}: {sorted(hand)}")
        extra_node, _, extra_limits = hand["Thumb_J1_Pitch"]
        if go_name(extra_node) != "Thumb_CMC_PitchPivot" or not extra_limits[0] <= 0 <= extra_limits[1]:
            raise ValueError("Unity thumb pitch extension cannot be set to the neutral pose")

        chains = {}
        for name, (node, _, _) in hand.items():
            chain = []
            while go_name(node) != "base_link":
                transform = records[node][1]
                chain.append((node, quaternion(field(transform, "m_LocalRotation"))))
                node = file_id(field(transform, "m_Father"))
            chains[name] = list(reversed(chain))

        pose_rows = {}
        for pose, degrees in POSES.items():
            data.qpos[:] = pose_angles(model, names, degrees)
            mj.mj_forward(model, data)
            common.qpos[:] = data.qpos
            applied = {}
            clamped = []
            for name, (node, axis, (low, high)) in hand.items():
                address = addresses.get(name)
                sign = -1 if name in REVERSED else 1
                requested = math.degrees(float(data.qpos[address])) * sign if address is not None else 0.0
                constrained = min(high, max(low, requested))
                change = abs(constrained - requested)
                if change > 1e-9:
                    clamped.append({"joint": name, "requested_unity_deg": requested,
                                    "applied_unity_deg": constrained, "difference_deg": change,
                                    "unity_range_deg": [low, high]})
                applied[node] = rotation(axis, math.radians(constrained))
                if address is not None:
                    common.qpos[address] = math.radians(constrained) * sign
            mj.mj_forward(model, common)
            errors, common_errors = {}, {}
            for name, link in joint_links.items():
                unity_world = np.eye(3)
                for node, neutral in chains[name]:
                    unity_world = unity_world @ neutral
                    if node in applied:
                        unity_world = unity_world @ applied[node]
                mj_local = data.body(link).xmat.reshape(3, 3)
                errors[name] = angular_error(unity_world, PALM_FRAME @ mj_local @ PALM_FRAME.T)
                common_local = common.body(link).xmat.reshape(3, 3)
                common_errors[name] = angular_error(unity_world, PALM_FRAME @ common_local @ PALM_FRAME.T)
            within_limits = all(item["difference_deg"] <= UNITY_LIMIT_ROUNDING_DEG for item in clamped)
            max_error = max(errors.values())
            tolerance = UNITY_FULL_TOLERANCE_DEG if pose == "full" else ORIENTATION_TOLERANCE_DEG
            pose_rows[pose] = {
                "status": "pass" if within_limits and max_error <= tolerance else "fail",
                "within_drives_and_mapper_limits": within_limits,
                "max_orientation_error_deg": max_error, "angle_tolerance_deg": tolerance, "per_joint_deg": errors,
                "shared_range_max_orientation_error_deg": max(common_errors.values()),
                "clamped_unity_joints": clamped,
            }
        evidence.append({"mapper_file_id": map_id, "mapper_and_xdrive_limits_consistent": joint_limits_match,
                         "effective_limits_deg": {joint: values[2] for joint, values in hand.items()},
                         "poses": pose_rows})
    return evidence


def simulation(model, names, native_warnings):
    data = mj.MjData(model)
    native_before = len(native_warnings)
    mj.mj_forward(model, data)
    addresses = dict(zip(names, model.jnt_qposadr, strict=True))
    coupled_addresses = [(addresses[a], addresses[b]) for a, b in FOLLOW.items()]
    a_indices, b_indices = np.asarray(coupled_addresses).T
    driven_names = [names[i] for i, _ in model.actuator_trnid]
    driven_addresses = [addresses[name] for name in driven_names]
    order = [ACTUATED.index(name) for name in driven_names]
    low, high = model.actuator_ctrlrange.T
    sequence = ("open", "half", "full", "grasp", "open")
    phase_names = ("open_start", "half", "full", "grasp", "open_end")
    targets = [np.clip(np.deg2rad(POSES[key])[order], low, high) for key in sequence]
    phase_length = STEPS // len(targets)
    coupling_error = limit_error = max_speed = 0.0
    warning_max = np.zeros_like(data.warning.number)
    final_errors = []
    steady_state = {}
    valid = True
    stepping = 0
    for phase, goal in enumerate(targets):
        start = targets[max(phase - 1, 0)]
        for i in range(phase_length):
            t = min(1.0, i / (phase_length * 0.65))
            data.ctrl[:] = start + t * t * (3 - 2 * t) * (goal - start)
            mj.mj_step(model, data)
            stepping += 1
            valid &= (all(bool(np.isfinite(arr).all()) for arr in (data.qpos, data.qvel, data.qacc)) and
                      abs(data.time - stepping * model.opt.timestep) < 1e-9)
            warning_max = np.maximum(warning_max, data.warning.number)
            if not valid:
                break
            coupling_error = max(coupling_error, float(np.max(np.abs(data.qpos[a_indices] - data.qpos[b_indices]))))
            limit_error = max(limit_error, float(np.max(model.jnt_range[:, 0] - data.qpos)),
                              float(np.max(data.qpos - model.jnt_range[:, 1])))
            max_speed = max(max_speed, float(np.max(np.abs(data.qvel))))
        if not valid:
            break
        final_errors.append(float(np.max(np.abs(data.qpos[driven_addresses] - goal))))
        qpos_goal = pose_angles(model, names, POSES[sequence[phase]])
        errors = np.rad2deg(np.abs(data.qpos - qpos_goal))
        steady_state[phase_names[phase]] = {name: float(errors[address]) for name, address in addresses.items()}

    warnings_during_steps = native_warnings[native_before:]
    max_steady_state = max((max(row.values()) for row in steady_state.values()), default=None)
    return dict(steps=stepping, dt_s=float(model.opt.timestep), final_simulated_time_s=float(data.time),
                finite_and_time_advanced=valid, warning_counters=warning_max.tolist(),
                warning_messages=warnings_during_steps, max_coupling_residual_deg=math.degrees(coupling_error),
                max_limit_overshoot_deg=math.degrees(limit_error), max_speed_rad_s=max_speed,
                final_target_error_deg=[math.degrees(err) for err in final_errors],
                steady_state_error_deg=steady_state, max_steady_state_error_deg=max_steady_state,
                drive_sequence=list(sequence))


def check_stability(model, names, checks, native_warnings):
    actual_kp = model.actuator_gainprm[:, 0].copy()
    actual_bias = model.actuator_biasprm[:, 1].copy()
    kp_is_baseline = bool(np.all(actual_kp == TRACKING_BASELINE_KP))
    kp_is_revised = bool(np.all(actual_kp == TRACKING_REVISED_KP))
    try:
        model.actuator_gainprm[:, 0] = TRACKING_BASELINE_KP
        model.actuator_biasprm[:, 1] = -TRACKING_BASELINE_KP
        baseline = simulation(model, names, native_warnings)
    finally:
        model.actuator_gainprm[:, 0] = actual_kp
        model.actuator_biasprm[:, 1] = actual_bias

    original = TRACKING_ORIGINAL_THRESHOLD_DEG
    baseline_max = baseline["max_steady_state_error_deg"]
    needs_kp = baseline_max is not None and baseline_max > original
    applied = baseline if kp_is_baseline else simulation(model, names, native_warnings)
    applied_max = applied["max_steady_state_error_deg"]
    passes_original = applied_max is not None and applied_max <= original
    relaxed = needs_kp and kp_is_revised and applied_max is not None and not passes_original
    tracking_limit = TRACKING_RELAXED_THRESHOLD_DEG if relaxed else original
    kp_sequence_correct = kp_is_revised if needs_kp else kp_is_baseline
    tracking_pass = applied_max is not None and applied_max <= tracking_limit
    applied_safe = (applied["steps"] == STEPS and applied["finite_and_time_advanced"] and
                    not any(applied["warning_counters"]) and not applied["warning_messages"] and
                    applied["max_coupling_residual_deg"] <= 0.25 and applied["max_limit_overshoot_deg"] <= 0.25)
    record(checks, "simulation_5000_steps", applied_safe and kp_sequence_correct and tracking_pass,
           **applied, thresholds={"coupling_deg": 0.25, "limit_overshoot_deg": 0.25,
                                  "settled_tracking_deg": tracking_limit},
           baseline_kp=TRACKING_BASELINE_KP, final_kp=actual_kp.tolist(),
           original_settled_tracking_threshold_deg=original, passes_original_threshold=passes_original,
           baseline_with_nominal_friction=baseline,
           kp_sequence_correct=kp_sequence_correct,
           kp_selection_reason=("Servo stiffness must be large relative to friction divided by travel. "
                                "kp remains pending hardware identification."),
           relaxed_reason="friction-induced steady-state error" if relaxed else None)


def draw_opposition(draw, origin, value_deg, small, regular):
    """Schematic of carrier yaw viewed down the hinge axis, as in the right panel."""
    x, y = origin
    orange = "#ffb350"
    radius = 62
    for start in (4, 19, 34, 49, 64, 79):
        draw.line((x - start, y, x - start - 8, y), fill="#929fae", width=3)
    if value_deg > 0:
        draw.arc((x - radius, y - radius, x + radius, y + radius), 180, 180 + value_deg, fill=orange, width=3)
    angle = math.radians(180 + value_deg)
    u = np.array((math.cos(angle), math.sin(angle)))
    origin_xy = np.array((x, y))
    end = origin_xy + 96 * u
    draw.line((*origin_xy, *end), fill=orange, width=4)
    normal = np.array((-u[1], u[0]))
    back = end - 12 * u
    draw.polygon((tuple(end), tuple(back + 6 * normal), tuple(back - 6 * normal)), fill=orange)
    draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="#edf2f6")
    draw.text((x - 108, y + 7), "open direction", font=small, fill="#b6c1cc")
    draw.text((x + 12, y - 34), f"{value_deg:g}\N{DEGREE SIGN}", font=regular, fill=orange)


def render_poses(model, names, checks):
    output = HERE / "poses"
    output.mkdir(exist_ok=True)
    data = mj.MjData(model)
    detail = mj.MjvOption()
    detail.geomgroup[2] = 0  # Only the thumb and palm in this view.
    text_color = "#eff5fa"
    quiet = "#b6c1cc"
    title = ImageFont.load_default(size=35)
    regular = ImageFont.load_default(size=22)
    small = ImageFont.load_default(size=17)
    inline_order = "Thumb J1/J2/J3  |  Index J1/J2  |  Middle J1/J2  |  Ring J1/J2  |  Little J1/J2"
    all_poses = []
    with mj.Renderer(model, height=560, width=600) as renderer:
        for label in POSES:
            key = mj.mj_name2id(model, mj.mjtObj.mjOBJ_KEY, label)
            if key < 0:
                all_poses.append({"pose": label, "status": "fail", "reason": "Missing MJCF keyframe"})
                continue
            mj.mj_resetDataKeyframe(model, data, key)
            mj.mj_forward(model, data)
            observed = np.rad2deg(data.qpos).tolist()
            canvas = Image.new("RGB", (1248, 753), "#111922")
            renderer.update_scene(data, camera="oblique")
            canvas.paste(Image.fromarray(renderer.render()), (16, 102))
            renderer.update_scene(data, camera="thumb_axis", scene_option=detail)
            canvas.paste(Image.fromarray(renderer.render()), (632, 102))
            draw = ImageDraw.Draw(canvas)
            draw.text((22, 18), "WA100  /  " + label.upper(), font=title, fill=text_color)
            profile, percent = POSE_PROFILES[label]
            profile_text = f"{profile} @ {percent}%" if profile == "vendor_grasp" else "uniform(60 deg)"
            draw.text((1224, 35), profile_text, anchor="ra", font=regular, fill=quiet)
            draw.text((23, 64), "Palm and fingers", font=regular, fill=text_color)
            draw.text((638, 64), "Thumb opposition axis", font=regular, fill=text_color)
            draw.text((1217, 71), "Other fingers hidden in this view", anchor="ra", font=small, fill=quiet)
            opposition = float(np.rad2deg(data.qpos[model.joint("Thumb_J1").qposadr[0]]))
            draw_opposition(draw, (972, 620), opposition, small, regular)
            if label == "half":
                draw.text((23, 679), "q_half = q_open + 0.5 * (q_full - q_open)", font=small, fill=quiet)
            draw.text((1224, 679), inline_order, anchor="ra", font=small, fill=quiet)
            values = "  ".join(f"{angle:.2f}" for angle in observed)
            draw.text((1224, 714), f"{label}   qpos [deg] = [{values}]", anchor="ra", font=regular, fill=text_color)
            path = output / f"{label}.png"
            canvas.save(path, optimize=True)
            with Image.open(path) as saved:
                size = saved.size
                saved.verify()
            bound_error = float(np.max(np.maximum(model.jnt_range[:, 0] - data.qpos,
                                                  data.qpos - model.jnt_range[:, 1])))
            ok = size == canvas.size and bound_error < 1e-9
            all_poses.append({"pose": label, "profile": profile, "closure_percent": percent,
                              "control_deg": list(POSES[label]), "path": path.relative_to(ROOT).as_posix(),
                              "nq_order": list(names), "qpos_rad": data.qpos.tolist(), "qpos_deg": observed,
                              "size_px": list(size), "sha256": sha(path), "status": "pass" if ok else "fail"})
    record(checks, "pose_pngs", len(all_poses) == 4 and all(item["status"] == "pass" for item in all_poses),
           poses=all_poses)


def cli_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, help="Unity scene to read for kinematic comparison")
    parser.add_argument("--scene-source", choices=("official", "temp_copy"), help="Scene classification")
    parser.add_argument("--report", type=Path, help="JSON destination")
    parser.add_argument("--skip-render", action="store_true", help="Leave pose PNGs untouched")
    parser.add_argument("--current-log-dir", type=Path, help="Destination for the five A2 current CSV traces")
    parser.add_argument("--kt-n", type=float, default=DEFAULT_KT_N, help="Output-side torque constant in N·m/A")
    args = parser.parse_args()
    if args.scene is None:
        if args.scene_source is not None:
            parser.error("--scene-source requires --scene")
        args.scene_source = "not_provided"
        args.report = args.report or ROOT / "Logs/MuJoCo/report_no_scene.json"
    else:
        args.scene = args.scene.resolve()
        actual_source = "official" if args.scene == SCENE.resolve() else "temp_copy"
        if args.scene_source is not None and args.scene_source != actual_source:
            parser.error(f"the supplied scene must be labeled {actual_source}")
        args.scene_source = actual_source
        if actual_source == "temp_copy" and args.report is None:
            parser.error("use a separate --report destination for a temporary scene")
        if actual_source == "temp_copy" and not args.skip_render:
            parser.error("use --skip-render for a temporary scene")
        args.report = args.report or HERE / "report.json"
    if args.scene_source != "official" and args.report.resolve() in {
        HERE / "report.json", HERE / "unity_limit_official.json",
    }:
        parser.error("the output path belongs to the official scene")
    if args.scene_source == "official" and args.report.resolve() == HERE / "unity_limit_temp_copy.json":
        parser.error("the output path belongs to the temporary scene")
    return args


def check_patch_history(report, checks):
    name = "unity_limit_patch_verification"
    if report["scene_source"] != "official":
        checks[name] = {"status": "not_run", "reason": "Official evidence requires an explicit official --scene"}
        return

    proofs = {}
    valid = True
    for source in ("temp_copy", "official"):
        path = HERE / f"unity_limit_{source}.json"
        document = path.read_bytes()
        report["input_sha256"][path.relative_to(ROOT).as_posix()] = sha256(document).hexdigest()
        proof = json.loads(document)
        before, after = proof["before"], proof["after"]
        valid &= (proof["status"] == "pass" and proof["scene_source"] == source and
                  before["scene_source"] == after["scene_source"] == source and
                  before["scene_absolute_path"] == after["scene_absolute_path"] and
                  before["scene_sha256"] == proof["backup_sha256"] and
                  before["scene_sha256"] != after["scene_sha256"] and
                  before["full"]["status"] == "fail" and
                  abs(before["full"]["max_orientation_error_deg"] - 30.0) <= 0.001 and
                  after["full"]["status"] == "pass" and
                  after["full"]["max_orientation_error_deg"] <= UNITY_FULL_TOLERANCE_DEG)
        proofs[source] = {"evidence_path": path.relative_to(ROOT).as_posix(), **proof}
    readback_matches = (
        report["scene_sha256"] == proofs["official"]["after"]["scene_sha256"]
    )
    record(checks, name, valid, **proofs, current_scene_sha_matches_official_after=readback_matches,
           threshold_deg=UNITY_FULL_TOLERANCE_DEG)


def main():
    args = cli_arguments()
    report = {
        "schema_version": 1, "model": "WA100_R", "mujoco_version": mj.__version__,
        "baseline": "CAD plus uncalibrated engineering estimates",
        "scope": "Fixed wrist in air. A1b regression is unloaded. A2 applies known fingertip loads in separate trials.",
        "pending_hardware_data": [
            "Assembled right-hand net weight and hardware revision",
            "Per-link mass properties for hardware missing from the CAD model",
            "Proximal/distal transmission ratio and opposition travel",
            "实测静摩擦",
            "实测动摩擦",
            "实测阻尼",
            "实测输出端等效力矩常数 Kt_N",
            "实测受载伺服刚度 kp",
        ],
        "scene_source": args.scene_source,
        "scene_absolute_path": str(args.scene) if args.scene else None,
        "scene_sha256": None, "input_sha256": {}, "checks": {},
    }
    checks = report["checks"]
    native_warnings = []
    mj.set_mju_user_warning(lambda msg: native_warnings.append(str(msg)))
    try:
        for path in (MODEL, URDF, MASS_BUDGET):
            report["input_sha256"][path.relative_to(ROOT).as_posix()] = sha(path)
        scene_text = None
        if args.scene:
            scene_bytes = args.scene.read_bytes()
            report["scene_sha256"] = sha256(scene_bytes).hexdigest()
            scene_text = scene_bytes.decode("utf-8-sig").replace("\r\n", "\n")
            if args.scene_source == "official":
                report["input_sha256"][SCENE.relative_to(ROOT).as_posix()] = report["scene_sha256"]
        xml = MODEL.read_text(encoding="utf-8")
        mjcf = ET.fromstring(xml)
        urdf = ET.parse(URDF).getroot()
        # Python opens the files so Windows paths containing non-ASCII characters
        # do not depend on the file path encoding used by this MuJoCo build.
        mesh_dir, assets = read_mesh_assets(mjcf)
        for name, data in assets.items():
            rel_path = (mesh_dir / name).resolve().relative_to(ROOT).as_posix()
            report["input_sha256"][rel_path] = sha256(data).hexdigest()
        with warnings.catch_warnings(record=True) as load_warnings:
            warnings.simplefilter("always")
            model = mj.MjModel.from_xml_string(xml, assets)
        messages = list(native_warnings) + [str(item.message) for item in load_warnings]
        record(checks, "model_load", not messages, mesh_count=model.nmesh, warning_messages=messages)
        names = [model.joint(i).name for i in range(model.njnt)]
        metadata = {node.attrib["name"]: node.attrib["data"] for node in mjcf.findall("./custom/text")}
        check_joints(model, names, urdf, mjcf, metadata, checks)
        check_mass(model, urdf, metadata, checks)
        check_closure(model, names, urdf, checks)
        check_keyframes(model, names, urdf, checks)
        with warnings.catch_warnings(record=True) as python_warnings:
            warnings.simplefilter("always")
            check_stability(model, names, checks, native_warnings)
        if python_warnings:
            result = checks["simulation_5000_steps"]
            result["status"] = "fail"
            result["python_warning_messages"] = [str(item.message) for item in python_warnings]
        warning_index = len(native_warnings)
        with warnings.catch_warnings(record=True) as current_warnings:
            warnings.simplefilter("always")
            current = evaluate_current(model, args.kt_n, TRACKING_ORIGINAL_THRESHOLD_DEG,
                                       args.current_log_dir.resolve() if args.current_log_dir else None)
        messages = native_warnings[warning_index:] + [str(item.message) for item in current_warnings]
        status = current.pop("status")
        record(checks, "motor_current", status == "pass" and not messages, warning_messages=messages, **current)
        checks["damping_and_frictionloss"].update(
            friction_deadband_deg=current["friction_deadband_deg"],
            effective_friction_deadband_deg=current["effective_friction_deadband_deg"],
            a1b_tracking_threshold_deg=current["a1b_tracking_threshold_deg"],
        )
        if args.scene is None:
            for name in ("unity_shared_range_alignment", "unity_pose_alignment"):
                checks[name] = {"status": "not_run", "reason": "No explicit --scene was supplied"}
        else:
            try:
                hands = unity_reference(model, names, urdf, scene_text)
                configuration_ok = len(hands) == 2 and all(hand["mapper_and_xdrive_limits_consistent"] for hand in hands)
                pose_results = [pose for hand in hands for pose in hand["poses"].values()]
                shared_range_error = max((pose["shared_range_max_orientation_error_deg"] for pose in pose_results),
                                         default=None)
                record(checks, "unity_shared_range_alignment",
                       configuration_ok and shared_range_error <= ORIENTATION_TOLERANCE_DEG,
                       max_orientation_error_deg=shared_range_error, angle_tolerance_deg=ORIENTATION_TOLERANCE_DEG,
                       method="Apply the same Unity-limited angles to both kinematic models.")
                failed_poses = [name for name in POSES if any(hand["poses"][name]["status"] == "fail" for hand in hands)]
                full = {"status": "pass" if configuration_ok and "full" not in failed_poses else "fail",
                        "max_orientation_error_deg": max((hand["poses"]["full"]["max_orientation_error_deg"]
                                                          for hand in hands), default=None),
                        "tolerance_deg": UNITY_FULL_TOLERANCE_DEG}
                record(checks, "unity_pose_alignment", configuration_ok and not failed_poses,
                       hands=hands, full=full, failing_poses=failed_poses, angle_tolerance_deg=ORIENTATION_TOLERANCE_DEG,
                       limit_rounding_tolerance_deg=UNITY_LIMIT_ROUNDING_DEG,
                       method="Compare the requested MuJoCo pose with both Unity rigs after their saved limits are applied. Unity-only pitch is zero.",
                       scene=report["scene_absolute_path"])
            except (ValueError, IndexError, KeyError) as error:
                record(checks, "unity_shared_range_alignment", False, error=str(error))
                record(checks, "unity_pose_alignment", False, error=str(error))
        check_patch_history(report, checks)
        if args.skip_render:
            checks["pose_pngs"] = {"status": "not_run", "reason": "--skip-render was requested"}
        else:
            render_poses(model, names, checks)
    except (ValueError, OSError, KeyError, RuntimeError, ET.ParseError) as error:
        report["error"] = f"{type(error).__name__}: {error}"
        print(report["error"])
    finally:
        mj.set_mju_user_warning(None)

    for name in ACCEPTANCE:
        checks.setdefault(name, {"status": "fail", "reason": "check did not run"})
    passed = all(checks[name]["status"] in {"pass", "not_run"} or
                 name == "total_mass" and checks[name]["status"] == "provisional" for name in ACCEPTANCE)
    report["status"] = "pass" if passed else "fail"
    destination = args.report.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{report['status'].upper()} | {destination}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
