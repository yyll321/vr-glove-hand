"""Repeat the U3b grasp in air and still water using paired starting poses."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
import csv
from dataclasses import dataclass
from functools import cache
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import NormalDist

import mujoco as mj
import numpy as np

from u1_stream import TIMESTEP
from u3_diagnose import CONTACT_N, ROTATION_DEG, angle_deg
from u3_scene import BLOCKS, GRIPS, OUTPUT as U3B_OUTPUT, PARK_Z_M, U3World, build_scene
from underwater import WATER_DENSITY, StillWater, contact_forces, hand_and_displacement


PROTOCOL = Path(__file__).with_name("U4_protocol.md")
OUTPUT = U3B_OUTPUT.parent / "U4"
SEED = 20261130
REPETITIONS = 10
START_TOLERANCE = (0.00075, 0.00075, 1.5)  # X and Y in m, yaw in degrees.
SAMPLE_EVERY = 20
LIFT_TARGET_M = 0.124
RISE_M = 0.120
DRIFT_M = 0.005
HOLD_STEPS = 3300
FINGERS = ("thumb", "index", "middle")
MODES = ("rotated_out", "slipped", "drifted", "stable")
ENVIRONMENTS = ("air", "water")
TRACE_COLUMNS = (
    "environment", "block", "repetition", "phase", "time_s", "x_m", "y_m", "z_m",
    "quat_w", "quat_x", "quat_y", "quat_z", "relative_x_m", "relative_y_m", "relative_z_m", "on_plane",
    *(f"{finger}_normal_n" for finger in FINGERS), *(f"{finger}_points" for finger in FINGERS),
    *(f"{finger}_height_from_com_mm" for finger in FINGERS),
)
PHASES = (
    ("preshape", (4000, 5000), False, PARK_Z_M),
    ("approach", (4000, 4000), False, 0.0),
    ("grip", (5000, 4000), True, 0.0),
    ("lift", (5000, 5000), True, LIFT_TARGET_M),
    ("hold", (HOLD_STEPS, HOLD_STEPS), True, LIFT_TARGET_M),
    ("lower", (4000, 3700), True, 0.0),
    ("release", (1800, 1400), False, 0.0),
    ("retreat", (2900, 2600), False, PARK_Z_M),
)


@dataclass(frozen=True)
class Sample:
    phase: str
    time_s: float
    position: tuple
    orientation: tuple
    relative_to_wrist: tuple
    on_plane: bool
    normals_n: tuple
    points: tuple
    heights_mm: tuple

    def csv_row(self):
        return (self.phase, self.time_s, *self.position, *self.orientation,
                *self.relative_to_wrist, int(self.on_plane), *self.normals_n, *self.points, *self.heights_mm)


@cache
def experiment_model():
    world = build_scene()
    _, _, hand_pieces = hand_and_displacement()
    return world, hand_pieces, tuple(block.displacement for block in BLOCKS)


def new_world(template):
    return U3World(template.mapping, template.xml, template.model, template.pick_wrist,
                   blocks=template.blocks, pad_groups=template.pad_groups)


@contextmanager
def fluid_forces(world, pieces, *, buoyancy_at_com=False):
    """Enter at mj_step's force callback, after kinematics and before integration."""
    if not pieces:
        yield
        return
    model = world.model
    water = StillWater(model, pieces)
    previous = mj.get_mjcb_control()
    zero_force = np.zeros(3)

    def apply(_, data):
        data.qfrc_applied.fill(0.0)
        water.apply(data)
        if buoyancy_at_com:
            for body, piece, force in zip(water.bodies, pieces, water.buoyancy, strict=True):
                shift = data.xmat[body].reshape(3, 3) @ (model.body_ipos[body] - piece.center_m)
                mj.mj_applyFT(model, data, zero_force, np.cross(shift, force),
                              data.xipos[body], body, data.qfrc_applied)

    mj.set_mjcb_control(apply)
    try:
        yield
    finally:
        mj.set_mjcb_control(previous)


