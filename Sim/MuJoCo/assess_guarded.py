"""Paired replay, release timing and ablations for experimental L. No live input."""
import argparse
from multiprocessing import Pool
from pathlib import Path

import mujoco as mj
import numpy as np

from assess_transition import (ROOT, GloveOnly, digest, evaluate, manifest, measure,
                               model_for, read_cases, stable_after, summarize, write_report)
from audit_transition_reentry import bouts
from diagnose_transition_offset import shifted, variants
from wa100_guarded import GuardedTransitionPinch


OPTIONS = {"l": {}, "l-absolute": dict(gate="absolute"), "l-relative": dict(gate="relative"),
           "l-veto": dict(gate="off"), "l-no-veto": dict(veto=False),
           "l-short": dict(grace_ms=200), "l-long": dict(grace_ms=600)}
DEFAULT = ("j-60", "k", "l")


def fingerprint(profile):
    here = Path(__file__).resolve()
    return dict(core=manifest(profile), mujoco=mj.__version__, files={
        f.name: digest(f) for f in (here, here.with_name("audit_transition_reentry.py"),
                                    here.with_name("diagnose_transition_offset.py"),
                                    here.parents[2]/"Tools/wa100_guarded.py")})


def motion_marker(rec, release, scale):
    """Offline only. Time to first sustained deviation from the pre-cue angles.

    A marker is neither intent nor a measurement of human reaction. Use the
    original packet clock and require >=50 ms of continuous observed movement.
    """
    t = rec.t
    x = rec.raw[:, [0, 2, 5, 6]]
    before = x[(t >= release-250000) & (t < release)]
    if len(before) < 4:
        return None
    center = np.median(before, axis=0)
    noise = np.percentile(abs(before-center), 90, axis=0)
    threshold = np.maximum(.25*scale, 4*noise)
    first = last = None
    for i in np.flatnonzero((t >= release) & (t < rec.events[-1][2])):
        if not np.any(abs(x[i]-center) > threshold):
            first = None
        elif first is None or t[i]-last > 100000:
            first = t[i]
        elif t[i]-first >= 50000:
            return int(first-release)//1000
        last = t[i]
    return None


def run_case(rec, profile, model, mode, substeps=False, lead=0, *, guard=None, observe=None):
    if mode in OPTIONS:
        guard = GuardedTransitionPinch(profile.axis, **OPTIONS[mode])
    tips = tuple(sorted(model.geom(n).id for n in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    h = rec.reference_us-lead*1000
    _, start, release = rec.events[-2]
    trace = []

    def step(state):
        if state.steps == 1 and guard is not None:
            state.pinch = guard  # before calibration, no shared controller state
        c = state.pinch
        trace.append((int(rec.t[0])+(state.steps-1)*5000, c.closed or c.joint_closed,
                      measure(model, state.d, tips)[1] > .01))
        if observe is not None:
            observe(state)

    row = evaluate(rec, profile, "k" if guard else mode, model, lead=lead,
                   substeps=substeps, on_step=step)
    ticks, latched, loaded = np.asarray(trace, dtype=np.int64).T
    window = (ticks >= h) & (ticks < release)
    after = (ticks >= release) & (ticks < rec.events[-1][2])
    off = marker = None
    if row["release_loaded"]:
        i = stable_after(latched[after] == 0, n=20)
        if i is not None:
            off = int(ticks[after][i]-release)//1000
        scale = np.array([24., -.45*profile.axis["delta_deg"], 18., 12.])
        marker = motion_marker(rec, release, scale)
    index = np.flatnonzero(window & (loaded > 0))
    row.update(mode=mode, lead_ms=lead, bouts=bouts(loaded[window]),
               pre_h_load_ms=int(loaded[ticks < h].sum())*5,
               first_load_ms=int(ticks[index[0]]-start)//1000 if index.size else None,
               marker_ms=marker, off_ms=off, checks=guard.starts if guard else 0,
               aborts=guard.aborts if guard else 0, vetoes=guard.vetoes if guard else 0)
    return row


def summary(rows):
    stats = summarize(rows)
    enabled = [r for r in rows if r["h_ok"]]
    missed = [r for r in enabled if r["pose"] == "touch" and not r["hit"]]
    releases = [r for r in rows if r["hit"] and r["off_ms"] is not None
                and r["clearance_ms"] is not None and r["marker_ms"] is not None]
    timing = [[r["marker_ms"], r["off_ms"], r["off_ms"]-r["marker_ms"],
               r["clearance_ms"]-r["off_ms"]] for r in releases]
    return dict(**stats, eligible=sum(r["pose"] == "touch" for r in enabled),
                eligible_negative=sum(r["negative_ms"] > 0 for r in enabled),
                miss_load_ms=sum(r["load_ms"] for r in missed),
                loaded_misses=sum(r["load_ms"] > 0 for r in missed),
                repeat=sum(r["bouts"] >= 2 for r in rows),
                motion_n=len(timing), motion_ms=np.median(timing, axis=0).tolist() if timing else None)


def batch(job):
    records, profile, mode, shift, substeps, lead = job
    model = model_for("free")
    rows = [run_case(shifted(rec, *shift), profile, model, mode, substeps, lead) for rec in records]
    groups = {key: summary([r for r in rows if r["group"] == key])
              for key in sorted({r["group"] for r in rows})}
    return dict(mode=mode, shift=shift, groups=groups, rows=rows)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--modes", nargs="+", choices=(*DEFAULT[:2], *OPTIONS), default=DEFAULT)
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--substeps", action="store_true")
    cli.add_argument("--lead-ms", type=int, choices=(0, 500, 1000), default=0)
    cli.add_argument("--stress", type=int, choices=(-5, 5), nargs="+")
    cli.add_argument("--episode", help="Exact episode name for a single-case audit")
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report")
    if len(set(args.modes)) != len(args.modes) or args.workers < 1:
        raise ValueError("Choose distinct modes and a positive worker count")
    snapshot = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    if args.episode:
        rec, = [r for r in records if r.name == args.episode]
        records = [rec]
    shifts = ([(0, 0, False)] if not args.stress else
              [item for delta in args.stress for item in variants(delta)])
    jobs = [(records, profile, mode, shift, args.substeps, args.lead_ms)
            for shift in shifts for mode in args.modes]
    results = []
    with Pool(min(args.workers, len(jobs))) as pool:
        for result in pool.imap(batch, jobs):
            results.append(result)
            print(result["shift"], result["mode"], {
                key: (s["hits"], s["fp_ms"], s["miss_load_ms"], s["repeat"])
                for key, s in result["groups"].items()}, flush=True)
    if fingerprint(args.profile) != snapshot:
        raise RuntimeError("A dependency changed during replay")
    write_report(args.out, dict(manifest=snapshot, force_ms=1 if args.substeps else 5,
                                edge_ms=5, workers=args.workers, results=results))


if __name__ == "__main__":
    main()
