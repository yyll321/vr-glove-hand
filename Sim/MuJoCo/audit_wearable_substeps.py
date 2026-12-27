"""Audit every 1 ms of the same 5 ms WA100 commands without modifying Trial."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from assess_wearable import (ROOT, GloveOnly, Trial, fingerprint, load_paired, measure,
                             model_for, replay, stable_after)


def score(ticks, gap, force, terminal, release, threshold):
    """One row per physics step. Timestamps refer to the start of each step."""
    loaded = force > threshold
    hold = (ticks > release-750000) & (ticks < release)
    moving = ticks < terminal
    after = ticks >= release
    success = bool(loaded[hold].mean() >= .8 and 0 < np.median(gap[hold]) < 1.5)
    latency = None
    if np.any(loaded[(ticks >= release-100000) & (ticks < release)]):
        pos = stable_after((gap[after] >= 6) & ~loaded[after], n=100)
        if pos is not None:
            latency = int(ticks[after][pos]-release)//1000
    return dict(hit=success, total_ms=int(loaded.sum()), early_ms=int(loaded[moving].sum()),
                release_load_ms=int(loaded[after].sum()), clearance_ms=latency)


def inspect(rec, profile, mode, model):
    # Independent integration of identical controls. Reject any drift instead of
    # comparing two different physical trajectories.
    shadow = Trial(model, "free", profile)
    if shadow.substeps != 5 or not np.isclose(model.opt.timestep, .001):
        raise ValueError("This audit requires 1 ms physics")
    tips = tuple(sorted(model.geom(name).id for name in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    readings = []

    def follow(state):
        d = shadow.d
        d.ctrl[:] = state.d.ctrl
        for _ in range(state.substeps):
            mj.mj_step(model, d)
            readings.append(measure(model, d, tips))
        if not (np.array_equal(d.qpos, state.d.qpos) and np.array_equal(d.qvel, state.d.qvel)):
            raise RuntimeError("Substep replay diverged from the control trace")

    run = replay(rec, profile, mode, model, on_step=follow)
    gap, force = np.asarray(readings).T
    ticks = rec.t[0] + np.arange(len(gap))*1000
    pose, terminal, release = rec.events[0]
    valid = ticks < rec.events[1][2]
    values = {str(n): score(ticks[valid], gap[valid], force[valid], terminal, release, n)
              for n in (.005, .01, .02, .05, .1)}
    return dict(session=rec.name, mode=mode, pose=pose, h_ok=run["h_ok"],
                ticks=int(valid.sum()), peak_n=round(float(force[valid].max()), 6), thresholds=values)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("recordings", type=Path, nargs="+")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report path")
    snapshot = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    records = [r for folder in args.recordings for r in load_paired(folder, profile.role)]
    if len({r.name for r in records}) != len(records):
        raise ValueError("Duplicate segments")
    model = model_for("free")
    rows = []
    for mode in ("h-45", "anchored", "joint", "j-60"):
        group = [inspect(r, profile, mode, model) for r in records]
        for n in group[0]["thresholds"]:
            positive = [r["thresholds"][n] for r in group if r["pose"] == "touch"]
            negative = [r["thresholds"][n] for r in group if r["pose"] == "hover"]
            print(mode, n, "hits", sum(r["hit"] for r in positive),
                  "FP", sum(r["total_ms"] > 0 for r in negative),
                  "FP ms", sum(r["total_ms"] for r in negative), flush=True)
        rows.extend(group)
    if snapshot != fingerprint(args.profile):
        raise RuntimeError("Evaluation files changed during replay")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(dict(fingerprint=snapshot, audit_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                       reports=rows), output, separators=(",", ":"), allow_nan=False)


if __name__ == "__main__":
    main()