def capture(world, block, phase, finger_count=3):
    state = world.state()
    cube = state["blocks"][block]
    wrist_x, wrist_z = state["wrist_m"]
    position = tuple(cube["pos_m"])
    relative = tuple(a - b for a, b in zip(position, (wrist_x, 0, wrist_z), strict=True))
    return Sample(phase, world.steps * TIMESTEP, position, tuple(cube["quat_wxyz"]), relative,
                  state["on_plane"][block], tuple(state["tip_n"][:finger_count]), tuple(state["point_count"][:finger_count]),
                  tuple(state["point_z_mm"][:finger_count]))


def run_trial(task, *, grip_degrees=None, preshape_degrees=None, model_bundle=None, finger_count=3,
              lift_m=LIFT_TARGET_M, sample_observer=None):
    environment, block, repetition, offset = task
    template, hand, cubes = experiment_model() if model_bundle is None else model_bundle
    world = new_world(template)
    data = world.data
    block_name = world.blocks[block].name
    joint = world.model.joint(block_name + "_free")
    address = joint.qposadr[0]
    data.qpos[address:address + 2] += offset[:2]
    rotation, orientation = np.empty(4), np.empty(4)
    mj.mju_axisAngle2Quat(rotation, np.array((0.0, 0.0, 1.0)), math.radians(offset[2]))
    mj.mju_mulQuat(orientation, rotation, data.qpos[address + 3:address + 7])
    data.qpos[address + 3:address + 7] = orientation

    pre, grip = GRIPS[block]
    if preshape_degrees is not None:
        pre = preshape_degrees
    if grip_degrees is not None:
        grip = grip_degrees
    x, pick = world.pick_wrist[block]
    samples = []

    def record(phase):
        sample = capture(world, block, phase, finger_count)
        samples.append(sample)
        if sample_observer is not None:
            sample_observer(world, sample)

    pieces = hand + cubes if environment == "water" else ()
    with fluid_forces(world, pieces):
        mj.mj_forward(world.model, data)
        for tick in range(1, 1001):
            world.tick(None)
            if tick % SAMPLE_EVERY == 0:
                record("settle")
        for phase, duration, closed, height in PHASES:
            if phase in ("lift", "hold"):
                height = lift_m
            z = height if phase in ("preshape", "retreat") else pick + height
            target = world.clip_command(np.r_[np.deg2rad(grip if closed else pre), x, z])
            for tick in range(1, duration[block] + 1):
                world.tick(target)
                if tick % SAMPLE_EVERY == 0:
                    record(phase)
                if phase == "hold" and tick == HOLD_STEPS // 2:
                    snapshot = np.concatenate((data.qpos, data.qvel, data.ctrl, data.qacc_warmstart)).tolist()

    if np.any(data.warning.number) or not np.isfinite(data.qpos).all() or not np.isfinite(data.qvel).all():
        raise RuntimeError(f"{environment} {block_name} trial {repetition} had a physics warning")
    if world.clamped_packets or abs(data.time - world.steps * TIMESTEP) > 1e-7:
        raise RuntimeError(f"{environment} {block_name} trial {repetition} lost the prescribed trajectory or clock")
    metrics = summarize(samples)
    metrics.update(environment=environment, block=block_name, repetition=repetition,
                   start_xy_mm=[1000 * off for off in offset[:2]], start_yaw_deg=offset[2],
                   physics_steps=world.steps, hold_snapshot=snapshot)
    return metrics, samples


def first_frame(condition):
    indices = np.flatnonzero(condition)
    return int(indices[0]) if indices.size else None


