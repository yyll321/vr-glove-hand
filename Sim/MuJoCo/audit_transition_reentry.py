"""Post-freeze counterfactual only. Audit a second simulated closure before release."""
import argparse
from pathlib import Path

import numpy as np

from assess_transition import (ROOT, GloveOnly, digest, evaluate, manifest, measure,
                               model_for, read_cases, summarize, write_report)
from wa100_transition import TransitionPinch


class ReentryCheck(TransitionPinch):
    """Veto recovery if both index angles have retreated far from H."""
    def __init__(self, axis, *, limit=1., grace_ms=400):
        if limit not in (.75, 1., 1.25):
            raise ValueError("Choose a registered distance")
        self.limit = limit
        self.vetoes = 0
        super().__init__(axis, grace_ms=grace_ms)

    def command(self, raw):
        waiting = self.pending
        target = super().command(raw)
        if waiting and not self.pending and self.reference is not None:
            retreat = (self.reference[2:] + np.asarray(raw)[[5, 6]])/self.scale[1:]
            if np.all(retreat > self.limit):
                self.vetoes += 1
                self.reset()
                return None
        return target


def bouts(loaded, n=20):
    """Ignore bounces. Require n consecutive samples to latch each edge."""
    active = False
    streak = count = 0
    for value in loaded:
        streak = streak+1 if bool(value) != active else 0
        if streak >= n:
            active = not active
            count += int(active)
            streak = 0
    return count


def audit_one(rec, predictor, model, limit, substeps):
    guard = None if limit is None else ReentryCheck(predictor.axis, limit=limit)
    tips = tuple(sorted(model.geom(n).id for n in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    release = rec.events[-2][2]
    trace = []

    def observe(state):
        if state.steps == 1 and guard is not None:
            state.pinch = guard  # pre-H only, isolated from other trials
        stamp = int(rec.t[0]) + (state.steps-1)*5000
        if rec.reference_us <= stamp < release:
            trace.append(measure(model, state.d, tips)[1] > .01)

    row = evaluate(rec, predictor, "k", model, substeps=substeps, on_step=observe)
    # The substep audit changes occupancy precision, not edge sampling.
    row.update(mode="k" if guard is None else f"veto-{limit:g}",
               vetoes=guard.vetoes if guard else 0, bouts_5ms=bouts(trace))
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--substeps", action="store_true")
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report")
    settings = manifest(args.profile)
    predictor = GloveOnly.load(args.profile)
    records = read_cases(args.folders, predictor.role)
    m = model_for("free")
    results = []
    for limit in ((None, 1.) if args.substeps else (None, .75, 1., 1.25)):
        rows = [audit_one(r, predictor, m, limit, args.substeps) for r in records]
        results.extend(rows)
        for name in ("paired", "transfer"):
            group = [r for r in rows if r["group"] == name]
            if not group:
                continue
            stats = summarize(group)
            print(name, group[0]["mode"], "hits", stats["hits"], "FP ms", stats["fp_ms"],
                  "vetoes", sum(r["vetoes"] for r in group),
                  "repeat load", sum(r["bouts_5ms"] > 1 for r in group),
                  "load during missed cues", sum(r["load_ms"] for r in group
                      if r["pose"] == "touch" and not r["hit"]), flush=True)
    if manifest(args.profile) != settings:
        raise RuntimeError("Controller changed")
    write_report(args.out, dict(manifest=settings, audit=digest(__file__),
                                sample_ms=1 if args.substeps else 5, rows=results))


if __name__ == "__main__":
    main()
