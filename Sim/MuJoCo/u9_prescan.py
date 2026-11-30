"""Verify the lowest and highest levels on independent engineering poses."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from u7_history import json_file
from u7_scene import digest
from u7_trials import measure_trial, validate_scan
from u9_scene import OUTPUT, PLANS, PROTOCOL, abs_variant, active_fingers, bundle_for


PILOT_OFFSETS = ((0., 0., 0.), (0.00055, -0.00042, 1.1), (-0.00055, 0.00042, -1.1))
MEDIA = ("air", "water")


def inspect_trial(task):
    variant, medium, level, offset = task
    grasp, block = variant["grasp"], variant["block"]
    soft = variant.get("settings") is not None
    result, _, _, _ = measure_trial(grasp, block, medium, 1, offset, level, variant["preshape_deg"],
                                     bundle_for(variant), soft_layer=soft)
    return {
        "grasp": grasp, "block": block, "environment": medium, "level": level["level"], "offset": offset,
        "interference_mm": level["interference_mm"], "success": result["success"],
        "points_qualified": result["points_qualified"], "mode": result["instability"],
        "hold_minimum_rise_mm": 1000*result["minimum_hold_rise_m"],
        "hold_slip_mm": 1000*result["max_hold_motion_relative_to_wrist_m"],
        "hold_layer_compression_mm": 1000*result["hold_layer_compression_m"] if soft else None,
        "hold_point_medians": [result[f"hold_{finger}_points_median"] for finger in active_fingers(grasp)],
        "hold_min_n": result["hold_min_n"], "preload_n": result["preload_mean_n"],
        "hold_all_three_points_fraction": result["hold_all_three_points_fraction"],
    }


def prescan(suite, variants, workers):
    jobs = []
    for variant in variants:
        validate_scan(variant["preshape_deg"], variant["levels"])
        for medium in MEDIA:
            for level in variant["levels"]:
                offsets = PILOT_OFFSETS if level["level"] in (1, 8) else PILOT_OFFSETS[:1]
                jobs.extend((variant, medium, level, offset) for offset in offsets)
    with ProcessPoolExecutor(max_workers=workers) as executor:
        observations = list(executor.map(inspect_trial, jobs))
    checks = {}
    for variant in variants:
        grasp = variant["grasp"]
        for medium in MEDIA:
            selected = [r for r in observations if r["grasp"] == grasp and r["environment"] == medium]
            low, high = ([r for r in selected if r["level"] == level] for level in (1, 8))
            checks[f"{grasp}/{variant['block']}/{medium}"] = {
                "lowest_failed": all(not r["success"] for r in low),
                "highest_succeeded": all(r["success"] for r in high),
                "highest_all_points_qualified": all(r["points_qualified"] for r in high)
                if variant.get("settings") is not None else None,
                "lowest_successes": sum(r["success"] for r in low), "highest_successes": sum(r["success"] for r in high),
                "verified_rows_at_each_endpoint": len(low),
            }
    result = {
        "suite": suite, "variants": variants, "prescan_checks": checks, "prescan_trials": observations,
        "passed": all(x["lowest_failed"] and x["highest_succeeded"] for x in checks.values()),
        "protocol_sha256": digest(PROTOCOL.read_text(encoding="utf-8")),
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=PLANS, required=True)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--workers", type=int, default=6, choices=range(1, 9))
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    if args.suite == "abs":
        variants = [abs_variant()]
    else:
        if args.candidates is None:
            parser.error("--candidates is required for a steel calibration")
        variants = json_file(args.candidates)["variants"]
    result = prescan(args.suite, variants, args.workers)
    encoded = json.dumps(result, indent=2, allow_nan=False) + "\n"
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT/f"{args.suite}_prescan.json").write_text(encoded, encoding="utf-8")
    print(json.dumps(result["prescan_checks"], ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit("The proposed levels did not bracket mechanical success on independent starts")
    if args.freeze:
        PLANS[args.suite].write_text(encoded, encoding="utf-8")


if __name__ == "__main__":
    main()