def summarize(samples):
    phases = np.array([sample.phase for sample in samples])
    times = np.array([sample.time_s for sample in samples])
    positions = np.array([sample.position for sample in samples])
    relative = np.array([sample.relative_to_wrist for sample in samples])
    on_plane = np.array([sample.on_plane for sample in samples])
    normals = np.array([sample.normals_n for sample in samples])
    bearing = normals >= CONTACT_N
    three = bearing[:, 0] & (np.count_nonzero(bearing[:, 1:], axis=1) >= 2)
    closing = np.flatnonzero(phases == "grip")
    before_lift = closing[-1]
    moving = (phases == "lift") | (phases == "hold")
    hold = phases == "hold"
    first_hold = first_frame(hold)
    settle = positions[phases == "settle"][-1]
    reference = samples[closing[0]].orientation
    angles = np.array([angle_deg(sample.orientation, reference) for sample in samples])
    rise = positions[:, 2] - positions[before_lift, 2]
    shift_from_grip = relative - relative[before_lift]
    hold_drift = np.linalg.norm(relative[hold] - relative[first_hold], axis=1).max()
    hold_rise = rise[hold].min()
    hold_duration = int(hold.sum()) * SAMPLE_EVERY * TIMESTEP
    grip_ready = bool(three[before_lift])
    loss = first_frame(moving & ~three) if grip_ready else None
    pre_loss_angle = None if loss is None else max(angles[
        (times >= times[loss] - 0.5 - 1e-9) & (times < times[loss])], default=0.0)

    surface_approach = (phases == "approach") | (phases == "grip")
    xy_from_rest = np.linalg.norm(positions[:, :2] - settle[:2], axis=1)
    xy_from_grip = np.linalg.norm(shift_from_grip[:, :2], axis=1)
    raised = first_frame(moving & ~on_plane & (rise > DRIFT_M))
    touchdown = None if raised is None else first_frame(moving & on_plane & (times > times[raised]))
    initial_drift = first_frame(surface_approach & (xy_from_rest > DRIFT_M)) if not grip_ready else None
    hold_problem = hold_drift > DRIFT_M or hold_rise < RISE_M or np.any(on_plane[hold])
    lateral_loss = first_frame(moving & (xy_from_grip > DRIFT_M))
    vertical_loss = first_frame(moving & (shift_from_grip[:, 2] < -DRIFT_M)) if raised is not None else None
    mode, event = "stable", None
    if initial_drift is not None:
        mode, event = "drifted", initial_drift
    elif pre_loss_angle is not None and pre_loss_angle > ROTATION_DEG:
        mode, event = "rotated_out", loss
    elif touchdown is not None:
        mode, event = "slipped", touchdown
    elif vertical_loss is not None and (loss is not None or hold_problem):
        mode, event = "slipped", vertical_loss
    elif lateral_loss is not None and (not grip_ready or loss is not None or hold_problem):
        mode, event = "drifted", lateral_loss

    failures = []
    if not grip_ready:
        failures.append("three_finger_grip_missing")
    if loss is not None:
        failures.append("finger_contact_lost")
    if hold_rise < RISE_M:
        failures.append("height_shortfall")
    if hold_duration < 3.0:
        failures.append("hold_duration_shortfall")
    if np.any(on_plane[hold]):
        failures.append("table_support_during_hold")
    if hold_drift > DRIFT_M:
        failures.append("relative_hold_drift")
    if mode != "stable":
        failures.append(mode)

    return {
        "success": not failures, "failure_reasons": failures, "instability": mode,
        "instability_time_s": None if event is None else times[event],
        "first_contact_loss_s": None if loss is None else times[loss],
        "max_rotation_before_loss_deg": pre_loss_angle,
        "max_rotation_deg": float(angles[closing[0]:].max()),
        "max_rotation_lift_hold_deg": float(angles[moving].max()),
        "minimum_hold_rise_m": float(hold_rise), "peak_rise_m": float(rise[moving].max()),
        "hold_s": hold_duration, "max_hold_motion_relative_to_wrist_m": float(hold_drift),
        "max_xy_approach_and_grip_m": float(xy_from_rest[surface_approach].max()),
        "placed_on_plane": bool(on_plane[-1] and np.all(normals[-1] < CONTACT_N)),
    }


