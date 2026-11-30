"""Run the six preregistered U6 conditions and retain their force windows."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import gzip
import hashlib
import json
from pathlib import Path

import mujoco as mj
import numpy as np

import u4_trials as u4
from u5_levels import LEVELS
from u5_scan import valid_plan, write_csv
from u6_envelope import FINGERS, PLAN, envelope_model
from u6_review_u5 import OUTPUT, WINDOW, WRIST_TOL_M
from u6_stats import BOOTSTRAP_N, BOOTSTRAP_SEED, REPEATS, compare, failure_modes, fit_condition


PROTOCOL = Path(__file__).with_name("U6_protocol.md")
GRASPS = (("A", 0), ("B", 0), ("B", 1))
STEP_S = u4.TIMESTEP * u4.SAMPLE_EVERY


def window_samples(samples, wrist_target):
    def close_to_target(sample):
        return abs(sample.position[2] - sample.relative_to_wrist[2] - wrist_target) <= WRIST_TOL_M

    end = next(sample.time_s for sample in samples if sample.phase == "lift" and close_to_target(sample))
    lo, hi = (end + value for value in WINDOW)
    hold = [sample for sample in samples if sample.phase in ("lift", "hold") and
            lo - 1e-9 <= sample.time_s < hi - 1e-9]
    if len(hold) != round((WINDOW[1] - WINDOW[0]) / STEP_S) or not all(map(close_to_target, hold)):
        raise ValueError("Incomplete hold window after the lift")
    return {"preload": [sample for sample in samples if sample.phase == "grip"][-25:], "hold": hold}, end


def trial(job):
    grasp, block, medium, repetition, offset, level, preshape = job
    bundle = u4.experiment_model() if grasp == "A" else envelope_model(u4.BLOCKS[block].name)
    count = 3 if grasp == "A" else 5
    row, samples = u4.run_trial((medium, block, repetition, offset), model_bundle=bundle, finger_count=count,
                                grip_degrees=level["command_deg"], preshape_degrees=preshape)
    del row["hold_snapshot"]
    row.update(grasp=grasp, level=level["level"], interference_mm=level["interference_mm"])
    windows, end = window_samples(samples, bundle[0].pick_wrist[block][1] + u4.LIFT_TARGET_M)
    row["end_of_lift_s"] = end
    measurements = {}
    for name, window in windows.items():
        normals = np.array([sample.normals_n for sample in window])
        points = np.array([sample.points for sample in window])
        total = normals.sum(axis=1)
        row[f"{name}_mean_n"], row[f"{name}_min_n"] = float(total.mean()), float(total.min())
        for column, finger in enumerate(FINGERS):
            for stat, values in (("mean_n", normals.mean(axis=0)), ("min_n", normals.min(axis=0)),
                                 ("median_points", np.median(points, axis=0))):
                row[f"{name}_{finger}_{stat}"] = float(values[column]) if column < count else None
        row[f"{name}_all_loaded_fraction"] = float(np.mean(np.all(normals >= u4.CONTACT_N, axis=1)))
        row[f"{name}_all_three_points_fraction"] = float(np.mean(np.all(points >= 3, axis=1)))
        measurements[name] = {"normals": normals, "points": points,
                              "times": [sample.time_s for sample in window],
                              "loaded": np.all(normals >= u4.CONTACT_N, axis=1),
                              "all_three_points": np.all(points >= 3, axis=1)}
    return row, measurements


def write_window(writer, row, windows):
    prefix = tuple(row[name] for name in ("grasp", "block", "environment", "level", "repetition"))
    for name, window in windows.items():
        for time, normal, points in zip(window["times"], window["normals"], window["points"], strict=True):
            writer.writerow((*prefix, name, f"{time:.2f}", *(f"{value:.9g}" for value in normal),
                             *("" for _ in range(5 - len(normal))), *points, *("" for _ in range(5 - len(points)))))


def summarize_level(rows, windows):
    success = sum(row["success"] for row in rows)
    normal = np.concatenate([w["hold"]["normals"] for w in windows], axis=0)
    points = np.concatenate([w["hold"]["points"] for w in windows], axis=0)
    return {
        "n": len(rows), "successes": success, "success_rate": success / len(rows),
        "wilson95": u4.wilson(success, len(rows)), "failure_modes": failure_modes(rows),
        "max_rotation_deg": u4.quartiles([row["max_rotation_deg"] for row in rows]),
        "preload_mean_n": float(np.mean([row["preload_mean_n"] for row in rows])),
        "hold_mean_n": float(normal.sum(axis=1).mean()), "hold_min_n": float(normal.sum(axis=1).min()),
        "hold_mean_n_by_finger": normal.mean(axis=0).tolist(),
        "hold_min_n_by_finger": normal.min(axis=0).tolist(),
        "hold_point_median": np.median(points, axis=0).tolist(),
        "hold_all_loaded_fraction": float(np.mean([row["hold_all_loaded_fraction"] for row in rows])),
        "hold_all_three_points_fraction": float(np.mean([row["hold_all_three_points_fraction"] for row in rows])),
    }


def validate_frozen(a, b):
    valid_plan(a, u4.experiment_model()[0])
    if set(b["blocks"]) != {block.name for block in u4.BLOCKS}:
        raise ValueError("The envelope calibration must include both blocks")
    for block, plan in b["blocks"].items():
        levels = plan["levels"]
        values = [row["interference_mm"] for row in levels]
        assert [row["level"] for row in levels] == list(range(1, 9))
        assert np.allclose(values, np.linspace(values[0], values[-1], 8), atol=1e-9, rtol=0)
        assert all(0 <= q <= np.rad2deg(1.57) for row in levels for q in row["command_deg"])
        assert all(pad["shift_from_A3_m"] <= 0.00800001 for pad in plan["mounts"].values())
        envelope_model(block)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    args = parser.parse_args()
    a = json.loads(LEVELS.read_text(encoding="utf-8"))
    b = json.loads(PLAN.read_text(encoding="utf-8"))
    validate_frozen(a, b)
    weight_sets = {}
    for label, bundle in [("A", u4.experiment_model())] + [(block, envelope_model(block)) for block in b["blocks"]]:
        template, hand, cubes = bundle
        weights = u4.weight_check(template, hand + cubes)
        if not all(block["pass"] for medium in weights.values() for block in medium.values()):
            raise ValueError(f"Resting support and buoyancy checks failed for {label}")
        weight_sets[label] = weights

    plans = {}
    for grasp, index in GRASPS:
        name = u4.BLOCKS[index].name
        plans[grasp, index] = ((None, a["levels"][name]) if grasp == "A" else
                               (b["blocks"][name]["preshape_deg"], b["blocks"][name]["levels"]))
    bounds = np.array(u4.START_TOLERANCE)
    offsets = np.random.default_rng(u4.SEED).uniform(-bounds, bounds, size=(REPEATS, 3))
    jobs = [(grasp, block, medium, repetition, tuple(offset), plans[grasp, block][1][level], plans[grasp, block][0])
            for level in range(8) for repetition, offset in enumerate(offsets, 1)
            for grasp, block in GRASPS for medium in u4.ENVIRONMENTS]
    args.output.mkdir(parents=True, exist_ok=True)
    trace = args.output / "force_windows.csv.gz"
    partial = trace.with_suffix(".gz.partial")
    if trace.exists() or partial.exists():
        raise FileExistsError(f"U6 force evidence already exists under {args.output}. Choose another --output.")
    trials, cells, windows = [], defaultdict(list), defaultdict(list)
    with gzip.open(partial, "xt", newline="", encoding="utf-8", compresslevel=3) as stream:
        writer = csv.writer(stream)
        writer.writerow(("grasp", "block", "environment", "level", "repetition", "window", "time_s",
                         *(f"{finger}_normal_n" for finger in FINGERS), *(f"{finger}_points" for finger in FINGERS)))
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            for future in as_completed([executor.submit(trial, request) for request in jobs]):
                record, measures = future.result()
                key = record["grasp"], record["block"], record["environment"], record["level"]
                trials.append(record)
                cells[key].append(record)
                windows[key].append(measures)
                write_window(writer, record, measures)
                if len(trials) % 80 == 0:
                    stream.flush()
                    print(f"{len(trials)}/{len(jobs)} trials recorded", flush=True)

    trials.sort(key=lambda row: (row["grasp"], row["block"], row["environment"], row["level"], row["repetition"]))
    trial_file_rows = []
    for row in trials:
        export = row | {"failure_reasons": "|".join(row["failure_reasons"])}
        export["start_x_mm"], export["start_y_mm"] = map(float, export.pop("start_xy_mm"))
        trial_file_rows.append(export)
    write_csv(args.output / "trials.csv", trial_file_rows)
    partial.replace(trace)

    boot_ids = np.random.default_rng(BOOTSTRAP_SEED).integers(0, REPEATS, size=(BOOTSTRAP_N, REPEATS))
    conditions, boots = {}, {}
    for grasp, index in GRASPS:
        block = u4.BLOCKS[index].name
        for medium in u4.ENVIRONMENTS:
            condition = grasp, block, medium
            levels, observations = [], []
            for info in plans[grasp, index][1]:
                label = (*condition, info["level"])
                if len(cells[label]) != REPEATS:
                    raise ValueError(f"Incorrect trial count at {label}")
                observations.extend(cells[label])
                levels.append(info | summarize_level(cells[label], windows[label]))
            fit, boot = fit_condition(levels, observations, boot_ids)
            conditions[condition] = {"levels": levels, "fit": fit, "failure_modes": failure_modes(observations)}
            boots[condition] = boot
    summary = {
        "status": "complete", "trials": len(trials), "physics_steps": sum(row["physics_steps"] for row in trials),
        "step_s": u4.TIMESTEP, "sample_step_s": STEP_S, "mujoco_version": mj.__version__,
        "force_window_s": WINDOW, "bootstraps": BOOTSTRAP_N, "static_weight_check": weight_sets,
        "hashes": {path.name: hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
                   for path in (PROTOCOL, LEVELS, PLAN)},
        "groups": {"/".join(key): group for key, group in conditions.items()},
        "comparisons": compare(conditions, boots, weight_sets["A"]),
    }
    fit_rows = []
    for (grasp, block, medium), condition in conditions.items():
        fit = condition["fit"]
        row = {"grasp": grasp, "block": block, "environment": medium, "status": fit["status"],
               "max_successes": max(level["successes"] for level in condition["levels"]), "repeats": REPEATS}
        for name in ("d50_mm", "f_crit_preload_n", "f_crit_hold_min_n"):
            value = fit[name]
            row[name] = value["estimate"]
            row[f"{name}_ci_low"], row[f"{name}_ci_high"] = value["ci95"] or (None, None)
            row[f"{name}_bootstrap_valid_fraction"] = value["bootstrap_valid_fraction"]
        fit_rows.append(row)
    write_csv(args.output / "critical.csv", fit_rows)
    (args.output / "report.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(fit_rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
