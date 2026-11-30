"""Recompute the U5 force measures from the saved 50 Hz trace."""

import argparse
from collections import defaultdict
import csv
import gzip
import hashlib
from itertools import groupby
import json
from pathlib import Path

import numpy as np

from u3_scene import BLOCKS, PICK_HEIGHTS_M
from u4_trials import FINGERS, LIFT_TARGET_M, SAMPLE_EVERY, TIMESTEP
from u5_scan import OUTPUT as U5, force_sum, write_csv


OUTPUT = U5.parent / "U6"
WINDOW = (0.5, 3.5)
WRIST_TOL_M = 0.001


def sums(frames):
    values = np.array([[float(row[f"{finger}_normal_n"]) for finger in FINGERS] for row in frames])
    return values, values.sum(axis=1)


def trial_windows(rows, wrist_target):
    def wrist_error(row):
        return abs(float(row["z_m"]) - float(row["relative_z_m"]) - wrist_target)

    end_of_lift = next(float(row["time_s"]) for row in rows if row["phase"] == "lift" and
                       wrist_error(row) <= WRIST_TOL_M)
    low, high = (end_of_lift + t for t in WINDOW)
    hold = [row for row in rows if row["phase"] in ("lift", "hold") and
            low - 1e-9 <= float(row["time_s"]) < high - 1e-9]
    expected = round((WINDOW[1] - WINDOW[0]) / (SAMPLE_EVERY * TIMESTEP))
    if len(hold) != expected or any(wrist_error(row) > WRIST_TOL_M for row in hold):
        raise ValueError("The trace does not have a full plateau window after the lift")
    grip = [row for row in rows if row["phase"] == "grip"][-25:]
    return grip, hold, end_of_lift


def review(source):
    original = json.loads((source / "report.json").read_text(encoding="utf-8"))
    windows = defaultdict(list)
    targets = {block.name: LIFT_TARGET_M + z for block, z in zip(BLOCKS, PICK_HEIGHTS_M, strict=True)}
    def key(row):
        return row["block"], row["environment"], int(row["level"]), int(row["repetition"])

    paths = source / "trace.csv.gz"
    seen, count = set(), 0
    with gzip.open(paths, "rt", encoding="utf-8", newline="") as stream:
        for label, frames in groupby(csv.DictReader(stream), key):
            rows = list(frames)
            count += len(rows)
            if label in seen:
                raise ValueError(f"Non-contiguous trial {label}")
            seen.add(label)
            grip, hold, end = trial_windows(rows, targets[label[0]])
            per_finger, total = sums(hold)
            windows[label[:3]].append((sums(grip)[1], per_finger, total, end))
    if count != 488000 or len(seen) != 320:
        raise ValueError("Expected the complete U5 trace with 320 trials and 488,000 frames")

    levels, critical = [], []
    for block, environments in original["groups"].items():
        for env, qualified in environments.items():
            by_level = {}
            for level in qualified["levels"]:
                label = block, env, level["level"]
                trials = windows[label]
                if len(trials) != 10:
                    raise ValueError(f"Expected ten trials at {label}")
                preload = float(np.concatenate([trial[0] for trial in trials]).mean())
                if not np.isclose(preload, force_sum(level, "preload"), atol=1e-7, rtol=0):
                    raise ValueError(f"Raw trace disagrees with the U5 preload at {label}")
                hold = np.concatenate([trial[2] for trial in trials])
                fingers = np.concatenate([trial[1] for trial in trials], axis=0)
                row = {"block": block, "environment": env, "level": level["level"],
                       "interference_mm": level["interference_mm"], "preload_mean_n": preload,
                       "hold_mean_n": float(hold.mean()), "hold_min_n": float(hold.min()),
                       "mean_trial_hold_min_n": float(np.mean([trial[2].min() for trial in trials])),
                       "successes": level["successes"], "trials": level["n"], "success_rate": level["success_rate"]}
                for column, finger in enumerate(FINGERS):
                    row[f"{finger}_hold_mean_n"] = float(fingers[:, column].mean())
                    row[f"{finger}_hold_min_n"] = float(fingers[:, column].min())
                levels.append(row)
                by_level[level["level"]] = row

            baseline = qualified["critical"]
            if baseline["f_crit_n"] is None:
                critical.append({"block": block, "environment": env, "status": baseline["status"]})
                continue
            supports = baseline["supporting_levels"]
            low, high = (by_level[s["level"]] for s in (supports[0], supports[-1]))
            weight = baseline["interpolation_weight"]
            old = baseline["f_crit_n"]
            minimum = (1 - weight) * low["hold_min_n"] + weight * high["hold_min_n"]
            mean = (1 - weight) * low["hold_mean_n"] + weight * high["hold_mean_n"]
            critical.append({"block": block, "environment": env, "status": baseline["status"],
                             "d50_mm": baseline["d50_mm"], "preload_f_crit_n": old,
                             "hold_min_f_crit_n": minimum, "hold_mean_at_d50_n": mean,
                             "hold_min_minus_preload_n": minimum - old, "percent_change": 100 * (minimum - old) / old})
    return {
        "trace_sha256": hashlib.sha256(paths.read_bytes()).hexdigest(), "processed_frames": count,
        "trials": len(seen), "window_after_wrist_reaches_target_s": WINDOW, "wrist_tolerance_m": WRIST_TOL_M,
        "frames_per_window": 150, "critical": critical, "levels": levels,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=U5)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    results = review(args.source)
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / "u5_hold_by_level.csv", results["levels"])
    (args.output / "u5_hold_review.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results["critical"], indent=2))


if __name__ == "__main__":
    main()
