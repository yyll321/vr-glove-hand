"""Align the flexible pad surfaces in a loaded pilot and verify contact on unused starts."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

import mujoco as mj
import numpy as np

import u4_trials as u4
from underwater import PADS
from u7_scene import (
    ABS_CUBE, CELL_RADIUS_M, FINGERS, LAYER_THICKNESS_M, SOFT_PLAN, SUPPORT_RADIUS_M,
    build_soft_layer, commands_for, digest, indentation_bench, rigid_bundle,
)
from u7_trials import LIFT_M, OUTPUT, measure_trial, validate_scan


PILOT_OFFSETS = (
    (0.0, 0.0, 0.0),
    (0.00060, 0.00055, 1.2),
    (0.00060, -0.00055, -1.2),
    (-0.00060, 0.00055, -1.2),
    (-0.00060, -0.00055, 1.2),
)
DEFAULT_SETTINGS = {"ring_m": 0.0069, "phase_deg": 0.0, "timeconst_s": 0.022, "front_delta_m": 0.0}
ALIGN_SHIFT_LIMIT_M = 0.006
REFERENCE_COMPRESSION_M = 0.00025


def align_to_loaded_faces(settings, preshape, level, *, template_bundle=None, block_index=0, fingers=FINGERS,
                          environment="water", shift_limit_m=ALIGN_SHIFT_LIMIT_M,
                          compression_m=REFERENCE_COMPRESSION_M, reference_offset=PILOT_OFFSETS[0]):
    bundle = rigid_bundle("B", ABS_CUBE.name) if template_bundle is None else template_bundle
    world, hand, blocks = bundle
    original, _ = u4.run_trial((environment, block_index, 1, reference_offset), model_bundle=bundle, finger_count=len(fingers),
                               grip_degrees=level["command_deg"], preshape_degrees=preshape, lift_m=LIFT_M)
    model = world.model
    data = mj.MjData(model)
    snapshot = original["hold_snapshot"]
    data.qpos[:] = snapshot[:model.nq]
    data.qvel[:] = snapshot[model.nq:model.nq+model.nv]
    data.ctrl[:] = snapshot[model.nq+model.nv:model.nq+model.nv+model.nu]
    with u4.fluid_forces(world, hand + blocks):
        mj.mj_forward(model, data)
    block = world.blocks[block_index]
    cube = data.body(block.name)
    rotation = cube.xmat.reshape(3, 3)
    cube_geom = world.block_ids[block_index]
    mounts = {}
    wrench = np.empty(6)
    for finger in fingers:
        original_geom = model.geom(f"pad_{finger}").id
        original_center = data.geom_xpos[original_geom]
        offset = original_center - cube.xpos
        face = offset
        largest_force = 0.0
        for i, contact in enumerate(data.contact):
            if set(contact.geom) != {original_geom, cube_geom}:
                continue
            mj.mj_contactForce(model, data, i, wrench)
            if wrench[0] > largest_force:
                largest_force = float(wrench[0])
                face = contact.frame[:3].copy() * (1 if contact.geom[0] == cube_geom else -1)
        axis = int(np.argmax(np.abs(rotation.T @ face)))
        sign = float(np.sign((rotation.T @ face)[axis]))
        half = block.side_m / 2
        clearance = half - settings["ring_m"] - CELL_RADIUS_M - 0.0002
        target = np.clip(rotation.T @ offset, -clearance, clearance)
        target[axis] = sign * (half + CELL_RADIUS_M - compression_m)
        change = rotation @ target - offset
        distance = np.linalg.norm(change)
        if distance > shift_limit_m:
            change *= shift_limit_m / distance
        parent = data.body(PADS[finger][0])
        local_from_world = parent.xmat.reshape(3, 3).T
        quat = np.empty(4)
        mj.mju_quatZ2Vec(quat, local_from_world @ (-sign * rotation[:, axis]))
        mounts[finger] = {
            "pos_m": (local_from_world @ (original_center + change - parent.xpos)).tolist(),
            "quat_wxyz": quat.tolist(), "shift_from_rigid_m": float(np.linalg.norm(change)),
            "reference_force_n": largest_force, "cube_face_axis": axis, "cube_face_sign": sign,
        }
    return mounts


def pilot(job):
    settings, preshape, level, offset = job
    bundle = build_soft_layer(settings)
    row, _, _, _ = measure_trial("soft", ABS_CUBE.name, "water", 1, offset, level, preshape, bundle)
    return {
        "level": level["level"], "offset": offset, "kinematic_success": row["success"],
        "points_qualified": row["points_qualified"],
        "median_spatial_points": [row[f"hold_{finger}_points_median"] for finger in FINGERS],
        "median_contact_cells": [row[f"hold_{finger}_cells_median"] for finger in FINGERS],
        "all_fingers_three_points_fraction": row["hold_all_three_points_fraction"],
        "max_hold_layer_compression_mm": 1000 * row["hold_layer_compression_m"],
        "max_hold_relative_slip_mm": 1000 * row["max_hold_motion_relative_to_wrist_m"],
        "minimum_hold_rise_mm": 1000 * row["minimum_hold_rise_m"],
        "max_rotation_deg": row["max_rotation_lift_hold_deg"],
        "preload_n": row["preload_mean_n"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT / "soft_engineering.json")
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 7))
    args = parser.parse_args()
    preshape, levels = commands_for("B", ABS_CUBE.name)
    settings = DEFAULT_SETTINGS | {"mounts": align_to_loaded_faces(DEFAULT_SETTINGS, preshape, levels[3])}
    validate_scan(preshape, levels)
    world, _, _ = build_soft_layer(settings)
    baseline = rigid_bundle("B", ABS_CUBE.name)[0].model
    if not np.array_equal(world.model.body_mass, baseline.body_mass):
        raise ValueError("The equivalent compliant layer changed the archived mass distribution")
    coupon = indentation_bench(settings)
    tested_levels = (1, 4, 5, 8)
    jobs = [(settings, preshape, levels[level-1], offset) for level in tested_levels for offset in PILOT_OFFSETS]
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        results = []
        for row in executor.map(pilot, jobs):
            results.append(row)
            print(f"L{row['level']} success={row['kinematic_success']} points={row['median_spatial_points']} "
                  f"compression={row['max_hold_layer_compression_mm']:.3f} mm", flush=True)
    qualified = [level for level in tested_levels if all(row["points_qualified"] and row["kinematic_success"]
                 for row in results if row["level"] == level)]
    passed = any(level+1 in qualified for level in qualified) and all(row["pass"] for row in coupon)
    output = {
        "settings": settings, "scene_sha256": digest(world.xml), "preshape_deg": preshape, "levels": levels,
        "layer_thickness_mm": 1000*LAYER_THICKNESS_M, "support_radius_mm": 1000*SUPPORT_RADIUS_M,
        "physical_compliance": "model-equivalent flat layer with probe-calibrated normal deflection",
        "reference_rigid_level": 4, "reference_compression_m": REFERENCE_COMPRESSION_M, "coupon": coupon,
        "engineering_gate": {
            "pass": passed, "qualified_levels": qualified, "starts_per_level": len(PILOT_OFFSETS),
            "records": results,
            "scan_has_low_failure_and_high_success": (
                not all(row["kinematic_success"] for row in results if row["level"] == 1)
                and any(row["kinematic_success"] for row in results if row["level"] == 8)
            ),
        },
    }
    raw = json.dumps(output, indent=2, allow_nan=False) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(raw, encoding="utf-8")
    if args.freeze:
        SOFT_PLAN.write_text(raw, encoding="utf-8")
    if not passed:
        raise SystemExit("Soft pad gate requires two neighboring qualified loaded levels.")
    print("Soft pad gate pass:", qualified)


if __name__ == "__main__":
    main()