def wilson(successes, trials):
    z = NormalDist().inv_cdf(0.975)
    p = successes / trials
    denominator = 1 + z * z / trials
    center = (p + z * z / (2 * trials)) / denominator
    half_width = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials**2)) / denominator
    return [max(0.0, center - half_width), min(1.0, center + half_width)]


def quartiles(values):
    q1, median, q3 = np.quantile(values, [0.25, 0.50, 0.75], method="linear")
    return {"q1": float(q1), "median": float(median), "q3": float(q3)}


def hold_statistics(samples):
    if not samples:
        return None
    force = np.array([sample.normals_n for sample in samples])
    points = np.array([sample.points for sample in samples])
    return {
        finger: {"mean_n": float(force[:, index].mean()), "min_n": float(force[:, index].min()),
                 "max_n": float(force[:, index].max()), "median_contact_points": float(np.median(points[:, index]))}
        for index, finger in enumerate(FINGERS)
    }


def group_statistics(trials, holds):
    groups = {}
    for environment in ENVIRONMENTS:
        groups[environment] = {}
        for block in BLOCKS:
            group = [trial for trial in trials if trial["environment"] == environment and trial["block"] == block.name]
            n = len(group)
            successes = sum(trial["success"] for trial in group)
            modes = Counter(trial["instability"] for trial in group)
            samples = [sample for trial in group for sample in holds[trial_key(trial)]]
            successful_samples = [sample for trial in group if trial["success"] for sample in holds[trial_key(trial)]]
            groups[environment][block.name] = {
                "n": n, "successes": successes, "success_rate": successes / n, "wilson95": wilson(successes, n),
                "max_rotation_deg": quartiles([trial["max_rotation_deg"] for trial in group]),
                "max_rotation_lift_hold_deg": quartiles([trial["max_rotation_lift_hold_deg"] for trial in group]),
                "normals_n": hold_statistics(samples), "successful_trials_only_normals_n": hold_statistics(successful_samples),
                "hold_samples": len(samples), "failure_modes": {mode: modes[mode] for mode in MODES},
                "placed_on_plane": sum(trial["placed_on_plane"] for trial in group),
            }
    return groups


def trial_key(trial):
    return trial["environment"], trial["block"], trial["repetition"]


def weight_check(template, pieces):
    results = {}
    gravity = -template.model.opt.gravity[2]
    for environment, applied_pieces in (("air", ()), ("water", pieces)):
        world = new_world(template)
        model, data = world.model, world.data
        results[environment] = {}
        with fluid_forces(world, applied_pieces):
            mj.mj_step(model, data, nstep=2000)
            mj.mj_forward(model, data)
            for block, geom, body in zip(world.blocks, world.block_ids, world.block_bodies, strict=True):
                expected_buoyancy = WATER_DENSITY * block.displacement.volume_m3 * gravity if applied_pieces else 0.0
                expected = block.mass_kg * gravity - expected_buoyancy
                measured = sum(float(force[2]) for other, force, _ in contact_forces(model, data, geom)
                               if other == world.floor_id)
                joint = model.joint(block.name + "_free").dofadr[0]
                applied = data.qfrc_applied[joint:joint + 6]
                center_offset = float(np.linalg.norm(block.displacement.center_m - model.body_ipos[body]))
                torque = float(np.linalg.norm(applied[3:]))
                passed = (abs(measured - expected) < 0.02 * expected and center_offset < 1e-9 and torque < 1e-8
                          and abs(applied[2] - expected_buoyancy) < 1e-7 and not np.any(data.warning.number))
                results[environment][block.name] = {
                    "expected_n": expected, "measured_floor_force_n": measured,
                    "estimated_buoyancy_n": expected_buoyancy, "applied_fluid_z_n": float(applied[2]),
                    "buoyancy_center_to_com_m": center_offset, "cube_fluid_torque_nm": torque, "pass": bool(passed),
                }
    return results


