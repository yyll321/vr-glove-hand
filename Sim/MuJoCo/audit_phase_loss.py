"""Replay N against the two frozen #31 deletion sweeps, without modifying them."""
import argparse
from dataclasses import replace
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_phase import (ROOT, GloveOnly, PhasePinch, digest, fingerprint, model_for,
                          read_cases, score, write_report)
from assess_sampled import conditions, signature
from audit_packet_timing import scan
from audit_transition_timing import preview_lead
from diagnose_transition_offset import shifted


def replay_one(job):
    s, profile, lead, i, expected = job
    rec = replace(s, t=np.delete(s.t, i), raw=np.delete(s.raw, i, axis=0))
    row = score(rec, profile, model_for("free"), "n", lead=lead)
    changed = [k for k, v in expected.items() if k not in ("mode", "removed_ms") and row[k] != v]
    return dict(lead_ms=lead, removed_ms=expected["removed_ms"], hit=row["hit"],
                fp_ms=row["fp_ms"], bouts=row["bouts"], load_ms=row["load_ms"],
                changed=changed, entries=row["entries"])


def probe(profile, rec, prior, pool):
    if (prior["episode"] != rec.name or prior["force_ms"] != 1
            or prior["source"] != digest(Path(__file__).with_name("audit_sampled_loss.py"))):
        raise ValueError("Need the corresponding immutable 1 ms deletion report")
    first = preview_lead(rec, profile)
    if first is None:
        raise ValueError("No first hint")
    s = shifted(rec, *prior["offset"], prior["clip"])
    start = s.events[-2][1]
    ids = np.flatnonzero((s.t >= start) & (s.t < start+1000000))
    refs = {(r["lead_ms"], r["removed_ms"]): r for r in prior["rows"] if r["mode"] == "m"}
    jobs = [(s, profile, b, i, refs[b, int(s.t[i]-start)//1000])
            for b in sorted({0, first}) for i in ids]
    if len(jobs) != len(refs):
        raise ValueError("Missing or ambiguous packet timing")
    return pool.map(replay_one, jobs, chunksize=2)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--episode", required=True)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose a new report")
    before = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    rec, = [r for r in read_cases([args.folder], profile.role) if r.name == args.episode]
    phases = {}
    for label, items in conditions([rec], profile, "cross"):
        probes = [scan(s, PhasePinch(profile.axis), b, phase)
                  for s, b in items for phase in range(0, 5000, 1000)]
        phases[label] = [sum("close" in r for r in probes), len(probes)]
    results = {}
    with Pool(args.workers) as pool:
        for name in ("final-loss-r0.json", "final-loss-clip.json"):
            path = args.baseline/name
            prior = json.loads(path.read_text(encoding="utf8"))
            if prior["signature"] != signature(args.profile):
                raise ValueError("Wrong M signature")
            rows = probe(profile, rec, prior, pool)
            print(name, len(rows), "changed", sum(bool(r["changed"]) for r in rows),
                  "misses", [(r["lead_ms"], r["removed_ms"]) for r in rows if not r["hit"]])
            results[name] = dict(baseline=digest(path), rows=rows)
    if before != fingerprint(args.profile):
        raise RuntimeError("Changed replay dependencies")
    print("Command phases", phases)
    write_report(args.out, dict(signature=before, source=digest(__file__), episode=rec.name,
                                phases=phases, force_ms=1, results=results))


if __name__ == "__main__":
    main()
