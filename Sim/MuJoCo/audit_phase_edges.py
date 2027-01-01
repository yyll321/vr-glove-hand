"""Timing sensitivity of a selected cohort and independent 1 ms force edge counts."""
import argparse
from dataclasses import replace
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_phase import (ROOT, GloveOnly, PhasePinch, digest, fingerprint, model_for,
                          read_cases, score, write_report)
from audit_hold_failures import timeline
from audit_transition_reentry import bouts


def patterns(rec):
    """All five periodic loss origins and five batch origins. Never advance an arrival."""
    mask = (rec.t >= rec.reference_us) & (rec.t < rec.t[-1])
    ids = np.flatnonzero(mask)
    for i in range(5):
        keep = np.ones(len(rec.t), dtype=bool)
        keep[ids[i::5]] = False
        yield "drop", i, replace(rec, t=rec.t[keep], raw=rec.raw[keep]), 0
        t = rec.t.copy()
        t[mask] += (rec.reference_us+10000*i-t[mask]) % 50000
        t = np.minimum(t, rec.t[-1])
        keep = np.r_[np.diff(t) > 0, True]
        yield "batch", 10*i, replace(rec, t=t[keep], raw=rec.raw[keep]), 0
    for lead in range(0, 1001, 100):
        if rec.reference_us-1000*lead >= rec.reference_start_us+750000:
            yield "earlier", lead, rec, lead


def run_pattern(job):
    profile, label, value, rec, lead = job
    model = model_for("free")
    pair = {}
    for mode in ("m", "n"):
        r = score(rec, profile, model, mode, lead=lead)
        pair[mode] = {k: r[k] for k in ("h_ok", "lost_ms", "hit", "fp_ms", "load_ms",
                                        "bouts", "clearance_ms", "release_load_ms")}
    return dict(session=rec.name, pattern=label, value=value, **pair)


def spans(result, stop):
    """Contiguous pre-release spans, using the same time origin as the focus trace."""
    start = None
    runs = []
    for event in result["events"]:
        if event["ms"] >= stop:
            break
        if event["load"] and start is None:
            start = event["ms"]
        if not event["load"] and start is not None:
            runs.append([start, event["ms"]])
            start = None
    if start is not None:
        runs.append([start, stop])
    return runs


def edge(job):
    profile, rec = job
    model = model_for("free")
    pair = {}
    _, origin, release = rec.events[-2]
    # The first 1 ms sample at or after release ends the half-open pre-release interval.
    stop = int((rec.t[0]+((release-rec.t[0]+999)//1000)*1000-origin)//1000)
    for mode in ("m", "n"):
        guard = None if mode == "m" else PhasePinch(profile.axis)
        result = timeline(rec, profile, model, guard=guard)
        runs = spans(result, stop)
        lengths = [b-a for a, b in runs]
        if sum(lengths) != result["load_ms"]:
            raise RuntimeError("Force edge accounting disagrees with the physics samples")
        mask = np.zeros(stop-runs[0][0], bool) if runs else []
        for a, b in runs:
            mask[a-runs[0][0]:b-runs[0][0]] = True
        pair[mode] = dict(loaded=sum(lengths), longest=max(lengths, default=0),
                          bouts=bouts(mask, n=100), runs=runs)
    return dict(session=rec.name, **pair)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--patterns", type=str, nargs="+", help="Exact development episode names")
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose a new report")
    before = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    recs = {r.name: r for r in read_cases(args.folders, profile.role)}
    with Pool(args.workers) as pool:
        if args.patterns:
            jobs = [(profile, *item) for key in args.patterns for item in patterns(recs[key])]
            results = pool.map(run_pattern, jobs, chunksize=1)
        else:
            results = pool.map(edge, [(profile, r) for r in recs.values()], chunksize=1)
    if before != fingerprint(args.profile):
        raise RuntimeError("Changes during playback")
    write_report(args.out, dict(signature=before, sources={f.name: digest(f) for f in
                                (Path(__file__), Path(__file__).with_name("audit_hold_failures.py"))},
                                force_ms=1, rows=results))
    print(len(results), "paired comparisons", args.out)


if __name__ == "__main__":
    main()
