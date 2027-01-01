"""Offline NL audit. Reuse N results only when H makes exactly the same decision."""
import argparse
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_phase import (ROOT, GloveOnly, PhasePinch, ReplayClock, digest, fingerprint,
                          model_for, read_cases, run_case, write_report)
from audit_phase_edges import patterns
from audit_transition_timing import preview_lead
from phase_limit import LimitedPinch
from transition_lab import readiness


def admission(rec, profile, lead):
    h = rec.reference_us-1000*lead
    i, j = np.searchsorted(rec.t, [h-750000, h])
    packets = rec.raw[i:j]
    hist = list(zip(rec.t[max(0, j-512):j], rec.raw[max(0, j-512):j]))
    allow = PhasePinch(profile.axis).calibrate("H", packets)
    safe = LimitedPinch(profile.axis).calibrate("H", packets)
    if safe != (allow and readiness(profile, hist, h, dwell_ms=0) != "LIMIT"):
        raise RuntimeError("Gate differs from the current LIMIT signal")
    return allow, safe, readiness(profile, hist, h)


def verify_case(job):
    key, rec, profile, lead, accepted = job
    guard = LimitedPinch(profile.axis)
    r = run_case(rec, profile, model_for("free"), "nl", True, lead,
                 guard=guard, observe=ReplayClock(rec, guard))
    if r["h_ok"] != accepted:
        raise RuntimeError("Unexpected admission")
    return key, {k: r[k] for k in ("h_ok", "lost_ms", "hit", "fp_ms", "load_ms", "bouts",
                                  "clearance_ms", "release_load_ms")}


def audit(args):
    before = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    previous = {}
    for path in args.patterns:
        batch = json.loads(path.read_text(encoding="utf8"))
        if (batch["signature"] != before or batch["force_ms"] != 1
                or batch["sources"]["audit_phase_edges.py"] != digest(Path(__file__).with_name(
                    "audit_phase_edges.py"))):
            raise ValueError("Require matching 1 ms N timing reports")
        for row in batch["rows"]:
            k = (row["session"], row["pattern"], row["value"])
            if k in previous:
                raise ValueError("Duplicate condition")
            previous[k] = row["n"]
    jobs, rows = [], {}
    for s in records:
        for label, value, rec, lead in patterns(s):
            key = (s.name, label, value)
            prior = previous.pop(key)
            ok, safe, hint = admission(rec, profile, lead)
            if ok != prior["h_ok"]:
                raise ValueError("Different source or H admission")
            rows[key] = dict(session=s.name, pattern=label, value=value, hint=hint)
            # Simulate all changed cases including the uncalibrated fallback,
            # even if N also missed. Independently recheck fixed H as well.
            if safe != ok or (label == "earlier" and value == 0):
                jobs.append((key, rec, profile, lead, safe))
            else:
                rows[key]["nl"] = prior
        lead = preview_lead(s, profile)
        if lead is not None:
            key = (s.name, "first", lead)
            ok, safe, hint = admission(s, profile, lead)
            if not (ok and safe and hint == "STEADY"):
                raise RuntimeError("Unexpected first hint")
            rows[key] = dict(session=s.name, pattern="first", value=lead, hint=hint)
            jobs.append((key, s, profile, lead, safe))
    if previous:
        raise ValueError("Unexpected episodes")
    with Pool(args.workers) as pool:
        for key, result in pool.imap_unordered(verify_case, jobs):
            rows[key]["nl"] = result
    if before != fingerprint(args.profile):
        raise RuntimeError("Changed N dependencies")
    sources = [Path(__file__), Path(__file__).with_name("phase_limit.py"), *args.patterns]
    write_report(args.out, dict(signature=before, sources={p.name: digest(p) for p in sources},
                                force_ms=1, simulated=len(jobs), rows=list(rows.values())))
    print(len(jobs), "1 ms physics runs,", len(rows)-len(jobs), "identical N paths")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument("--patterns", type=Path, nargs="+", required=True)
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    options = cli.parse_args()
    if options.out.exists():
        raise FileExistsError("Choose a new report")
    audit(options)
