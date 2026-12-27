"""Offline perturbation analysis for passive cap and free pen. No video, UDP or rendering."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from wearable_lab import Trial, trial, GloveOnly, ROOT
from wearable_scene import build, path_for, OBJECTS


def longest_ms(masks, pair):
    # Inputs are consecutive 5 ms samples. Other fingers invalidate an exclusive transfer.
    return 5 * max((sum(1 for _ in group) for key, group in groupby(masks) if key == pair), default=0)


def run(model, task, profile, sample, repeat, lock):
    role, t, raw = sample
    if role != profile.role:
        raise ValueError("Mismatched glove")
    state = Trial(model, task, profile, lock)
    masks = []
    angles = [0.]
    axial = []
    velocity = np.zeros(6)
    body = model.body("part").id
    # Match wearable_lab.replay's initial first-packet hold and 200 Hz input resampling.
    for k in range(int(t[-1]/.005)):
        i = max(0, int(np.searchsorted(t, k*.005, side="right"))-1)
        state.step(raw[i])
        if task == "cap":
            angles.append(state.angle)
        elif state.drop is None:
            masks.append(state.tip_mask)
            mj.mj_objectVelocity(model, state.d, mj.mjtObj.mjOBJ_BODY, body, velocity, 0)
            axis = state.d.body("part").xmat.reshape(3, 3)[:, 0]
            axial.append(float(np.rad2deg(velocity[:3] @ axis)*.005))
    result = state.result()
    result.update(task=task, repeat=repeat, friction=round(float(model.geom("workpiece").friction[0]), 4))
    if task == "cap":
        change = np.diff(angles)
        result.update(forward_deg=round(float(np.maximum(0., change).sum()), 2),
                      backdrive_deg=round(float(np.maximum(0., -change).sum()), 2),
                      net_turns=round(state.angle/360., 4))
    else:
        counts = Counter(masks)
        result.update(
            signed_axial_deg=round(sum(axial), 2),
            absolute_axial_travel_deg=round(sum(map(abs, axial)), 2),
            longest_pair_ms={str(p): longest_ms(masks, p) for p in (3, 6, 12, 24)},
            dominant_masks_ms={str(k): v*5 for k, v in counts.most_common(5)},
            next_required_mask=state.transfer[state.passed] if state.passed < len(state.transfer) else None)
    return result


def analyze(folder, profile, sweep, refine=False):
    rows = []
    for task in ("cap", "pen"):
        if sha256(path_for(task).read_bytes()).hexdigest() != OBJECTS[task][1]:
            raise ValueError("Unexpected local object mesh")
        m = build(task)
        friction = m.geom("workpiece").friction
        nominal = float(friction[0])
        recordings = [trial(folder, task, n) for n in (1, 2)]
        settings = [(1., 1)]
        if sweep:
            settings.extend([(.8, 1), (1.2, 1)])
        if refine:
            settings.append((1., 2))
        timestep = m.opt.timestep
        for factor, divisions in settings:
            friction[0] = nominal * factor
            m.opt.timestep = timestep/divisions
            for n, sample in enumerate(recordings, 1):
                for lock in ((False, True) if task == "cap" else (False,)):
                    result = run(m, task, profile, sample, n, lock)
                    result["factor"] = factor
                    result["physics_dt_s"] = m.opt.timestep
                    rows.append(result)
                    print(task, n, factor, result.get("wrist", "free"),
                          result.get("final_deg", result.get("ordered_pairs")), flush=True)
    return rows


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--sweep", action="store_true")
    cli.add_argument("--refine", action="store_true", help="Repeat nominal contact with half the physics timestep")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        cli.error("Choose a new output path")
    data = analyze(args.folder, GloveOnly.load(args.profile), args.sweep, args.refine)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(dict(mujoco=mj.__version__, recording=args.folder.name, results=data),
                  output, indent=2, allow_nan=False)
