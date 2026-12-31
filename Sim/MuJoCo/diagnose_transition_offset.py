"""Localize zero-point failures of frozen K. All synthetic shifts start before H."""
import argparse
from dataclasses import replace
from pathlib import Path

import numpy as np

from assess_transition import (ROOT, GloveOnly, digest, evaluate, manifest, measure,
                               model_for, read_cases, write_report)
from wa100_transition import TransitionPinch


def shifted(rec, r0, r2, clip):
    """Raw angles, prior to filtering. Limits are observed extrema, not device specs."""
    raw = rec.raw.copy()
    raw[:, [0, 2]] += (r0, r2)
    if clip:
        raw[:, [0, 2]] = np.clip(raw[:, [0, 2]], [-60., -60.], [0., 19.])
    return replace(rec, raw=raw)


def variants(delta):
    for clip in (False, True):
        for a, b in ((delta, 0), (0, delta), (delta, delta)):
            yield a, b, clip


def trajectory(rec, profile, model):
    h = rec.reference_us
    probe = TransitionPinch(profile.axis)
    if not probe.calibrate("H", rec.raw[(rec.t >= h-750000) & (rec.t < h)]):
        raise ValueError("This diagnostic requires a valid fixed H")
    ref = probe.reference
    entry = probe.threshold*probe.scale[0]
    start = rec.events[-2][1]
    tips = tuple(sorted(model.geom(k).id for k in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    data = []

    def audit(state):
        tick = int(rec.t[0])+(state.steps-1)*5000
        if tick < h:
            return
        c = state.pinch
        x = -state.last[[0, 2, 5, 6]]
        d = x-ref
        absolute = x[0] < min(8., .6*ref[0])
        relative = d[0] < -18 and d[3] < -3
        mm, force = measure(model, state.d, tips)
        data.append([(tick-start)/1000, x[0], *d, absolute, relative, d[1] >= entry,
                     c.reference is None, c.away, c.pending, c.recovered, c.down, c.up,
                     c.joint_down, c.joint_up, c.inhibit_joint, c.closed or c.joint_closed,
                     *state.cmd[:3], mm, force, force > .01])

    row = evaluate(rec, profile, "k", model, on_step=audit, substeps=True)
    summary = dict(reference=ref.round(5).tolist(), entry=round(float(entry), 5),
                   flex_floor=min(8., .6*float(ref[0])), physics=row)
    return np.asarray(data), summary


def differences(base, trace):
    """Report predicate, state, actuator and load divergence separately (5 ms grid)."""
    if not np.array_equal(base[:, 0], trace[:, 0]):
        raise RuntimeError("Mismatched time grid")

    def index(mask):
        where = np.flatnonzero(mask)
        return int(where[0]) if where.size else None

    def at(mask):
        i = index(mask)
        return float(trace[i, 0]) if i is not None else None

    unequal = abs(base-trace) > 1e-7
    i = index(unequal[:, 9:19].any(1))
    state = None
    if i is not None:
        labels = ("flex", "df", "dr", "dp", "dd", "absolute", "relative", "entry",
                  "lost", "away", "pending", "recovered", "down", "up", "weak_down",
                  "weak_up", "inhibit", "closed")
        state = [dict(zip(labels, a[i, 1:19].round(5).tolist())) for a in (base, trace)]
    return dict(
        first_ms=dict(relative_input=at(unequal[:, 2:6].any(1)),
                      absolute_guard=at(unequal[:, 6]), state=at(unequal[:, 9:19].any(1)),
                      command=at(unequal[:, 19:22].any(1)), load=at(unequal[:, 24])),
        at_first_state=state,
        events_ms={name: at(trace[:, j] > 0) for j, name in
                   ((6, "absolute"), (7, "relative"), (8, "entry"), (9, "lost"),
                    (11, "wait"), (18, "closed"), (24, "loaded"))})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--episode", required=True)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    snapshot = manifest(args.profile)
    profile = GloveOnly.load(args.profile)
    rec, = [s for s in read_cases([args.folder], profile.role) if s.name == args.episode]
    model = model_for("free")
    base, original = trajectory(rec, profile, model)
    rows = []
    for a, b, clip in [(0, 0, False), *variants(5), *variants(-5)]:
        trace, report = ((base, original) if a == b == 0 else
                         trajectory(shifted(rec, a, b, clip), profile, model))
        events = differences(base, trace)
        rows.append(dict(r0=a, r2=b, clip=clip, **report, **events))
        print(a, b, clip, report["physics"]["hit"], events["first_ms"], events["events_ms"])
    if snapshot != manifest(args.profile):
        raise RuntimeError("Changed controller or model")
    write_report(args.out, dict(manifest=snapshot, audit=digest(__file__), rows=rows,
                                time_origin="touch cue (ms)", edge_ms=5, force_ms=1))


if __name__ == "__main__":
    main()
