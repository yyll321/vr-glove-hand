"""Run the registered 320-trial command interference scan."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import gzip
import hashlib
import json
from pathlib import Path

import mujoco as mj
import numpy as np

import u4_trials as u4
from u5_levels import LEVELS, LEVEL_COUNT


PROTOCOL = Path(__file__).with_name("U5_protocol.md")
OUTPUT = u4.OUTPUT.parent / "U5"
PRELOAD_SAMPLES = 25
FINGERS = u4.FINGERS
WINDOWS = ("preload", "hold")


def trial(job):
    environment, block, repetition, offset, level = job
    result, samples = u4.run_trial((environment, block, repetition, offset), grip_degrees=level["command_deg"])
    del result["hold_snapshot"]
    result.update(level=level["level"], interference_mm=level["interference_mm"])
    windows = {
        "preload": [sample for sample in samples if sample.phase == "grip"][-PRELOAD_SAMPLES:],
        "hold": [sample for sample in samples if sample.phase == "hold"],
    }
    return result, windows, samples


def summarize_level(trials, windows):
    successes = sum(trial["success"] for trial in trials)
    modes = Counter(trial["instability"] for trial in trials)
    return {
        "n": len(trials), "successes": successes, "success_rate": successes / len(trials),
        "wilson95": u4.wilson(successes, len(trials)),
        "max_rotation_deg": u4.quartiles([trial["max_rotation_deg"] for trial in trials]),
        "instability_counts": {mode: modes[mode] for mode in u4.MODES},
        **{window: u4.hold_statistics(windows[window]) for window in WINDOWS},
    }


def force_sum(level, window):
    return sum(level[window][finger]["mean_n"] for finger in FINGERS)


def support(level):
    return {k: level[k] for k in ("level", "interference_mm", "successes", "n", "wilson95")} | {
        "preload_sum_n": force_sum(level, "preload"),
        "preload_contact_points": [level["preload"][finger]["median_contact_points"] for finger in FINGERS],
        "hold_contact_points": [level["hold"][finger]["median_contact_points"] for finger in FINGERS],
    }


def estimate_at_levels(lower, upper, weight):
    def interpolate(a, b):
        return float((1 - weight) * a + weight * b)

    force = {window: {finger: interpolate(lower[window][finger]["mean_n"], upper[window][finger]["mean_n"])
                      for finger in FINGERS} for window in WINDOWS}
    return {
        "d50_mm": interpolate(lower["interference_mm"], upper["interference_mm"]),
        "f_crit_n": sum(force["preload"].values()), "preload_by_finger_n": force["preload"],
        "hold_sum_at_d50_n": sum(force["hold"].values()), "hold_by_finger_at_d50_n": force["hold"],
        "interpolation_weight": float(weight),
        "supporting_levels": [support(lower)] if lower is upper else [support(lower), support(upper)],
    }


def critical_point(levels):
    transitions = [{
        "from_level": left["level"], "to_level": right["level"],
        "direction": "up" if right["success_rate"] >= 0.5 else "down",
    } for left, right in zip(levels, levels[1:]) if (left["success_rate"] >= 0.5) != (right["success_rate"] >= 0.5)]
    peak = max(levels, key=lambda row: row["success_rate"])
    result = {
        "status": "not_reached", "d50_mm": None, "f_crit_n": None, "hold_sum_at_d50_n": None,
        "supporting_levels": [], "best_observed_level": support(peak), "transitions_at_50_percent": transitions,
    }
    for index, row in enumerate(levels):
        rate = row["success_rate"]
        if rate == 0.5:
            return result | estimate_at_levels(row, row, 0.0) | {"status": "measured"}
        if rate > 0.5:
            if index == 0:
                return result | {"status": "above_50_at_first_level", "supporting_levels": [support(row)]}
            lower = levels[index - 1]
            weight = (0.5 - lower["success_rate"]) / (rate - lower["success_rate"])
            return result | estimate_at_levels(lower, row, weight) | {"status": "interpolated"}
    return result


def reached_force(levels, target):
    previous = None
    for row in levels:
        total = force_sum(row, "preload")
        if np.isclose(total, target, rtol=0, atol=1e-10):
            position, nearest = row["interference_mm"], row
            break
        if previous is not None and force_sum(previous, "preload") < target < total:
            force_low = force_sum(previous, "preload")
            weight = (target - force_low) / (total - force_low)
            position = (1 - weight) * previous["interference_mm"] + weight * row["interference_mm"]
            nearest = previous if weight <= 0.5 else row
            break
        previous = row
    else:
        return None
    return {"interference_mm": float(position), "nearest_level": nearest["level"],
            "contact_points": support(nearest)["preload_contact_points"]}


def compare(groups, weights):
    result = {}
    for block, conditions in groups.items():
        air, water = (conditions[env] for env in u4.ENVIRONMENTS)
        dry, wet = air["critical"]["f_crit_n"], water["critical"]["f_crit_n"]
        ratio = wet / dry if dry and wet is not None else None
        expected = weights["water"][block]["expected_n"] / weights["air"][block]["expected_n"]
        target = dry if dry is not None else wet
        matched = {env: reached_force(conditions[env]["levels"], target) if target is not None else None
                   for env in u4.ENVIRONMENTS}
        status = "no_common_critical_force"
        if all(matched.values()):
            dry_match, wet_match = (matched[env] for env in u4.ENVIRONMENTS)
            points = sum(wet_match["contact_points"]) - sum(dry_match["contact_points"])
            difference = wet_match["interference_mm"] - dry_match["interference_mm"]
            if points == 0:
                status = "equal_contact_counts"
            elif abs(difference) < 1e-9:
                status = "equal_interference"
            else:
                status = "supports_prediction" if points * difference < 0 else "opposes_prediction"
        result[block] = {
            "apparent_weight_ratio_water_air": expected,
            "f_crit_ratio_water_air": ratio,
            "f_crit_ratio_over_weight_prediction": ratio / expected if ratio is not None else None,
            "matched_preload_n": target, "matched_force_from": "air" if dry is not None else "water" if wet is not None else None,
            "matched_force_by_medium": matched, "contact_count_comparison": status,
        }
    return result


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def flat_trial(row):
    values = {key: row[key] for key in (
        "block", "environment", "level", "interference_mm", "repetition", "start_yaw_deg", "success", "instability",
        "instability_time_s", "first_contact_loss_s", "max_rotation_deg", "max_rotation_lift_hold_deg",
        "minimum_hold_rise_m", "peak_rise_m", "hold_s", "max_hold_motion_relative_to_wrist_m", "placed_on_plane",
    )}
    values["start_x_mm"], values["start_y_mm"] = row["start_xy_mm"]
    values.update(slipped=row["instability"] == "slipped", rotated_out=row["instability"] == "rotated_out",
                  failure_reasons="|".join(row["failure_reasons"]))
    values.update({f"{window}_{finger}_{stat}": value for window in WINDOWS for finger in FINGERS
                   for stat, value in row[window][finger].items()})
    return values


def critical_rows(groups):
    rows = []
    for block, environments in groups.items():
        for env, condition in environments.items():
            threshold = condition["critical"]
            values = {"block": block, "environment": env,
                      **{k: threshold[k] for k in ("status", "d50_mm", "f_crit_n", "hold_sum_at_d50_n")}}
            supported = threshold["supporting_levels"] or [threshold["best_observed_level"]]
            values["measured_context"] = "supporting_levels" if threshold["supporting_levels"] else "best_observed_level"
            for label, level in (("lower", supported[0]), ("upper", supported[-1])):
                values.update({f"{label}_{k}": level[k] for k in ("level", "interference_mm", "successes", "n")})
                values[f"{label}_wilson95_low"], values[f"{label}_wilson95_high"] = level["wilson95"]
                for finger, points in zip(FINGERS, level["preload_contact_points"], strict=True):
                    values[f"{label}_{finger}_preload_points"] = points
                for finger, points in zip(FINGERS, level["hold_contact_points"], strict=True):
                    values[f"{label}_{finger}_hold_points"] = points
            rows.append(values)
    return rows


def valid_plan(plan, template):
    if plan["scene_sha256"] != hashlib.sha256(template.xml.encode("utf-8")).hexdigest():
        raise ValueError("The U3b scene differs from the registered level calibration")
    if list(plan["pad_order"]) != list(FINGERS):
        raise ValueError("The registered finger order changed")
    for block in u4.BLOCKS:
        levels = plan["levels"][block.name]
        d = [row["interference_mm"] for row in levels]
        if len(levels) != LEVEL_COUNT or [row["level"] for row in levels] != list(range(1, LEVEL_COUNT + 1)):
            raise ValueError(f"{block.name} requires the registered eight levels")
        if d[-1] <= 0 or not np.allclose(d, np.linspace(0, d[-1], LEVEL_COUNT), rtol=0, atol=1e-9):
            raise ValueError(f"{block.name} levels must be spaced uniformly from first contact")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    args = parser.parse_args()
    plan_bytes = LEVELS.read_text(encoding="utf-8").encode("utf-8")
    plan = json.loads(plan_bytes)
    template, hand, cubes = u4.experiment_model()
    valid_plan(plan, template)
    weights = u4.weight_check(template, hand + cubes)
    if not all(row["pass"] for results in weights.values() for row in results.values()):
        raise RuntimeError("Preflight failed the resting force and cube buoyancy moment checks")

    bounds = np.array(u4.START_TOLERANCE)
    offsets = np.random.default_rng(u4.SEED).uniform(-bounds, bounds, size=(u4.REPETITIONS, 3))
    jobs = [(env, index, rep, tuple(offset), plan["levels"][block.name][group])
            for group in range(LEVEL_COUNT) for rep, offset in enumerate(offsets, 1)
            for env in u4.ENVIRONMENTS for index, block in enumerate(u4.BLOCKS)]
    args.output.mkdir(parents=True, exist_ok=True)
    temporary = args.output / "trace.csv.gz.partial"
    results, group_trials = [], defaultdict(list)
    group_windows = defaultdict(lambda: {name: [] for name in WINDOWS})
    with gzip.open(temporary, "wt", newline="", encoding="utf-8", compresslevel=4) as file:
        writer = csv.writer(file)
        writer.writerow(("level", "interference_mm", *u4.TRACE_COLUMNS))
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            futures = [executor.submit(trial, job) for job in jobs]
            for future in as_completed(futures):
                row, windows, samples = future.result()
                key = row["block"], row["environment"], row["level"]
                group_trials[key].append(row)
                for name, held in windows.items():
                    row[name] = u4.hold_statistics(held)
                    group_windows[key][name].extend(held)
                results.append(row)
                u4.write_trace(writer, row, samples, prefix=(row["level"], f"{row['interference_mm']:.12g}"))
                if len(results) % 40 == 0:
                    print(f"{len(results)}/{len(jobs)} trials recorded", flush=True)

    groups = {}
    for block in u4.BLOCKS:
        groups[block.name] = {}
        for env in u4.ENVIRONMENTS:
            levels = []
            for row in plan["levels"][block.name]:
                key = block.name, env, row["level"]
                if len(group_trials[key]) != u4.REPETITIONS:
                    raise ValueError(f"{key} did not produce ten trials")
                levels.append(row | summarize_level(group_trials[key], group_windows[key]))
            groups[block.name][env] = {"levels": levels, "critical": critical_point(levels)}
    summary = {
        "status": "complete", "trials": len(results), "physics_steps": sum(row["physics_steps"] for row in results),
        "mujoco_version": mj.__version__, "physics_step_s": u4.TIMESTEP, "sample_step_s": u4.SAMPLE_EVERY * u4.TIMESTEP,
        "seed": u4.SEED, "scene_sha256": plan["scene_sha256"], "levels_sha256": hashlib.sha256(plan_bytes).hexdigest(),
        "protocol_sha256": hashlib.sha256(PROTOCOL.read_text(encoding="utf-8").encode("utf-8")).hexdigest(),
        "static_weight_check": weights, "groups": groups, "predictions": compare(groups, weights),
    }
    results.sort(key=lambda row: (row["block"], row["environment"], row["level"], row["repetition"]))
    temporary.replace(args.output / "trace.csv.gz")
    write_csv(args.output / "trials.csv", [flat_trial(row) for row in results])
    write_csv(args.output / "critical.csv", critical_rows(groups))
    (args.output / "report.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({block: {env: condition["critical"]["status"] for env, condition in envs.items()}
                      for block, envs in groups.items()}), flush=True)


if __name__ == "__main__":
    main()
