"""One-case physics verification for each removed approach packet and one H choice."""
import argparse
from dataclasses import replace
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_sampled import (ROOT, GloveOnly, digest, model_for, read_cases, score,
                            shifted, signature, write_report)
from audit_transition_timing import preview_lead


def removal(job):
    s, profile, name, lead, i = job
    rec = replace(s, t=np.delete(s.t, i), raw=np.delete(s.raw, i, axis=0))
    row = score(rec, profile, model_for("free"), name, lead=lead)
    return dict(removed_ms=int(s.t[i]-s.events[-2][1])//1000, mode=name, lead_ms=lead,
                **{k: row[k] for k in ("hit", "fp_ms", "bouts", "mm", "hold_load",
                                        "load_ms", "release_load_ms", "clearance_ms",
                                        "waiting_ms", "first_load_ms", "lost_ms")})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--episode", required=True)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--offset", type=int, nargs=2, required=True, metavar=("R0", "R2"))
    cli.add_argument("--clip", action="store_true")
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose a new report")
    before = signature(args.profile)
    profile = GloveOnly.load(args.profile)
    rec, = [r for r in read_cases([args.folder], profile.role) if r.name == args.episode]
    first = preview_lead(rec, profile)
    if first is None:
        raise ValueError("No first STEADY")
    s = shifted(rec, *args.offset, args.clip)
    start = s.events[-2][1]
    ids = np.flatnonzero((s.t >= start) & (s.t < start+1000000))
    jobs = [(s, profile, name, lead, i) for lead in sorted({0, first})
            for name in ("k", "l", "m-double", "m") for i in ids]
    with Pool(args.workers) as pool:
        rows = pool.map(removal, jobs, chunksize=4)
    if signature(args.profile) != before:
        raise RuntimeError("Changed replay dependencies")
    for lead in sorted({0, first}):
        for name in ("k", "l", "m-double", "m"):
            group = [r for r in rows if r["mode"] == name and r["lead_ms"] == lead]
            print(lead, name, sum(r["hit"] for r in group), len(group),
                  sum(r["fp_ms"] for r in group), sum(r["bouts"] > 1 for r in group))
    write_report(args.out, dict(signature=before, source=digest(__file__), offset=args.offset,
                                clip=args.clip, episode=rec.name, force_ms=1, rows=rows))


if __name__ == "__main__":
    main()
