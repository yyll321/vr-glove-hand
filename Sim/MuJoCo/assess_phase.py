"""Development-only N comparisons with the original K/L/M scoring and physics."""
import argparse
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_sampled import (ROOT, PRIMARY, GloveOnly, ReplayClock, conditions, digest,
                            model_for, read_cases, run_case, score as prior_score,
                            signature, summary, write_report)
from wa100_phase import PhasePinch

OPTIONS = {"n": {}, "n-settle": dict(exchange=False), "n-exchange": dict(settle=False),
           "n-single": dict(corroborate=False), "n-off": dict(settle=False, exchange=False),
           "n-200": dict(dwell_ms=200), "n-400": dict(dwell_ms=400),
           "n-20": dict(margin=.2), "n-30": dict(margin=.3)}


def fingerprint(profile):
    here = Path(__file__).resolve()
    return dict(parent=signature(profile), files={f.name: digest(f) for f in
                (here, here.with_name("phase_lab.py"), here.parents[2]/"Tools/wa100_phase.py")})


def score(rec, profile, model, mode, *, lead=0, substeps=True):
    if mode in PRIMARY:
        return prior_score(rec, profile, model, mode, lead=lead, substeps=substeps)
    guard = PhasePinch(profile.axis, **OPTIONS[mode])
    row = run_case(rec, profile, model, mode, substeps, lead, guard=guard,
                   observe=ReplayClock(rec, guard))
    _, start, release = rec.events[-2]
    row.update(entries=[[(int(t)-start)//1000, name] for t, name in guard.entries],
               expired=guard.expired, withdrawals=guard.withdrawals,
               cue_s=round((release-start)/1e6), max_gap_us=int(np.max(np.diff(rec.t))))
    return row


def evaluate_group(job):
    mode, label, items, profile = job
    model = model_for("free")
    rows = [score(s, profile, model, mode, lead=lead) for s, lead in items]
    stats = summary(rows)
    print(mode, label, stats["hits"], stats["eligible"], "lost", stats["lost"],
          "FP/miss/release/repeat", stats["fp_ms"], stats["miss_load_ms"],
          stats["missed_release_ms"], stats["repeat"], flush=True)
    return dict(mode=mode, condition=label, stats=stats, rows=rows)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--suite", choices=("normal", "cross", "preview", "transport", "offset"),
                     default="normal")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--episode")
    cli.add_argument("--modes", nargs="+", choices=(*PRIMARY, *OPTIONS), default=["m", "n"])
    cli.add_argument("--workers", type=int, default=1)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report")
    if args.workers < 1 or len(set(args.modes)) != len(args.modes):
        raise ValueError("Require positive workers and distinct modes")
    before = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    if args.episode:
        rec, = [s for s in records if s.name == args.episode]
        records = [rec]
    jobs = [(mode, label, items, profile)
            for label, items in conditions(records, profile, args.suite) for mode in args.modes]
    with Pool(min(len(jobs), args.workers)) as pool:
        results = pool.map(evaluate_group, jobs, chunksize=1)
    if before != fingerprint(args.profile):
        raise RuntimeError("Replay dependency changed")
    write_report(args.out, dict(signature=before, suite=args.suite, attempts=len(records),
                                force_ms=1, edge_ms=5, results=results))


if __name__ == "__main__":
    main()
