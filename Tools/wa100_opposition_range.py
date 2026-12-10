"""Calibrate WA100 opposition reach using full sweeps and independent bend holds."""

import argparse
from collections import defaultdict
import copy
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from wa100_glove_fit import TRAVEL_DEGREES, distance, evaluate_free, median_vector

HOLD_SECONDS = 3


def percentile(values, fraction):
    ordered = sorted(values)
    offset = (len(ordered) - 1) * fraction
    lower = int(offset)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (offset - lower)


def load_holds(folder, profile, protocol, poses, include_approach=False):
    status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    if status["protocol"] != protocol or status["state"] != "complete":
        raise ValueError(f"Complete the {protocol} capture in {folder}.")
    capture = folder / "capture.jsonl"
    groups = defaultdict(list)
    with capture.open(encoding="utf-8-sig") as stream:
        for row in map(json.loads, stream):
            if (row["role"], row["side"]) != (profile["role"], profile["side"]):
                raise ValueError("Both captures must use the glove role and side in the active profile.")
            angles = [float(row["raw"][channel]) for channel in profile["channels"]]
            if not all(map(math.isfinite, angles)):
                raise ValueError("Capture has a non-finite angle.")
            groups[row["take"], row["pose"]].append((float(row["t_s"]), angles))

    takes = sorted({take for take, _ in groups})
    if len(takes) < 2:
        raise ValueError("Repeat the required holds at least twice.")
    result = {}
    for take in takes:
        held = {}
        for pose in poses:
            complete = groups[take, pose]
            window = [angles for stamp, angles in complete if complete[-1][0] - stamp <= HOLD_SECONDS]
            if len(window) < 24:
                raise ValueError(f"Take {take} has too few stable samples for {pose}.")
            held[pose] = window
        neutral = median_vector(held["open"])
        for pose, window in held.items():
            vectors = [row for _, row in groups[take, pose]] if include_approach and pose != "open" else window
            result[take, pose] = [[angle - reference for angle, reference in zip(row, neutral)]
                                  for row in vectors]
    with capture.open("rb") as stream:
        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    return result, fingerprint


def commands(model, rows):
    return [[TRAVEL_DEGREES * angle for angle in evaluate_free(model, row)] for row in rows]


def stats(values):
    return {
        "p05_deg": percentile(values, .05),
        "median_deg": median(values),
        "p95_deg": percentile(values, .95),
        "max_deg": max(values),
    }


def reference_vectors(groups, scale, neutral):
    representatives = []
    for source in groups:
        relative = [[value - zero for value, zero in zip(row, neutral)] for row in source]
        representatives.append(median_vector(relative))
        for row in relative:
            if min(distance(row, known, scale) for known in representatives) > .030:
                representatives.append(row)
    return [{"values": row} for row in representatives]


