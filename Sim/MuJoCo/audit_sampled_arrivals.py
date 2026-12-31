"""Offline decoder parity and packet-loss probes. Never open a UDP socket."""
import argparse
from dataclasses import replace
from functools import partial
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from assess_sampled import (ROOT, GloveOnly, SampledPinch, ReplayClock, digest, model_for,
                            perturb, read_cases, signature, write_report)
from assess_transition import play
from audit_packet_timing import cross, scan
from audit_transition_timing import preview_lead
from diagnose_transition_offset import shifted
from guarded_lab import GuardedSession
from sampled_lab import SampledSession
from wa100_guarded import GuardedTransitionPinch
from wa100_transition import TransitionPinch


def packet(x, role):
    fields = [{"Name": f"r{i}", "Value": float(v)} for i, v in enumerate(x)]
    return json.dumps({role: {"Parameter": fields}}).encode()


def parity(rec, profile, model, lead=0, mode="m", incoming=None):
    """Compare the offline array path and a receiver parsing every arrival."""
    stream = (SampledSession if mode == "m" else GuardedSession)(model, profile)
    clock = ReplayClock(rec, SampledPinch(profile.axis)) if mode == "m" else None
    source = rec if incoming is None else incoming
    h = rec.reference_us-lead*1000
    accepted = None
    cursor = 0

    def step(state):
        nonlocal accepted, cursor
        if clock:
            clock(state)
        elif state.steps == 1:
            state.pinch = GuardedTransitionPinch(profile.axis)
        stamp = int(rec.t[0])+(state.steps-1)*5000
        while cursor < len(source.t) and source.t[cursor] <= stamp:
            t = int(source.t[cursor])
            if accepted is None and t >= h:
                accepted = stream.calibrate(h)
            if not stream.receive(packet(source.raw[cursor], profile.role), "offline", t):
                raise RuntimeError("Packet rejected")
            cursor += 1
        if accepted is None and stamp >= h:
            accepted = stream.calibrate(h)
        if not stream.advance(stamp):
            raise RuntimeError("Disconnected during parity run")
        other = stream.trial
        if (state.steps != other.steps or not np.array_equal(state.cmd, other.cmd)
                or not np.array_equal(state.d.qpos, other.d.qpos)
                or not np.array_equal(state.d.qvel, other.d.qvel)
                or state.pinch.pending != other.pinch.pending):
            raise RuntimeError(f"Packet mismatch {rec.name} at tick {state.steps}")

    result = play(rec, profile, "k", model, h_lead_ms=lead, on_step=step)
    if result["h_ok"] != accepted:
        raise RuntimeError("Calibration mismatch")
    return result["ticks"]


def parity_group(job):
    recs, profile, name = job
    m = model_for("free")
    ticks = 0
    for rec in recs:
        # Before coalescing, process every packet in the burst on the receiver side.
        datagrams = None
        if name == "batch":
            times = rec.t.copy()
            i = (times >= rec.reference_us) & (times < rec.t[-1])
            times[i] += (rec.reference_us-times[i]) % 50000
            datagrams = replace(rec, t=np.minimum(times, times[-1]))
        ticks += parity(perturb(rec, name), profile, m, incoming=datagrams)
    print(name, len(recs), ticks, flush=True)
    return name, ticks


def sweep(rec, profile):
    """Drop one packet at a time during the first second after the cue.

    Report command edges only. No counterfactual is an independent trial.
    """
    lead = preview_lead(rec, profile)
    if lead is None:
        raise ValueError("Select a record with a first hint")
    start = rec.events[-2][1]
    ids = np.flatnonzero((rec.t >= start) & (rec.t < start+1000000))
    modes = {"k": TransitionPinch, "l": GuardedTransitionPinch, "m": SampledPinch,
             "m-double": partial(SampledPinch, packet_return=False)}
    result = []
    for delta, clip in ((0, False), (5, False), (5, True), (-5, True)):
        s = shifted(rec, delta, delta, clip)
        for b in sorted({0, lead}):
            for name, factory in modes.items():
                failures = []
                for i in ids:
                    missing = replace(s, t=np.delete(s.t, i), raw=np.delete(s.raw, i, axis=0))
                    r = scan(missing, factory(profile.axis), b)
                    if "close" not in r:
                        failures.append(int(s.t[i]-start)//1000)
                result.append(dict(mode=name, lead_ms=b, delta=delta, clip=clip,
                                   n=len(ids), no_close_ms=failures))
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--episode", help="Run single-packet deletions and clock phases instead")
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose a fresh report")
    before = signature(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    if args.episode:
        rec, = [r for r in records if r.name == args.episode]
        phases = cross(rec, profile, {"m": SampledPinch})
        data = dict(phases=phases, deletions=sweep(rec, profile))
        for r in data["deletions"]:
            print(r["mode"], r["lead_ms"], r["delta"], r["clip"], len(r["no_close_ms"]), r["n"])
    else:
        with Pool(3) as pool:
            data = dict(ticks=dict(pool.map(parity_group, [(records, profile, n)
                                     for n in ("fixed", "drop", "batch")])))
    if before != signature(args.profile):
        raise RuntimeError("Source changed")
    write_report(args.out, dict(signature=before, audit=digest(__file__),
                                scan=digest(Path(__file__).with_name("audit_packet_timing.py")), **data))


if __name__ == "__main__":
    main()
