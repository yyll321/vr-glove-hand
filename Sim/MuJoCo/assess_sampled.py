"""Offline M comparison. Disturb only packet arrival, never cue labels or source files."""
import argparse
from dataclasses import replace
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_guarded import (ROOT, GloveOnly, digest, model_for, read_cases, run_case,
                            summary, write_report)
from audit_guarded_session import files
from audit_transition_timing import preview_lead
from diagnose_transition_offset import shifted
from sampled_lab import ReplayClock
from wa100_sampled import SampledPinch

SAMPLED = {"m": {}, "m-strict": dict(hysteresis=False), "m-no-retreat": dict(withdraw=False),
           "m-forget": dict(forget_on_gap=True), "m-double": dict(packet_return=False)}
PRIMARY = ("k", "l", "m")


def signature(profile):
    here = Path(__file__).resolve()
    return dict(parent=files(profile), sources={f.name: digest(f) for f in
                (here, here.with_name("sampled_lab.py"), here.parents[2]/"Tools/wa100_sampled.py")})


def perturb(rec, name):
    """Keep the common calibration history and endpoint. No advance of any reading."""
    if name == "fixed":
        return rec
    eligible = np.flatnonzero((rec.t >= rec.reference_us) & (rec.t < rec.t[-1]))
    if name == "drop":
        keep = np.ones(len(rec.t), dtype=bool)
        keep[eligible[4::5]] = False
        result = replace(rec, t=rec.t[keep], raw=rec.raw[keep])
    elif name == "batch":
        times = rec.t.copy()
        age = times[eligible]-rec.reference_us
        times[eligible] += (-age) % 50000
        times = np.minimum(times, rec.t[-1])
        # Identical arrival timestamp, no intervening integration: last packet wins.
        keep = np.r_[np.diff(times) > 0, True]
        result = replace(rec, t=times[keep], raw=rec.raw[keep])
    else:
        raise ValueError("Unknown transport condition")
    if np.min(np.diff(result.t)) <= 0 or np.max(np.diff(result.t)) >= 200000:
        raise ValueError("Invalid packet order or disconnected stream")
    return result


def score(rec, profile, model, mode, *, lead=0, substeps=True):
    guard = SampledPinch(profile.axis, **SAMPLED[mode]) if mode in SAMPLED else None
    clock = ReplayClock(rec, guard) if guard is not None else None
    row = run_case(rec, profile, model, mode, substeps, lead, guard=guard, observe=clock)
    row.update(expired=guard.expired if guard else 0, withdrawals=guard.withdrawals if guard else 0,
               cue_s=round((rec.events[-2][2]-rec.events[-2][1])/1e6),
               max_gap_us=int(np.max(np.diff(rec.t))))
    return row


def evaluate_group(job):
    mode, label, items, profile, substeps = job
    model = model_for("free")
    rows = [score(s, profile, model, mode, lead=lead, substeps=substeps) for s, lead in items]
    stats = summary(rows)
    print(mode, label, stats["hits"], stats["eligible"], "lost", stats["lost"],
          "FP/miss/release/repeat", stats["fp_ms"], stats["miss_load_ms"],
          stats["missed_release_ms"], stats["repeat"], flush=True)
    return dict(mode=mode, condition=label, stats=stats, rows=rows)


def conditions(records, profile, suite):
    if suite == "cross":
        rec, = records
        lead = preview_lead(rec, profile)
        if lead is None:
            raise ValueError("No reference hint")
        leads = sorted({0, *[lead+d for d in (-100, -50, 0, 50, 100) if 0 <= lead+d <= 1000]})
        for delta, clip in ((0, False), (-5, False), (-5, True), (5, False), (5, True)):
            yield f"r02_{delta}_{int(clip)}", [(shifted(rec, delta, delta, clip), b) for b in leads]
    elif suite == "preview":
        selected = [(r, preview_lead(r, profile)) for r in records]
        offered = [(r, b) for r, b in selected if b is not None]
        if not offered:
            raise ValueError("No eligible prompts")
        yield "first", offered
    elif suite == "offset":
        for delta in (-5, 5):
            for clip in (False, True):
                yield f"r02_{delta}_{int(clip)}", [(shifted(r, delta, delta, clip), 0) for r in records]
    else:
        for condition in (("drop", "batch") if suite == "transport" else ("fixed",)):
            for group in ("paired", "transfer"):
                trials = [(perturb(r, condition), 0) for r in records
                          if (r.source == "paired") == (group == "paired")]
                if trials:
                    yield condition+"_"+group, trials


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--suite", choices=("normal", "cross", "preview", "transport", "offset"),
                     default="normal")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--episode")
    cli.add_argument("--modes", nargs="+", choices=(*PRIMARY[:2], "l-absolute", *SAMPLED),
                     default=PRIMARY)
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--coarse", action="store_true", help="5 ms force sampling for exploration")
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report")
    if args.workers < 1 or len(set(args.modes)) != len(args.modes):
        raise ValueError("Require positive workers and distinct modes")
    before = signature(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    if args.episode:
        rec, = [s for s in records if s.name == args.episode]
        records = [rec]
    jobs = [(mode, label, items, profile, not args.coarse)
            for label, items in conditions(records, profile, args.suite) for mode in args.modes]
    with Pool(min(len(jobs), args.workers)) as pool:
        results = pool.map(evaluate_group, jobs, chunksize=1)
    if before != signature(args.profile):
        raise RuntimeError("Replay dependency changed")
    write_report(args.out, dict(signature=before, suite=args.suite, attempts=len(records),
                                force_ms=5 if args.coarse else 1, edge_ms=5, results=results))


if __name__ == "__main__":
    main()
