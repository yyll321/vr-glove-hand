"""Unify archived U4–U7 outcomes without stepping the physics."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import gzip
from itertools import groupby
import json
from pathlib import Path

import numpy as np

import u4_trials as u4
from u3_scene import PICK_HEIGHTS_M
from u5_scan import write_csv
from u6_review_u5 import trial_windows
from u6_stats import BOOTSTRAP_N, BOOTSTRAP_SEED, fit_condition
from u7_history import file_hash, json_file
from u7_scene import ALUMINUM, FINGERS
from u7_trials import OUTPUT as U7, new_failures
from underwater import WATER_DENSITY


OUTPUT = U7.parent / "U8"
FRAME_S = u4.SAMPLE_EVERY * u4.TIMESTEP
MECHANICAL_LIFT_MM = 140
MINOR_FLOOR_DEG = 0.1
DISPLACEMENT_TOL_M = 1e-8
FLOAT_FRAMES = 6  # 0.10 s from first to last usable frame.
FLOAT_REQUIRED_ASCENT_M = 0.0005
MODES = ("none", "minor_rotation", "rotated_out", "slipped", "floated_up", "unclassified")
OBSERVED_EVENTS = MODES[2:5]
CUBES = {cube.name: cube for cube in (*u4.BLOCKS, ALUMINUM)}


@dataclass(frozen=True)
class Archive:
    name: str
    file: str
    count: int
    lift_mm: int
    layout: str


ARCHIVES = (
    Archive("U4", "trace.csv.gz", 40, 124, "full"),
    Archive("U5", "trace.csv.gz", 320, 124, "full"),
    Archive("U6", "force_windows.csv.gz", 960, 124, "force_only"),
    Archive("U7/rigid", "force_and_hold.csv.gz", 1440, 140, "tail_and_hold"),
    Archive("U7/soft", "force_and_hold.csv.gz", 160, 140, "tail_and_hold"),
)


def key(row):
    return (row.get("grasp", "A"), row["block"], row["environment"], int(row.get("level", 0)), int(row["repetition"]))


def number(row, field):
    value = row.get(field)
    return float(value) if value not in (None, "") else None


def relative(frame):
    return [float(frame[f"relative_{axis}_m"]) for axis in "xyz"]


def elevation(frame):
    return float(frame["cube_z_m"] if "cube_z_m" in frame else frame["z_m"])


def stance_maximum(frames, reference):
    return float(np.linalg.norm(np.array([relative(row) for row in frames]) - reference, axis=1).max())


def floating_time(frames, base, width):
    """Find an upward, unsupported separation using only actually stored frames."""
    rise = elevation(base)
    z_rel = relative(base)[2]
    chain = []
    for frame in frames:
        time = float(frame["time_s"])
        measured_force = sum(float(frame[f"{f}_normal_n"]) for f in FINGERS[:width])
        z = elevation(frame)
        eligible = (frame["on_plane"] == "0" and measured_force < u4.CONTACT_N and z-rise >= u4.DRIFT_M
                    and relative(frame)[2]-z_rel >= u4.DRIFT_M)
        if not eligible or (chain and abs(time-chain[-1][0] - FRAME_S) > 1e-8):
            chain.clear()
        if eligible:
            chain.append((time, z))
            if len(chain) >= FLOAT_FRAMES and z-chain[-FLOAT_FRAMES][1] >= FLOAT_REQUIRED_ASCENT_M:
                return chain[-FLOAT_FRAMES][0]
    return None


def motion_metrics(archive, row, frames, preload, width):
    source = archive.layout
    if source == "force_only":
        return {
            "lift_slip_mm": None, "lift_slip_lower_mm": None, "lift_slip_upper_mm": None,
            "lift_slip_source": "unavailable", "hold_slip_mm": 1000*float(row["max_hold_motion_relative_to_wrist_m"]),
            "minimum_hold_rise_mm": 1000*float(row["minimum_hold_rise_m"]), "hold_s": float(row["hold_s"]),
            "float_event_s": None, "float_detection": "unobservable" if row["environment"] == "water" else "not_applicable",
        }
    lift = [frame for frame in frames if frame["phase"] == "lift"]
    hold = [frame for frame in frames if frame["phase"] == "hold"]
    if len(hold) != 165 or not lift:
        raise ValueError(f"Missing pose timeline in {archive.name}")
    base = preload[-1]
    reference = np.array(relative(base))
    lower = stance_maximum(lift, reference)
    upper = lower
    exact, label = lower, "full_lift_frames"
    if source == "tail_and_hold":
        union = float(row["max_lift_hold_shift_from_grip_m"])
        hold_from_grip = stance_maximum(hold, reference)
        if max(lower, hold_from_grip) > union+DISPLACEMENT_TOL_M:
            raise ValueError("Pose windows exceed the archived lift/hold maximum")
        if union-hold_from_grip > DISPLACEMENT_TOL_M:
            exact = upper = lower = union
            label = "archived_maximum_proven_in_lift"
        elif abs(union-lower) <= DISPLACEMENT_TOL_M:
            exact = upper = lower = union
            label = "archived_maximum_seen_in_saved_lift_tail"
        else:
            upper, exact, label = union, None, "interval_from_tail_and_full_max"
    upward = floating_time(lift+hold, base, width) if row["environment"] == "water" else None
    coverage = ("full_lift_hold" if source == "full" else "late_lift_and_hold") if row["environment"] == "water" else "not_applicable"
    return {
        "lift_slip_mm": None if exact is None else 1000*exact, "lift_slip_lower_mm": 1000*lower, "lift_slip_upper_mm": 1000*upper,
        "lift_slip_source": label, "hold_slip_mm": 1000*stance_maximum(hold, np.array(relative(hold[0]))),
        "minimum_hold_rise_mm": 1000*(min(map(elevation, hold))-elevation(base)), "hold_s": len(hold)*FRAME_S,
        "float_event_s": upward, "float_detection": coverage,
    }


def force_metrics(preload, hold, width):
    def readings(frames, suffix):
        return np.array([[float(row[f"{finger}_{suffix}"]) for finger in FINGERS[:width]] for row in frames])

    before, held = readings(preload, "normal_n"), readings(hold, "normal_n")
    points = readings(hold, "points")
    values = {}
    for label, cut in (("three", 3), ("all", width)):
        prefix = label + "_"
        values[prefix + "preload_mean_n"] = float(before[:, :cut].sum(axis=1).mean())
        values[prefix + "hold_mean_n"] = float(held[:, :cut].sum(axis=1).mean())
        values[prefix + "hold_min_n"] = float(held[:, :cut].sum(axis=1).min())
    for i, finger in enumerate(FINGERS):
        values[finger + "_preload_mean_n"] = float(before[:, i].mean()) if i < width else None
        values[finger + "_hold_mean_n"] = float(held[:, i].mean()) if i < width else None
        values[finger + "_hold_min_n"] = float(held[:, i].min()) if i < width else None
        values[finger + "_hold_points_median"] = float(np.median(points[:, i])) if i < width else None
    values["all_fingers_three_points_frame_fraction"] = float(np.mean(np.all(points >= 3, axis=1)))
    values["five_finger_points_qualified"] = bool(width == 5 and np.min(np.median(points, axis=0)) >= 3)
    return values


def classify(row, motion):
    source, angle = row["instability"], float(row["max_rotation_lift_hold_deg"])
    prior_time = number(row, "instability_time_s")
    floating = motion["float_event_s"]
    if floating is not None and (source not in OBSERVED_EVENTS or prior_time is None or floating < prior_time):
        return "floated_up", floating, "observed_unsupported_rise"
    if source in ("rotated_out", "slipped"):
        return source, prior_time, "archived_full_trajectory_event"
    if source == "drifted" or motion["hold_slip_mm"] >= 5.0:
        return "unclassified", prior_time, "lateral_or_unresolved_displacement"
    if MINOR_FLOOR_DEG <= angle < u4.ROTATION_DEG:
        return "minor_rotation", None, "lift_hold_max_rotation"
    return "none", None, "no_qualified_event_in_available_evidence"


def weight(block, environment):
    cube = CUBES[block]
    density = WATER_DENSITY if environment == "water" else 0.0
    return (cube.density_kg_m3 - density) * cube.side_m ** 3 * 9.81


def summarize_trace(archive, row, frames):
    grasp, block, medium, level, repetition = key(row)
    width = 3 if grasp == "A" else 5
    if archive.layout == "full":
        heights = {block.name: z for block, z in zip(u4.BLOCKS, PICK_HEIGHTS_M, strict=True)}
        preload, hold, _ = trial_windows(frames, archive.lift_mm / 1000 + heights[block])
    else:
        column = "window" if archive.layout == "force_only" else "force_window"
        preload, hold = ([frame for frame in frames if frame[column] == name] for name in ("preload", "hold"))
    if len(preload) != 25 or len(hold) != 150:
        raise ValueError(f"Incomplete common 50 Hz force windows at {archive.name} {key(row)}")
    motion = motion_metrics(archive, row, frames, preload, width)
    failures = new_failures({"minimum_hold_rise_m": motion["minimum_hold_rise_mm"]/1000,
                             "hold_s": motion["hold_s"], "max_hold_motion_relative_to_wrist_m": motion["hold_slip_mm"]/1000})
    mode, time, mode_source = classify(row, motion)
    lower, upper = motion["lift_slip_lower_mm"], motion["lift_slip_upper_mm"]
    strict = None
    if failures or (lower is not None and lower >= 5.0):
        strict = False
    elif upper is not None and upper < 5.0:
        strict = True
    if "lift_command_m" in row and 1000*float(row["lift_command_m"]) != archive.lift_mm:
        raise ValueError("Stored lift command differs from the archive declaration")
    return {
        "archive": archive.name, "grasp": "A" if grasp == "A" else "B",
        "pad_type": "compliant" if grasp == "soft" else "rigid", "original_grasp": grasp,
        "block": block, "environment": medium, "approx_apparent_weight_n": weight(block, medium),
        "level": level, "interference_mm": number(row, "interference_mm"), "repetition": repetition,
        "start_x_mm": number(row, "start_x_mm"), "start_y_mm": number(row, "start_y_mm"),
        "start_yaw_deg": number(row, "start_yaw_deg"), "actual_lift_command_mm": archive.lift_mm,
        "primary_140mm": archive.lift_mm == MECHANICAL_LIFT_MM,
        "archived_success": row["success"] == "True", "unified_success": not failures,
        "strict_launch_and_hold_success": strict,
        "failure_reasons": "|".join(failures), "mode": mode, "mode_event_s": time, "mode_source": mode_source,
        "archived_instability": row["instability"], "max_rotation_lift_hold_deg": float(row["max_rotation_lift_hold_deg"]),
        "first_contact_loss_s": number(row, "first_contact_loss_s"), **motion, **force_metrics(preload, hold, width),
    }


def archived_trials(logs):
    result, fingerprints, frame_count = [], {}, {}
    for archive in ARCHIVES:
        folder = logs / archive.name
        table, trace = folder/"trials.csv", folder/archive.file
        with table.open(encoding="utf-8", newline="") as stream:
            rows = {key(row): row for row in csv.DictReader(stream)}
        if len(rows) != archive.count:
            raise ValueError(f"Incorrect number of unique trials in {archive.name}")
        fingerprints[archive.name] = {path.name: file_hash(path) for path in (table, trace)}
        seen, count = set(), 0
        with gzip.open(trace, "rt", encoding="utf-8", newline="") as stream:
            for identifier, records in groupby(csv.DictReader(stream), key):
                if identifier in seen:
                    raise ValueError(f"Noncontiguous duplicate frames at {archive.name} {identifier}")
                seen.add(identifier)
                frames = list(records)
                count += len(frames)
                result.append(summarize_trace(archive, rows[identifier], frames))
        if seen != set(rows):
            raise ValueError(f"Trial/trace join is incomplete in {archive.name}")
        frame_count[archive.name] = count
    result.sort(key=lambda row: (row["archive"], row["original_grasp"], row["block"], row["environment"],
                                 row["level"], row["repetition"]))
    return result, fingerprints, frame_count


def grouped_results(rows):
    conditions, levels = defaultdict(list), []
    for row in rows:
        conditions[(row["archive"], row["original_grasp"], row["block"], row["environment"])].append(row)
    groups = {}
    for key_parts, trial in sorted(conditions.items()):
        archive, grasp, block, medium = key_parts
        per_level = defaultdict(list)
        for row in trial:
            per_level[row["level"]].append(row)
        metadata = {k: trial[0][k] for k in ("archive", "grasp", "block", "environment", "pad_type",
                                               "approx_apparent_weight_n", "actual_lift_command_mm", "primary_140mm")}
        cells = []
        for level, values in sorted(per_level.items()):
            cell = metadata | {"level": level, "interference_mm": values[0]["interference_mm"],
                               "successes": sum(r["unified_success"] for r in values), "n": len(values)}
            cell["all_hold_min_n"] = min(r["all_hold_min_n"] for r in values)
            cell["three_hold_min_n"] = min(r["three_hold_min_n"] for r in values)
            cell["all_preload_mean_n"] = float(np.mean([r["all_preload_mean_n"] for r in values]))
            cell.update({f"{mode}_count": sum(row["mode"] == mode for row in values) for mode in MODES})
            cells.append(cell)
        levels.extend(cells)
        group = metadata | {"levels": cells, "n": len(trial),
                            "successes": sum(r["unified_success"] for r in trial), "outcome_modes": dict(Counter(r["mode"] for r in trial))}
        group["firth_all"] = group["firth_three"] = None
        if len(cells) == 8:
            repeats = cells[0]["n"]
            boot = np.random.default_rng(BOOTSTRAP_SEED).integers(0, repeats, size=(BOOTSTRAP_N, repeats))
            for subset in ("all", "three"):
                x = [dict(level=r["level"], repetition=r["repetition"], success=r["unified_success"],
                          preload_mean_n=r[f"{subset}_preload_mean_n"], hold_min_n=r[f"{subset}_hold_min_n"]) for r in trial]
                group["firth_" + subset], _ = fit_condition(cells, x, boot, repeats=repeats)
        groups["/".join(key_parts)] = group
    return groups, levels


def mode_regions(rows):
    bins = defaultdict(list)
    for row in rows:
        modes = [row["mode"]]
        if row["float_event_s"] is not None and row["mode"] != "floated_up":
            modes.append("floated_up")
        for mode in modes:
            if mode in OBSERVED_EVENTS:
                bins[(row["grasp"], row["pad_type"], row["block"], row["environment"], row["actual_lift_command_mm"], mode)].append(row)
    output = []
    for (grasp, pad, block, medium, lift, mode), same in sorted(bins.items()):
        output.append({"grasp": grasp, "pad_type": pad, "block": block, "environment": medium, "actual_lift_command_mm": lift,
                       "mode": mode, "apparent_weight_n": same[0]["approx_apparent_weight_n"], "records": len(same),
                       "archives": "|".join(sorted({r["archive"] for r in same})),
                       "hold_min_force_low_n": min(r["all_hold_min_n"] for r in same),
                       "hold_min_force_high_n": max(r["all_hold_min_n"] for r in same)})
    return output


def critical_rows(groups):
    output = []
    for name, group in groups.items():
        for subset in ("all", "three"):
            fit = group["firth_" + subset]
            if fit is None:
                continue
            row = {k: group[k] for k in ("archive", "grasp", "block", "environment", "pad_type", "approx_apparent_weight_n",
                                         "actual_lift_command_mm", "primary_140mm", "n")}
            row.update(group=name, force_subset=subset, status=fit["status"])
            for k in ("d50_mm", "f_crit_preload_n", "f_crit_hold_min_n"):
                q = fit[k]
                row[k] = q["estimate"]
                row[k+"_ci95_low"], row[k+"_ci95_high"] = q["ci95"] or (None, None)
            output.append(row)
    return output


def minima(critical):
    result = {}
    for grasp in ("A", "B"):
        points = sorted((r for r in critical if r["grasp"] == grasp and r["force_subset"] == "all" and
                         r["primary_140mm"] and r["pad_type"] == "rigid" and r["f_crit_hold_min_n"] is not None),
                        key=lambda r: r["approx_apparent_weight_n"])
        force = [r["f_crit_hold_min_n"] for r in points]
        interior = [points[i]["group"] for i in range(1, len(points)-1) if force[i] < min(force[i-1], force[i+1])]
        result[grasp] = {"lowest_observed": min(points, key=lambda r: r["f_crit_hold_min_n"]) if points else None,
                         "interior_local_minimum_groups": interior, "u_shape_supported": bool(interior)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, default=OUTPUT.parent)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    rows, hashes, frames = archived_trials(args.logs)
    groups, levels = grouped_results(rows)
    critical = critical_rows(groups)
    regions = mode_regions(rows)
    result = {
        "archived_trials": len(rows), "archived_frames": frames, "sources_sha256": hashes,
        "primary_lift_mm": MECHANICAL_LIFT_MM, "primary_140mm_trials": sum(row["primary_140mm"] for row in rows),
        "motion_coverage_by_archive": {archive.name: dict(Counter(r["lift_slip_source"] for r in rows if r["archive"] == archive.name))
                                       for archive in ARCHIVES},
        "float_evidence_coverage": dict(Counter(r["float_detection"] for r in rows)),
        "mode_counts": dict(Counter(r["mode"] for r in rows)),
        "threshold_definition": "Firth d50 followed by interpolation of pooled instantaneous holding minimum",
        "observed_minima_140mm_rigid": minima(critical),
        "groups": groups, "mode_regions": regions,
        "targeted_aluminum_comparison": json_file(args.output/"aluminum_contact.json"),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output/"unified_trials.csv", rows)
    write_csv(args.output/"unified_levels.csv", levels)
    write_csv(args.output/"critical.csv", critical)
    write_csv(args.output/"mode_regions.csv", regions)
    (args.output/"report.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("archived_trials", "primary_140mm_trials", "motion_coverage_by_archive",
                                            "float_evidence_coverage", "mode_counts", "observed_minima_140mm_rigid")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