def fit(profile, reach_path, flex_path, combined_path):
    if profile.get("continuousReady") is not True or profile.get("useLiveNeutral") is not True:
        raise ValueError("Choose an accepted profile that measures the live open-hand reference.")
    base = copy.deepcopy(profile["free"])
    base.pop("oppositionRange", None)
    reach, reach_hash = load_holds(reach_path, profile, "opposition_range", ("open", "opposition", "index_pinch"))
    flex, flex_hash = load_holds(flex_path, profile, "isolated_flex", ("open", "thumb_flex"))
    combined, combined_hash = load_holds(combined_path, profile, "focused", ("open", "thumb_both"))
    traces = {("reach", *key): rows for key, rows in reach.items()}
    traces.update({("flex_control", *key): rows for key, rows in flex.items()})
    traces.update({("combined_reference", *key): rows for key, rows in combined.items() if key[1] == "thumb_both"})
    old = {key: commands(base, rows) for key, rows in traces.items()}

    opposed = [rows for key, rows in old.items() if key[2] == "opposition"]
    full_groups = [[row[0] for row in rows] for rows in opposed]
    opened = [row[0] for key, rows in old.items() if key[2] == "open" for row in rows]
    bend = [row for key, rows in old.items() if key[2] == "thumb_flex" for row in rows]
    open_deadband = percentile(opened, .99) + .5
    bend_leak = max(0., percentile([row[0] for row in bend], .99) + .5 - open_deadband)
    bend_start = percentile([row[1] for rows in opposed for row in rows], .99)
    bend_end = percentile([row[1] for row in bend], .05)
    full = median(percentile(group, .10) for group in full_groups)
    uncertainty = max(percentile(group, .90) - percentile(group, .10) for group in full_groups)
    enough_span = full - open_deadband >= max(5., 2 * uncertainty) and bend_end - bend_start >= 3.

    report = dict(status="needs_review", capture_sha256=reach_hash, flex_control_sha256=flex_hash,
                  combined_reference_sha256=combined_hash,
                  scope="Current glove and fit to these holds. Live retest uses a new movement.",
                  exclusion="Flexion immediately following opposition in the reach capture is not used.",
                  stable_hold_seconds=HOLD_SECONDS, isolated_flex_confirmed=True,
                  before=[dict(capture=source, take=take, pose=pose, yaw=stats([row[0] for row in rows]))
                          for (source, take, pose), rows in old.items()])
    report["range"] = dict(enabled=True, fullInputDegrees=full, openDeadbandDegrees=open_deadband,
                           flexionStartDegrees=bend_start, flexionEndDegrees=bend_end, flexionLeakDegrees=bend_leak)
    if not enough_span:
        report["reason"] = "The opposition and isolated bend holds do not provide enough separation."
        return None, report

    known_angles = [row for capture in (reach, flex) for group in capture.values() for row in group]
    thumb_channels = {profile["side"] + str(index) for index in range(4)}
    if sum(channel in thumb_channels for channel in profile["channels"]) < 2:
        raise ValueError("The profile needs the thumb angle channels.")
    scale = [1. / max(10., max(column) - min(column)) if name in thumb_channels else 0.
             for name, column in zip(profile["channels"], zip(*known_angles))]
    report["range"].update(matchRadius=.035, matchScale=scale,
                           isolatedFlexion=reference_vectors(
                               [rows for key, rows in flex.items() if key[1] == "thumb_flex"], scale, base["neutral"]),
                           combinedThumb=reference_vectors(
                               [rows for key, rows in combined.items() if key[1] == "thumb_both"], scale, base["neutral"]))
    flex_path_rows, _ = load_holds(flex_path, profile, "isolated_flex", ("open", "thumb_flex"), include_approach=True)
    # Keep the existing opposition fit on steady holds. The runtime index
    # model additionally needs the leakage observed during thumb movement.
    leak_scale = [{profile["side"] + "5": .004, profile["side"] + "6": .007}.get(name, s)
                  for name, s in zip(profile["channels"], scale, strict=True)]
    report["range"]["indexLeakScale"] = leak_scale
    report["range"]["indexLeakTrajectory"] = reference_vectors(
        [rows for key, rows in flex_path_rows.items() if key[1] == "thumb_flex"], leak_scale, base["neutral"])
    fitted = copy.deepcopy(profile)
    fitted["free"] = dict(base, oppositionRange=report["range"])
    fitted["oppositionRangeCaptureSha256"] = reach_hash
    fitted["oppositionRangeFlexControlSha256"] = flex_hash
    fitted["oppositionRangeCombinedReferenceSha256"] = combined_hash
    after = {key: commands(fitted["free"], rows) for key, rows in traces.items()}
    other_error = max(abs(a - b) for key, frames in old.items() for before, revised in zip(frames, after[key])
                      for a, b in zip(before[1:], revised[1:]))
    report["after"] = [
        dict(capture=source, take=take, pose=pose, yaw=stats([row[0] for row in rows]),
             flexion=stats([row[1] for row in rows]), index=stats([row[2] for row in rows]))
        for (source, take, pose), rows in after.items()
    ]
    report["max_other_axis_change_deg"] = other_error
    mixed_median_loss = max(median(row[0] for row in old[key]) - median(row[0] for row in after[key])
                            for key in old if key[2] == "thumb_both")
    report["max_combined_hold_median_loss_deg"] = max(0., mixed_median_loss)
    report["checks"] = {
        "moderate_jitter_at_full_input": enough_span,
        "full_opposition_median_at_least_80_deg": all(item["yaw"]["median_deg"] >= 80
                                                     for item in report["after"] if item["pose"] == "opposition"),
        "open_and_pure_flex_p95_at_most_1_deg": all(item["yaw"]["p95_deg"] <= 1
                                                   for item in report["after"] if item["pose"] in ("open", "thumb_flex")),
        "combined_thumb_median_loss_at_most_2_deg": mixed_median_loss <= 2.,
        "other_axes_identical": other_error == 0.,
    }
    if not all(report["checks"].values()):
        report["reason"] = "The revised mapping did not pass the recorded control checks."
        return None, report
    report["status"] = "recorded_holds_pass"
    return fitted, report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--profile", required=True, type=Path)
    cli.add_argument("--reach-capture", required=True, type=Path)
    cli.add_argument("--flex-control", required=True, type=Path)
    cli.add_argument("--combined-reference", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path, help="Write a report and a new profile here.")
    args = cli.parse_args()
    profile = json.loads(args.profile.read_text(encoding="utf-8-sig"))
    result, report = fit(profile, args.reach_capture, args.flex_control, args.combined_reference)
    args.output.mkdir(parents=True, exist_ok=True)
    if result is not None:
        candidate = args.output / "profile-opposition-range.tmp"
        candidate.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        candidate.replace(args.output / "profile-opposition-range.json")
    (args.output / "opposition_range_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    range_info = {name: value for name, value in report["range"].items() if isinstance(value, (bool, float, int))}
    print(json.dumps({"status": report["status"], "range": range_info,
                      "checks": report.get("checks"), "reason": report.get("reason")}))
    return int(result is None)


if __name__ == "__main__":
    raise SystemExit(main())
