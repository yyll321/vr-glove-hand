"""Compare frozen U9 steel scans to their matched rigid U7 controls."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np

from u5_scan import write_csv
from u6_stats import BOOTSTRAP_N, BOOTSTRAP_SEED, REPEATS, fit_condition, interval
from u7_history import file_hash, json_file
from u7_trials import OUTPUT as U7, level_summary, read_trials
from u9_scene import OUTPUT, PLANS, active_fingers


FCRIT = "f_crit_hold_min_n"


def case(row):
    return f"{row['grasp']}/{row['block']}/{row['environment']}"


def scan_status(fit, successes, measured):
    if fit["status"] == "crossing_in_scan":
        return "in_scan"
    if all(value == measured for value in successes):
        return "below_scan_all_pass"
    if all(value == 0 for value in successes):
        return "above_scan_all_fail"
    if max(successes) < measured / 2:
        return "above_scan_never_reached_50_percent"
    return "unbracketed_positive_crossing"


def select_support(levels, fit):
    crossing = fit["d50_mm"]["estimate"]
    if crossing is None:
        return None
    values = [row["interference_mm"] for row in levels]
    right = int(np.searchsorted(values, crossing, side="left"))
    left = max(0, right-1) if values[right] != crossing else right
    return {
        "lower_level": levels[left]["level"], "upper_level": levels[right]["level"],
        "upper_mechanical_successes": levels[right]["successes"],
        "upper_multipoint_successes": levels[right]["points_qualified_successes"],
        "upper_typical_points": levels[right]["hold_point_trial_medians"],
        "lower_upper_pooled_hold_min_n": [levels[left]["hold_min_n"], levels[right]["hold_min_n"]],
    }


def describe_group(plan, records, indices):
    levels = []
    for row in plan["levels"]:
        rows = [x for x in records if x["level"] == row["level"]]
        values = level_summary(rows, row)
        successful = [x for x in rows if x["success"]]
        values["successful_trial_hold_min_summary_n"] = (
            [float(np.min([r["hold_min_n"] for r in successful])),
             float(np.median([r["hold_min_n"] for r in successful])),
             float(np.max([r["hold_min_n"] for r in successful]))] if successful else None)
        layer_peaks = [1000*r["hold_layer_compression_m"] for r in rows if r["hold_layer_compression_m"] is not None]
        values["max_layer_compression_mm"] = max(layer_peaks) if layer_peaks else None
        values["above_or_at_2mm_layer_compression"] = sum(p >= 2.0 for p in layer_peaks) if layer_peaks else None
        levels.append(values)
    fit, draws = fit_condition(levels, records, indices, return_all_bootstrap=True)
    pressure_observations = [row for row in levels if row["max_layer_compression_mm"] is not None]
    supported = select_support(levels, fit)
    content = {
        "n": len(records), "pad_type": records[0]["pad_type"], "active_fingers": active_fingers(plan["grasp"]),
        "interference_coordinate": plan["interference_coordinate"], "levels": levels, "mechanical_fit": fit,
        "mechanical_scan_status": scan_status(fit, [row["successes"] for row in levels], REPEATS),
        "mechanical_threshold_support": supported,
        "points_qualified_near_mechanical_threshold": (
            supported["upper_multipoint_successes"] >= REPEATS/2 if pressure_observations and supported else None),
        "multipoint_successes_total": sum(r["points_qualified"] and r["success"] for r in records)
        if pressure_observations else None,
        "multipoint_fit": None, "multipoint_scan_status": None,
    }
    if pressure_observations:
        qualified = [r | {"success": r["success"] and r["points_qualified"]} for r in records]
        content["multipoint_fit"], _ = fit_condition(levels, qualified, indices)
        values = [row["points_qualified_successes"] for row in levels]
        content["multipoint_scan_status"] = scan_status(content["multipoint_fit"], values, REPEATS)
    return content, draws


def paired_control(new, old, mapping, refs, indices):
    keys = lambda r: (r["level"], r["repetition"])
    left, right = sorted(new, key=keys), sorted(old, key=keys)
    assert len(left) == len(right) == 8 * REPEATS
    assert all(keys(a) == keys(b) and all(a[field] == b[field] for field in
               ("start_x_mm", "start_y_mm", "start_yaw_deg")) for a, b in zip(left, right, strict=True))
    before, draws = fit_condition(mapping, old, indices, return_all_bootstrap=True)
    assert abs(before[FCRIT]["estimate"] - refs[FCRIT]["estimate"]) < 1e-9
    return before, draws


def prediction(group):
    value = group["mechanical_fit"][FCRIT]["estimate"]
    if value is None:
        return "no_crossing"
    if not group["points_qualified_near_mechanical_threshold"]:
        return "multipoint_not_met_at_mechanical_threshold"
    if value < 2.0:
        return "below_2_n"
    if value > 10.0:
        return "above_10_n"
    return "between_2_and_10_n"


def threshold_rows(groups, effects):
    output = []
    for key, group in groups.items():
        choices = [("mechanical", group["mechanical_fit"], group["mechanical_scan_status"])]
        if group["multipoint_fit"] is not None:
            choices.append(("mechanical_plus_multipoint", group["multipoint_fit"], group["multipoint_scan_status"]))
        if key in effects:
            choices.append(("matched_rigid_U7", effects[key]["rigid_fit"], "in_scan"))
            choices.append(("matched_rigid_U7_plus_multipoint", effects[key]["rigid_multipoint_fit"],
                            effects[key]["rigid_multipoint_status"]))
        for definition, fit, status in choices:
            row = {"group": key, "condition": definition, "status": status,
                   "actual_lift_mm": 140, "apparent_weight_n": group["apparent_weight_n"]}
            for name in ("d50_mm", FCRIT, "f_crit_preload_n"):
                q = fit[name]
                row[name] = q["estimate"]
                row[name+"_ci95_low"], row[name+"_ci95_high"] = q["ci95"] or (None, None)
            output.append(row)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    output = args.output
    indices = np.random.default_rng(BOOTSTRAP_SEED).integers(0, REPEATS, size=(BOOTSTRAP_N, REPEATS))
    groups, all_rows, draws, frozen = {}, {}, {}, {}
    runs = [json_file(output/suite/"run.json") for suite in ("abs", "steel")]
    records_total = 0
    for run in runs:
        suite = run["suite"]
        path = PLANS[suite]
        assert file_hash(path) == run["scan_sha256"]
        doc = json_file(path)
        frozen.update(doc["prescan_checks"])
        variants = {(row["grasp"], row["block"]): row for row in doc["variants"]}
        raw = read_trials(output/suite/"trials.csv")
        assert len(raw) == run["n"] == (320 if suite == "abs" else 640)
        by_group = defaultdict(list)
        for row in raw:
            by_group[case(row)].append(row)
        for key, trials in sorted(by_group.items()):
            grasp, block, medium = key.split("/")
            model = variants[grasp, block]
            group, draws[key] = describe_group(model, trials, indices)
            group["apparent_weight_n"] = run["weights"][f"{grasp}/{block}"][medium][block]["expected_n"]
            groups[key] = group
            all_rows[key] = trials
        records_total += len(raw)
    assert records_total == 960 and len(groups) == 6
    effects = {}
    control_dir = U7/"rigid"
    rigid = json_file(control_dir/"report.json")["groups"]
    prior = defaultdict(list)
    for row in read_trials(control_dir/"trials.csv"):
        if row["block"] == "steel_cube":
            prior[case(row)].append(row)
    for key in prior:
        record = rigid[key]
        group = groups[key]
        before, origin = paired_control(all_rows[key], prior[key], record["levels"], record["fit"], indices)
        old, soft = before[FCRIT]["estimate"], group["mechanical_fit"][FCRIT]["estimate"]
        estimate = soft-old if soft is not None else None
        result = interval(estimate, draws[key][:,2] - origin[:,2])
        fingers = active_fingers(key.split("/")[0])
        qualified_control = [r | {"success": r["success"] and min(r[f"hold_{f}_points_median"] for f in fingers) >= 3}
                             for r in prior[key]]
        control_fit, _ = fit_condition(record["levels"], qualified_control, indices)
        control_passes = [sum(r["success"] for r in qualified_control if r["level"] == level) for level in range(1, 9)]
        effects[key] = {"rigid_fit": before, "soft_minus_rigid_hold_min_n": result,
                        "rigid_threshold_support": select_support(record["levels"], before),
                        "rigid_multipoint_fit": control_fit,
                        "rigid_multipoint_status": scan_status(control_fit, control_passes, REPEATS),
                        "rigid_multipoint_successes_by_level": control_passes,
                        "relative_change_percent": 100*estimate/old if estimate is not None else None}
    output_json = {
        "status": "complete", "trials": records_total, "runs": runs, "groups": groups,
        "prescan_checks": frozen, "steel_soft_effect": effects,
        "historical_reference": {"u5_steel_A_water_hold_min_n": 16.3696282705, "command_mm": 124},
        "matched_control_source_sha256": {name: file_hash(control_dir/name) for name in ("report.json", "trials.csv")},
        "predictions": {
            "steel_A_mechanical_threshold_with_multipoint": {key: prediction(group) for key, group in groups.items()
                                                            if key.startswith("A/steel_cube/")},
            "steel_A_joint_force_intervals": {key: group["multipoint_fit"][FCRIT] for key, group in groups.items()
                                              if key.startswith("A/steel_cube/")},
            "steel_each_finger_multipoint_by_group": {
                key: {"attained_in_at_least_one_majority_level": any(r["points_qualified_successes"] >= REPEATS/2
                                                                     for r in group["levels"]),
                      "attained_at_mechanical_threshold": group["points_qualified_near_mechanical_threshold"]}
                for key, group in groups.items() if "/steel_cube/" in key},
        },
    }
    (output/"report.json").write_text(json.dumps(output_json, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    write_csv(output/"critical.csv", threshold_rows(groups, effects))
    write_csv(output/"levels.csv", [{"group": key} | row for key, group in groups.items() for row in group["levels"]])
    print(json.dumps(output_json["predictions"], ensure_ascii=False))


if __name__ == "__main__":
    main()
