"""Run the frozen U7 cases and log both acceptance rules on every trajectory."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import gzip
import json
from pathlib import Path

import mujoco as mj
import numpy as np

import u4_trials as u4
from u5_scan import write_csv
from u6_stats import BOOTSTRAP_N, BOOTSTRAP_SEED, REPEATS, fit_condition
from u6_trials import window_samples
from u7_scene import (
    ABS_CUBE, FINGERS, FINGER_LOAD_N, LAYER_THICKNESS_M, LEVELS, RIGID, SOFT_PLAN, STEEL, U6_PLAN,
    commands_for, digest, layer_contact_frame, rigid_bundle, soft_bundle,
)


OUTPUT = u4.OUTPUT.parent / "U7"
PROTOCOL = Path(__file__).with_name("U7_protocol.md")
LIFT_M = 0.140
STEP_S = u4.SAMPLE_EVERY * u4.TIMESTEP
CONDITION = ("grasp", "block", "environment")
METRICS = ("d50_mm", "f_crit_preload_n", "f_crit_hold_mean_n", "f_crit_hold_min_n")


def new_failures(row):
    reasons = []
    if float(row["minimum_hold_rise_m"]) < u4.RISE_M:
        reasons.append("height_shortfall")
    if float(row["hold_s"]) < 3.0:
        reasons.append("hold_duration_shortfall")
    if float(row["max_hold_motion_relative_to_wrist_m"]) >= u4.DRIFT_M:
        reasons.append("relative_slip_at_least_5mm")
    return reasons


def measure_trial(grasp, block, environment, repetition, offset, level, preshape, bundle, *, soft_layer=None):
    index = int(block == STEEL.name)
    layer = grasp == "soft" if soft_layer is None else soft_layer
    width = 3 if grasp == "A" else 5
    cell_log = {}

    def observe(world, sample):
        if sample.phase in ("grip", "lift", "hold"):
            cell_log[sample.time_s] = layer_contact_frame(world, index)

    row, samples = u4.run_trial((environment, index, repetition, offset),
                               grip_degrees=level["command_deg"], preshape_degrees=preshape, model_bundle=bundle,
                               finger_count=width, lift_m=LIFT_M, sample_observer=observe if layer else None)
    del row["hold_snapshot"]
    if row["block"] != block:
        raise ValueError(f"Trial loaded {row['block']} instead of {block}")
    failure = new_failures(row)
    row.update(grasp=grasp, level=level["level"], interference_mm=level["interference_mm"], lift_command_m=LIFT_M,
               old_success=row["success"], success=not failure, old_failure_reasons="|".join(row.pop("failure_reasons")),
               new_failure_reasons="|".join(failure))
    row["start_x_mm"], row["start_y_mm"] = map(float, row.pop("start_xy_mm"))

    wrist_target = bundle[0].pick_wrist[index][1] + LIFT_M
    windows, row["end_of_lift_s"] = window_samples(samples, wrist_target)
    hold = [s for s in samples if s.phase == "hold"]
    fixed_grip = np.array(windows["preload"][-1].relative_to_wrist)
    row["max_lift_hold_shift_from_grip_m"] = max(float(np.linalg.norm(np.array(s.relative_to_wrist) - fixed_grip))
                                                   for s in samples if s.phase in ("lift", "hold"))
    hold_normals = np.array([s.normals_n for s in hold])
    hold_points = np.array([s.points for s in hold])
    medians = np.median(hold_points, axis=0)
    row["hold_all_loaded_fraction"] = float(np.mean(np.all(hold_normals >= FINGER_LOAD_N, axis=1)))
    row["hold_all_three_points_fraction"] = float(np.mean(np.all(hold_points >= 3, axis=1)))
    compression, independent_medians = None, None
    if layer:
        observations = [cell_log[s.time_s] for s in hold]
        independent_medians = np.median([cells for cells, _ in observations], axis=0)
        compression = max(depth for _, depth in observations)
    row["hold_layer_compression_m"] = compression
    row["points_qualified"] = bool((width == 5 or layer) and min(medians) >= 3 and
                                   (not layer or (min(independent_medians[:width]) >= 3 and compression < LAYER_THICKNESS_M)))
    for i, finger in enumerate(FINGERS):
        row[f"hold_{finger}_points_median"] = float(medians[i]) if i < width else None
        row[f"hold_{finger}_cells_median"] = float(independent_medians[i]) if layer and i < width else None
    for name, window in windows.items():
        normals = np.array([s.normals_n for s in window])
        total = normals.sum(axis=1)
        row[f"{name}_mean_n"] = float(total.mean())
        row[f"{name}_min_n"] = float(total.min())
        for i, finger in enumerate(FINGERS):
            row[f"{name}_{finger}_mean_n"] = float(normals[:, i].mean()) if i < width else None
    trace = sorted({s.time_s: s for s in hold + windows["preload"] + windows["hold"]}.values(), key=lambda s: s.time_s)
    return row, trace, windows, cell_log


def job(args):
    grasp, block, *_ = args
    bundle = soft_bundle() if grasp == "soft" else rigid_bundle(grasp, block)
    return measure_trial(*args, bundle)


def trace_row(row, sample, normal_window, layer):
    n = len(sample.normals_n)
    return (
        *(row[key] for key in (*CONDITION, "level", "repetition")),
        sample.phase, f"{sample.time_s:.2f}", normal_window,
        f"{sample.position[2]:.10g}", *(f"{v:.10g}" for v in sample.relative_to_wrist),
        *(f"{v:.10g}" for v in sample.orientation), int(sample.on_plane),
        *(f"{v:.9g}" for v in sample.normals_n), *([""] * (5-n)),
        *sample.points, *([""] * (5-n)),
        *(layer[0] if layer is not None else [""] * 5), f"{layer[1]:.9g}" if layer is not None else "",
    )


def validate_scan(preshape, levels):
    d = [row["interference_mm"] for row in levels]
    assert len(levels) == 8 and [row["level"] for row in levels] == list(range(1, 9))
    assert np.all(np.diff(d) > 0)
    assert np.allclose(d, np.linspace(d[0], d[-1], 8), atol=1e-8, rtol=0)
    assert all(len(pose) == 6 and 0 <= min(pose) <= max(pose) <= np.rad2deg(1.57)
               for pose in [preshape, *(row["command_deg"] for row in levels)])


def fixture_conditions(suite):
    if suite == "soft":
        plan = json.loads(SOFT_PLAN.read_text(encoding="utf-8"))
        if not plan["engineering_gate"]["pass"]:
            raise ValueError("The independent soft-layer calibration gate was not met")
        return [("soft", ABS_CUBE.name, "water")]
    return [(g, b, env) for g, b in RIGID for env in u4.ENVIRONMENTS] + [("B", ABS_CUBE.name, "water")]


def level_summary(rows, plan):
    n = len(rows)
    assert n == REPEATS and {r["repetition"] for r in rows} == set(range(1, REPEATS+1))
    old = sum(r["old_success"] for r in rows)
    new = sum(r["success"] for r in rows)
    both = sum(r["points_qualified"] and r["success"] for r in rows)
    width = 3 if rows[0]["grasp"] == "A" else 5
    return plan | {
        "n": n, "successes": new, "old_successes": old, "success_rate": new/n,
        "wilson95": u4.wilson(new, n), "old_wilson95": u4.wilson(old, n),
        "old_fail_new_pass": sum(not r["old_success"] and r["success"] for r in rows),
        "old_pass_new_fail": sum(r["old_success"] and not r["success"] for r in rows),
        "points_qualified_successes": both, "points_qualified": sum(r["points_qualified"] for r in rows),
        "preload_mean_n": float(np.mean([r["preload_mean_n"] for r in rows])),
        "hold_mean_n": float(np.mean([r["hold_mean_n"] for r in rows])),
        "hold_min_n": min(r["hold_min_n"] for r in rows),
        "hold_point_trial_medians": [float(np.median([r[f"hold_{finger}_points_median"] for r in rows]))
                                     for finger in FINGERS[:width]],
        "hold_all_fingers_loaded_fraction": float(np.mean([r["hold_all_loaded_fraction"] for r in rows])),
        "hold_all_fingers_three_points_fraction": float(np.mean([r["hold_all_three_points_fraction"] for r in rows])),
        "minimum_rise_mm": u4.quartiles([1000*r["minimum_hold_rise_m"] for r in rows]),
        "relative_slip_mm": u4.quartiles([1000*r["max_hold_motion_relative_to_wrist_m"] for r in rows]),
        "shift_from_grip_mm": u4.quartiles([1000*r["max_lift_hold_shift_from_grip_m"] for r in rows]),
        "max_rotation_deg": u4.quartiles([r["max_rotation_deg"] for r in rows]),
        "meets_prelift_5mm_and_new": sum(r["success"] and r["max_lift_hold_shift_from_grip_m"] < u4.DRIFT_M
                                       for r in rows),
        "diagnostic_instability": dict(Counter(r["instability"] for r in rows)),
    }


def fit_force_metrics(levels, rows, ids):
    fit, preload_draws = fit_condition(levels, rows, ids)
    mean, _ = fit_condition(levels, [r | {"preload_mean_n": r["hold_mean_n"]} for r in rows], ids)
    fit["f_crit_hold_mean_n"] = mean["f_crit_preload_n"]
    return fit, preload_draws


def analyze(rows, cases):
    indices = np.random.default_rng(BOOTSTRAP_SEED).integers(0, REPEATS, size=(BOOTSTRAP_N, REPEATS))
    by_case = defaultdict(list)
    for row in rows:
        by_case[tuple(row[k] for k in CONDITION)].append(row)
    groups, draws = {}, {}
    for case in cases:
        selected = by_case[case]
        _, plans = commands_for(*case[:2])
        levels = [level_summary([r for r in selected if r["level"] == level["level"]], level) for level in plans]
        fit, boot = fit_force_metrics(levels, selected, indices)
        old_fit, _ = fit_force_metrics(levels, [r | {"success": r["old_success"]} for r in selected], indices)
        group = {"levels": levels, "fit": fit, "old_rule_fit": old_fit, "total": len(selected),
                 "new_successes": sum(r["success"] for r in selected), "old_successes": sum(r["old_success"] for r in selected)}
        name = "/".join(case)
        groups[name] = group
        draws[name] = boot
        if case[0] == "soft":
            qualified = [r | {"success": r["success"] and r["points_qualified"]} for r in selected]
            group["points_qualified_fit"], draws[name + "/points_qualified"] = fit_force_metrics(levels, qualified, indices)
    return groups, draws


def read_trials(file):
    with file.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        for key in ("old_success", "success", "points_qualified"):
            row[key] = row[key] == "True"
        for key in ("level", "repetition", "physics_steps"):
            row[key] = int(row[key])
        for key, value in row.items():
            if key.endswith(("_s", "_m", "_n", "_mm", "_deg", "_fraction", "_median")) and isinstance(value, str):
                row[key] = float(value) if value else None
    return rows


def collect_trials(jobs, execute, output, label, workers):
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "force_and_hold.csv.gz"
    scratch = archive.with_suffix(".gz.partial")
    if archive.exists() or scratch.exists() or (output / "trials.csv").exists():
        raise FileExistsError(f"Trial evidence already exists in {output}. Select another --output to run again.")
    records = []
    with gzip.open(scratch, "xt", encoding="utf-8", newline="", compresslevel=3) as stream:
        writer = csv.writer(stream)
        writer.writerow((
            *CONDITION, "level", "repetition", "phase", "time_s", "force_window", "cube_z_m",
            "relative_x_m", "relative_y_m", "relative_z_m", "quat_w", "quat_x", "quat_y", "quat_z", "on_plane",
            *(f"{finger}_normal_n" for finger in FINGERS), *(f"{finger}_points" for finger in FINGERS),
            *(f"{finger}_cells" for finger in FINGERS), "max_layer_compression_m",
        ))
        with ProcessPoolExecutor(max_workers=workers) as executor:
            for future in as_completed([executor.submit(execute, task) for task in jobs]):
                row, trace, windows, cell_log = future.result()
                windows_by_time = {s.time_s: name for name, samples in windows.items() for s in samples}
                writer.writerows(trace_row(row, s, windows_by_time.get(s.time_s, ""), cell_log.get(s.time_s)) for s in trace)
                records.append(row)
                if len(records) % 80 == 0:
                    stream.flush()
                    print(f"{label}: {len(records)}/{len(jobs)} trials", flush=True)
    records.sort(key=lambda r: tuple(r[k] for k in (*CONDITION, "level", "repetition")))
    write_csv(output / "trials.csv", records)
    scratch.replace(archive)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("rigid", "soft"), default="rigid")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=10)
    args = parser.parse_args()
    output = args.output or OUTPUT / args.suite
    cases = fixture_conditions(args.suite)
    plans, weights, hashes = {}, {}, {}
    for grasp, block, _ in cases:
        key = grasp, block
        if key in plans:
            continue
        plans[key] = commands_for(*key)
        validate_scan(*plans[key])
        template, hand, blocks = soft_bundle() if grasp == "soft" else rigid_bundle(*key)
        name = "/".join(key)
        weights[name] = u4.weight_check(template, hand + blocks)
        if not all(result["pass"] for env in weights[name].values() for result in env.values()):
            raise ValueError(f"Static support or buoyancy precheck failed for {name}")
        hashes[name] = digest(template.xml)

    bounds = np.array(u4.START_TOLERANCE)
    offsets = np.random.default_rng(u4.SEED).uniform(-bounds, bounds, size=(REPEATS, 3))
    jobs = [(grasp, block, env, repeat, tuple(offset), plans[grasp, block][1][level], plans[grasp, block][0])
            for level in range(8) for repeat, offset in enumerate(offsets, 1) for grasp, block, env in cases]
    records = collect_trials(jobs, job, output, args.suite, args.workers)
    groups, _ = analyze(records, cases)
    metadata = {
        "status": "complete", "suite": args.suite, "mujoco_version": mj.__version__, "trials": len(records),
        "physics_steps": sum(r["physics_steps"] for r in records), "lift_command_m": LIFT_M,
        "timestep_s": u4.TIMESTEP, "sample_step_s": STEP_S, "scene_hashes": hashes, "weight_checks": weights,
        "source_hashes": {path.name: digest(path.read_text(encoding="utf-8"))
                          for path in ([PROTOCOL, LEVELS, U6_PLAN] + ([SOFT_PLAN] if args.suite == "soft" else []))},
        "groups": groups,
    }
    (output / "report.json").write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{args.suite}: saved {len(records)} trials under {output}", flush=True)


if __name__ == "__main__":
    main()
