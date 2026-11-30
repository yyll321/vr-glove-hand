"""Run the frozen eight-level U9 plans with the U7 simulation and logger."""

import argparse
import json
from pathlib import Path

import mujoco as mj
import numpy as np

import u4_trials as u4
from u6_stats import REPEATS
from u7_history import file_hash, json_file
from u7_trials import LIFT_M, collect_trials, measure_trial, validate_scan
from u9_prescan import MEDIA
from u9_scene import OUTPUT, PLANS, PROTOCOL, bundle_for


def execute(job):
    variant, medium, repetition, offset, level = job
    layer = variant["settings"] is not None
    row, trace, windows, cells = measure_trial(
        variant["grasp"], variant["block"], medium, repetition, offset, level, variant["preshape_deg"],
        bundle_for(variant), soft_layer=layer)
    row["pad_type"] = "soft" if layer else "rigid"
    return row, trace, windows, cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=PLANS, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    args = parser.parse_args()
    output = args.output or OUTPUT / args.suite
    plan_path = PLANS[args.suite]
    plan = json_file(plan_path)
    if not plan["passed"]:
        raise ValueError("The engineering endpoints have not bracketed success")
    weights = {}
    for variant in plan["variants"]:
        validate_scan(variant["preshape_deg"], variant["levels"])
        world, hand, blocks = bundle_for(variant)
        value = u4.weight_check(world, hand + blocks)
        if not all(x["pass"] for above in value.values() for x in above.values()):
            raise ValueError("A U9 fixture failed the static weight check")
        weights[f"{variant['grasp']}/{variant['block']}"] = value
    bounds = np.array(u4.START_TOLERANCE)
    offsets = np.random.default_rng(u4.SEED).uniform(-bounds, bounds, size=(REPEATS, 3))
    requests = [
        (variant, medium, repeat, tuple(offset), variant["levels"][level])
        for level in range(8) for repeat, offset in enumerate(offsets, 1)
        for variant in plan["variants"] for medium in MEDIA
    ]
    records = collect_trials(requests, execute, output, args.suite, args.workers)
    run = {
        "status": "complete", "suite": args.suite, "n": len(records), "lift_command_m": LIFT_M,
        "mujoco_version": mj.__version__, "physics_steps": sum(row["physics_steps"] for row in records),
        "weights": weights, "scan_sha256": file_hash(plan_path), "protocol_sha256": file_hash(PROTOCOL),
    }
    (output/"run.json").write_text(json.dumps(run, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(f"Saved {len(records)} trials in {output}", flush=True)


if __name__ == "__main__":
    main()
