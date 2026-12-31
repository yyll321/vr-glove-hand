"""Controller-only timing diagnostics for WA100. All timestamps are receiver times."""
import argparse
from pathlib import Path

import numpy as np

from assess_transition import ROOT, GloveOnly, digest, read_cases, write_report
from audit_transition_timing import preview_lead
from diagnose_transition_offset import shifted
from wa100_guarded import GuardedTransitionPinch
from wa100_transition import TransitionPinch


def controller(mode, axis):
    if mode == "k":
        return TransitionPinch(axis)
    if mode == "l":
        return GuardedTransitionPinch(axis)
    if mode == "absolute":
        return GuardedTransitionPinch(axis, gate="absolute")
    raise ValueError("Unknown mode")


def scan(s, c, lead=0, phase=0, detail=False):
    """Match Trial's 5 ms clock and causal filter, without stepping physics."""
    h = s.reference_us-1000*lead
    if not c.calibrate("H", s.raw[(s.t >= h-750000) & (s.t < h)]):
        return dict(accepted=False)
    ref = c.reference.copy()
    start, release = s.events[-2][1:]
    ticks = np.arange(s.t[0]+phase, release, 5000)
    ids = np.searchsorted(s.t, ticks, side="right")-1
    x = s.raw[0].copy()
    edge = {}
    wait = 0
    recovery = close = None
    previous = (False, False, False, False, False)
    for tick, j in zip(ticks, ids):
        raw = s.raw[j]
        x += .12*(raw-x)
        if tick < h:
            continue
        if hasattr(c, "observe"):
            c.observe(int(tick), int(s.t[j]), raw)
        was_pending = c.pending
        c.command(x)
        flags = (c.pending > 0, c.recovered > 0, c.down > 0, c.closed or c.joint_closed,
                 c.reference is None)
        wait += 5*flags[0]
        dt = int(tick-start)//1000
        if c.recovered == 1:
            recovery = int(j)
        if c.down == 1:
            close = int(j)
        if was_pending and not c.pending and c.reference is not None:
            edge.setdefault("return", dt)
            if recovery is not None:
                edge.setdefault("return_packets", int(j)-recovery+1)
        if flags != previous:
            for key, now, old in zip(("wait", "recover", "down", "close", "lost"), flags, previous):
                if now and not old:
                    edge.setdefault(key, dt)
                    if detail:
                        edge.setdefault(key+"_flex", round(float(-x[0]), 4))
            if flags[3] and not previous[3] and c.closed and close is not None:
                edge.setdefault("close_packets", int(j)-close+1)
            previous = flags
        if c.reference is None:
            break
    if detail:
        edge.update(h_flex=float(ref[0]), h_root=float(ref[1]))
    return dict(accepted=True, wait_ms=wait, **edge)


def single_packet(c):
    """One post-H packet, then silence below Session's 200 ms disconnect."""
    h = np.zeros(24)
    h[[0, 5, 6]] = [-30, -30, -24]
    if not c.calibrate("H", [h]*16):
        raise RuntimeError("Synthetic H rejected")
    raw = h.copy()
    raw[2] = -35
    x = h.copy()
    for t in range(0, 200000, 5000):
        x += .12*(raw-x)
        if hasattr(c, "observe"):
            c.observe(t, 0, raw)
        c.command(x)
        if c.closed or c.joint_closed:
            return t//1000
    return None


def cross(rec, profile, modes):
    first = preview_lead(rec, profile)
    if first is None:
        raise ValueError("No STEADY for this case")
    leads = sorted({0, first, *[first+d for d in (-100, -50, 50, 100) if 0 <= first+d <= 1000]})
    rows = []
    for delta in (-5, 0, 5):
        for clip in ((False, True) if delta else (False,)):
            s = shifted(rec, delta, delta, clip)
            for lead in leads:
                for name, factory in modes.items():
                    traces = [scan(s, factory(profile.axis), lead, phase, phase == 0)
                              for phase in range(0, 5000, 1000)]
                    rows.append(dict(mode=name, delta=delta, clip=clip, lead_ms=lead,
                                     phase0=traces[0], closed=[r.get("close") for r in traces],
                                     lost=[r.get("lost") for r in traces]))
    return dict(first=first, rows=rows, single_ms={n: single_packet(f(profile.axis))
                                                 for n, f in modes.items()})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--episode", required=True)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    profile = GloveOnly.load(args.profile)
    rec, = [s for s in read_cases([args.folder], profile.role) if s.name == args.episode]
    modes = {m: (lambda a, name=m: controller(name, a)) for m in ("k", "l", "absolute")}
    result = cross(rec, profile, modes)
    print(result["first"], result["single_ms"])
    for name in modes:
        rows = [r for r in result["rows"] if r["mode"] == name]
        print(name, sum(t is not None for r in rows for t in r["closed"]), 5*len(rows))
    write_report(args.out, dict(source=digest(__file__), **result))


if __name__ == "__main__":
    main()