def compare(groups):
    air, water = (groups[env] for env in ENVIRONMENTS)
    abs_name, steel = (block.name for block in BLOCKS)
    abs_air, abs_water = air[abs_name], water[abs_name]
    steel_water = water[steel]
    abs_angle_air = abs_air["max_rotation_deg"]["median"]
    abs_angle_water = abs_water["max_rotation_deg"]["median"]
    steel_angle_water = steel_water["max_rotation_deg"]["median"]

    def summed_mean(group, key):
        return sum(group[key][finger]["mean_n"] for finger in FINGERS) if group[key] is not None else None

    changes = {}
    for block in BLOCKS:
        key = block.name
        changes[key] = {"per_finger_wet_minus_air_n": {
            finger: water[key]["normals_n"][finger]["mean_n"] - air[key]["normals_n"][finger]["mean_n"]
            for finger in FINGERS}}
        for label in ("normals_n", "successful_trials_only_normals_n"):
            dry, wet = summed_mean(air[key], label), summed_mean(water[key], label)
            changes[key][label] = {"air_n": dry, "water_n": wet,
                "percent_change": 100 * (wet - dry) / dry if dry and wet is not None else None}
    abs_change = changes[abs_name]["normals_n"]["percent_change"]
    steel_change = changes[steel]["normals_n"]["percent_change"]
    return {
        "abs_water_rotation_lower": abs_angle_water < abs_angle_air,
        "abs_drift_counts": {env: groups[env][abs_name]["failure_modes"]["drifted"] for env in ENVIRONMENTS},
        "steel_water_rotation_above_5_deg": steel_angle_water > ROTATION_DEG,
        "steel_water_rotation_above_abs_water": steel_angle_water > abs_angle_water,
        "steel_water_majority_fingers_median_one_point": sum(
            row["median_contact_points"] == 1 for row in steel_water["normals_n"].values()) >= 2,
        "abs_hold_normal_drop_at_least_10_percent": abs_change is not None and abs_change <= -10,
        "steel_hold_normal_change_within_10_percent": steel_change is not None and abs(steel_change) <= 10,
        "hold_normal_changes": changes,
    }


def matched_state_checks(template, hand, cubes, trials):
    """Compare water forces at an unchanged air-hold state without another grasp."""
    checks = {}
    for index, block in enumerate(BLOCKS):
        reference = next((trial for trial in trials if trial["environment"] == "air" and
                          trial["block"] == block.name and trial["success"]), None)
        if reference is None:
            continue
        checks[block.name] = {"air_reference_repetition": reference["repetition"], "normals_n": {}}
        variants = (("air", (), False), ("water_cube_only", (cubes[index],), False),
                    ("water_hand_only", hand, False), ("water_full", hand + cubes, False),
                    ("water_buoyancy_at_link_com", hand + cubes, True))
        for label, pieces, at_com in variants:
            world = new_world(template)
            data = world.data
            for channel, source in zip(
                (data.qpos, data.qvel, data.ctrl, data.qacc_warmstart),
                np.split(reference["hold_snapshot"], np.cumsum(
                    [world.model.nq, world.model.nv, world.model.nu])), strict=True):
                channel[:] = source
            with fluid_forces(world, pieces, buoyancy_at_com=at_com):
                mj.mj_forward(world.model, data)
                forces, _, _ = world.contacts()
                checks[block.name]["normals_n"][label] = forces[index, :3].tolist()
    return checks


def write_trace(writer, trial, samples, *, prefix=()):
    prefix = (*prefix, *trial_key(trial))
    for sample in samples:
        writer.writerow((*prefix, *(f"{v:.9g}" if isinstance(v, float) else v for v in sample.csv_row())))


