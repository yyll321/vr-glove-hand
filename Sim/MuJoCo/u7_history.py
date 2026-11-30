"""Re-judge recorded U4–U6 trajectories under U7's holding rule."""

import argparse
from collections import defaultdict
from copy import deepcopy
import csv
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np

from u4_trials import HOLD_STEPS, SAMPLE_EVERY, wilson
from u5_scan import critical_point, write_csv
from u6_stats import BOOTSTRAP_N, BOOTSTRAP_SEED, REPEATS, interval
from u7_trials import OUTPUT, fit_force_metrics, new_failures


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def u4_hold_motion(path):
    groups = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        for frame in csv.DictReader(stream):
            if frame["phase"] == "hold":
                key = frame["block"], frame["environment"], int(frame["repetition"])
                groups[key].append([float(frame[f"relative_{axis}_m"]) for axis in "xyz"])
    output = {}
    for key, frames in groups.items():
        if len(frames) != HOLD_STEPS // SAMPLE_EVERY:
            raise ValueError(f"U4 trace has an incomplete hold at {key}")
        xyz = np.asarray(frames)
        output[key] = float(np.linalg.norm(xyz-xyz[0], axis=1).max())
    return output


def historical_rows(logs):
    motion = u4_hold_motion(logs / "U4" / "trace.csv.gz")
    result = []
    for card, expected in (("U4", 40), ("U5", 320), ("U6", 960)):
        with (logs / card / "trials.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if len(rows) != expected:
            raise ValueError(f"Expected {expected} stored trials for {card}")
        for row in rows:
            repeat = int(row["repetition"])
            if card == "U4":
                row["max_hold_motion_relative_to_wrist_m"] = motion[row["block"], row["environment"], repeat]
            reasons = new_failures(row)
            old = row["success"] == "True"
            result.append({
                "card": card, "grasp": row.get("grasp", "A"), "block": row["block"],
                "environment": row["environment"], "level": int(row.get("level", 0)), "repetition": repeat,
                "start_x_mm": float(row["start_x_mm"]), "start_y_mm": float(row["start_y_mm"]),
                "start_yaw_deg": float(row["start_yaw_deg"]),
                "old_success": old, "success": not reasons, "new_failure_reasons": "|".join(reasons),
                "minimum_hold_rise_m": float(row["minimum_hold_rise_m"]), "hold_s": float(row["hold_s"]),
                "max_hold_motion_relative_to_wrist_m": float(row["max_hold_motion_relative_to_wrist_m"]),
                "old_instability": row["instability"],
                **{name: float(row[name]) if name in row else None for name in
                   ("preload_mean_n", "hold_mean_n", "hold_min_n")},
            })
    return result


def u3b_play_review(logs):
    old = json_file(logs / "U3b" / "report.json")
    with (logs / "U3b" / "trace.jsonl").open(encoding="utf-8") as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    results = {}
    for index, (label, gate) in enumerate((("abs", "gate3_abs"), ("steel", "gate4_steel"))):
        hold = [frame["world"] for frame in records if frame["phase"] == f"{label}_hold"]
        relative = np.array([np.asarray(w["blocks"][index]["pos_m"]) - (w["wrist_m"][0], 0, w["wrist_m"][1])
                             for w in hold])
        source = old[gate]
        result = {key: source[key] for key in ("minimum_hold_rise_m", "hold_s")}
        result["max_hold_motion_relative_to_wrist_m"] = float(np.linalg.norm(relative-relative[0], axis=1).max())
        result.update(old_success=source["status"] == "pass", success=not new_failures(result),
                      sampled_hold_frames=len(hold))
        results[label] = result
    return results


def counts(rows):
    n = len(rows)
    old = sum(r["old_success"] for r in rows)
    new = sum(r["success"] for r in rows)
    return {"n": n, "old_successes": old, "new_successes": new,
            "old_wilson95": wilson(old, n), "new_wilson95": wilson(new, n),
            "old_fail_new_pass": sum(not r["old_success"] and r["success"] for r in rows),
            "old_pass_new_fail": sum(r["old_success"] and not r["success"] for r in rows)}


def u5_threshold(group, rows, held):
    changed = []
    for old in group["levels"]:
        updated = deepcopy(old)
        rc = counts([row for row in rows if row["level"] == old["level"]])
        updated.update(successes=rc["new_successes"], success_rate=rc["new_successes"]/rc["n"], wilson95=rc["new_wilson95"])
        changed.append(updated)
    after = critical_point(changed)
    prior = group["critical"]
    for threshold in (prior, after):
        selected = threshold["supporting_levels"]
        if threshold["d50_mm"] is not None:
            weight = threshold["interpolation_weight"]
            lower, upper = held[selected[0]["level"]], held[selected[-1]["level"]]
            for metric in ("hold_min_n", "hold_mean_n"):
                threshold[metric] = (1-weight) * lower[metric]+weight * upper[metric]
    return {"old": prior, "new": after}


def summarize(rows, logs):
    source_u5 = json_file(logs / "U5" / "report.json")
    review_u5 = json_file(logs / "U6" / "u5_hold_review.json")
    source_u6 = json_file(logs / "U6" / "report.json")
    by_group = defaultdict(list)
    for row in rows:
        by_group[tuple(row[k] for k in ("card", "grasp", "block", "environment"))].append(row)
    ids = np.random.default_rng(BOOTSTRAP_SEED).integers(0, REPEATS, size=(BOOTSTRAP_N, REPEATS))
    results, draws = {}, {}
    for (card, grasp, block, env), current in sorted(by_group.items()):
        group = counts(current)
        levels = [counts([row for row in current if row["level"] == level]) | {"level": level}
                  for level in sorted({r["level"] for r in current})]
        group["levels"] = levels
        if card == "U5":
            hold = {row["level"]: row for row in review_u5["levels"] if (row["block"], row["environment"]) == (block, env)}
            group["critical"] = u5_threshold(source_u5["groups"][block][env], current, hold)
        elif card == "U6":
            original = source_u6["groups"]["/".join((grasp, block, env))]
            rejudged, draws[grasp, block, env] = fit_force_metrics(original["levels"], current, ids)
            group["critical"] = {"old": original["fit"], "new": rejudged}
        results["/".join((card, grasp, block, env))] = group
    contrast = {}
    for grasp in ("A", "B"):
        air, water = (results[f"U6/{grasp}/abs_cube/{env}"]["critical"]["new"]["f_crit_preload_n"]["estimate"]
                      for env in ("air", "water"))
        contrast[grasp] = {
            "old_rule_water_minus_air_n": source_u6["comparisons"]["abs"][grasp]["water_minus_air_n"],
            "new_rule_water_minus_air_n": interval(
                water - air if water is not None and air is not None else None,
                draws[grasp, "abs_cube", "water"] - draws[grasp, "abs_cube", "air"]),
        }
    return results, contrast


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, default=OUTPUT.parent)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    rows = historical_rows(args.logs)
    groups, contrast = summarize(rows, args.logs)
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / "history_trials.csv", rows)
    paths = ("U3b/report.json", "U3b/trace.jsonl", "U4/trace.csv.gz", "U4/trials.csv", "U5/report.json", "U5/trials.csv",
             "U6/report.json", "U6/trials.csv", "U6/u5_hold_review.json")
    summary = {"status": "complete", "history_lift_m": 0.124,
               "source_sha256": {name: file_hash(args.logs / name) for name in paths},
               "trials": len(rows), "groups": groups, "u3b_play_two_cases": u3b_play_review(args.logs),
               "u6_abs_water_air_preload_contrast": contrast}
    (args.output / "history.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    for name, group in groups.items():
        print(f"{name}: {group['old_successes']}/{group['n']} -> {group['new_successes']}/{group['n']}")


if __name__ == "__main__":
    main()