def write_trials(output, trials):
    fields = ("environment", "block", "repetition", "start_x_mm", "start_y_mm", "start_yaw_deg", "success",
              "instability", "instability_time_s", "first_contact_loss_s", "max_rotation_deg",
              "max_rotation_lift_hold_deg", "minimum_hold_rise_m", "hold_s", "placed_on_plane", "failure_reasons")
    tip_fields = [finger + "_" + stat for finger in FINGERS
                  for stat in ("mean_n", "min_n", "max_n", "median_contact_points")]
    with (output / "trials.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=(*fields, *tip_fields))
        writer.writeheader()
        for trial in trials:
            expanded = dict(trial, start_x_mm=trial["start_xy_mm"][0], start_y_mm=trial["start_xy_mm"][1],
                            failure_reasons="|".join(trial["failure_reasons"]))
            row = {field: expanded[field] for field in fields}
            for finger, values in trial["normals_n"].items():
                row.update({f"{finger}_{stat}": value for stat, value in values.items()})
            writer.writerow(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    protocol_sha = hashlib.sha256(PROTOCOL.read_bytes()).hexdigest()
    template, hand, cubes = experiment_model()
    static = weight_check(template, hand + cubes)
    if not all(row["pass"] for results in static.values() for row in results.values()):
        raise RuntimeError(f"Static buoyancy or force application check failed: {static}")
    print("Static weight and cube buoyancy moment checks passed.", flush=True)

    bounds = np.array(START_TOLERANCE)
    offsets = np.random.default_rng(SEED).uniform(-bounds, bounds, size=(REPETITIONS, 3))
    tasks = [(env, block, rep + 1, tuple(offset)) for rep, offset in enumerate(offsets)
             for env in ENVIRONMENTS for block in range(len(BLOCKS))]
    args.output.mkdir(parents=True, exist_ok=True)
    temporary = args.output / "trace.csv.gz.partial"
    traces = args.output / "trace.csv.gz"
    trials, holds = [], {}
    with gzip.open(temporary, "wt", newline="", encoding="utf-8", compresslevel=4) as file:
        writer = csv.writer(file)
        writer.writerow(TRACE_COLUMNS)
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            for future in as_completed([executor.submit(run_trial, trial) for trial in tasks]):
                trial, samples = future.result()
                held = [sample for sample in samples if sample.phase == "hold"]
                holds[trial_key(trial)] = held
                trial["normals_n"] = hold_statistics(held)
                trials.append(trial)
                write_trace(writer, trial, samples)
                print(f"{len(trials):2d}/{len(tasks)} {trial_key(trial)} "
                      f"{'pass' if trial['success'] else 'fail'} {trial['instability']}", flush=True)

    trials.sort(key=trial_key)
    groups = group_statistics(trials, holds)
    reference_checks = matched_state_checks(template, hand, cubes, trials)
    for trial in trials:
        del trial["hold_snapshot"]
    summary = {
        "status": "complete", "protocol_sha256": protocol_sha, "scene_sha256": hashlib.sha256(template.xml.encode()).hexdigest(),
        "mujoco_version": mj.__version__, "seed": SEED, "physics_step_s": TIMESTEP,
        "sample_step_s": TIMESTEP * SAMPLE_EVERY, "same_scene_for_air_and_water": True,
        "water_density_kg_m3": WATER_DENSITY, "geometry": template.evidence(),
        "hand_displacement_m3": sum(piece.volume_m3 for piece in hand),
        "hand_buoyancy_centers": {piece.name: {"volume_m3": piece.volume_m3, "body_local_m": piece.center_m.tolist(),
            "offset_from_com_m": float(np.linalg.norm(piece.center_m - template.model.body(piece.name).ipos)),
            "cad_multi_edges": piece.multi_edges} for piece in hand},
        "static_weight_check": static, "matched_state_contact_diagnostics": reference_checks,
        "groups": groups, "predictions": compare(groups), "trials": trials,
    }
    temporary.replace(traces)
    write_trials(args.output, trials)
    (args.output / "report.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(summary["predictions"]), flush=True)


if __name__ == "__main__":
    main()
