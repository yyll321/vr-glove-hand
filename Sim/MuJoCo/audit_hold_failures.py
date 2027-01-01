"""Classify explicit-H development failures. No inference uses these cue boundaries."""
import argparse
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from assess_sampled import ROOT, GloveOnly, ReplayClock, SampledPinch, digest, model_for, read_cases, signature
from assess_transition import Trial, measure, play, write_report


def classify(row, rec):
    """Return overlapping flags. A rejected reference is never a true negative."""
    if not row["h_ok"]:
        return ["rejected"]
    if row["pose"] != "touch":
        return ["hover"]
    flags = ["hit" if row["hit"] else "miss"]
    if row["lost_ms"] is not None:
        flags.append("lost_h")
    if not row["load_ms"]:
        return flags+["never_loaded"]
    _, start, release = rec.events[-2]
    usb = rec.source in ("USB", "Angles")
    end = release-(250000 if usb else 0)
    length = 1500000 if usb else 750000
    first = row["first_load_ms"]*1000+start
    if first < start:
        flags.append("before_terminal")
    if not row["hit"]:
        if not row["release_loaded"]:
            flags.append("separated")
        # First force is measured at 5 ms. Allow for a tick of uncertainty.
        if first-5000 > end-.8*length:
            flags.append("too_late")
    return flags


def timeline(rec, profile, m, *, guard=None, lead=0):
    """Capture only transition snapshots, with time zero at the terminal/short cue."""
    control = guard if guard is not None else SampledPinch(profile.axis)
    clock = ReplayClock(rec, control)
    shadow = Trial(m, "free", profile)
    if shadow.substeps != 5 or not np.isclose(m.opt.timestep, .001):
        raise ValueError("Expected 1 ms physics")
    tips = tuple(sorted(m.geom(n).id for n in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    h = rec.reference_us-lead*1000
    _, start, release = rec.events[-2]
    events = []
    channels = [0, 1, 2, 3, 5, 6]
    ref = np.median(rec.raw[(rec.t >= h-750000) & (rec.t < h)], axis=0)[channels]
    counts = dict(load_ms=0, release_ms=0)
    last = None
    loaded = False

    def step(state):
        nonlocal last, loaded
        clock(state)
        i = state.steps-1
        tick = int(clock.ticks[i])
        j = clock.index[i]
        flags = (control.reference is None, control.pending > 0, control.closed,
                 control.joint_closed, control.inhibit_joint, control.down > 0,
                 control.up > 0, control.away > 0, bool(getattr(control, "assisting", False)))
        shadow.d.ctrl[:] = state.d.ctrl
        for k in range(5):
            mj.mj_step(m, shadow.d)
            now = tick+1000*k
            if tick < h or now >= rec.events[-1][2]:
                continue
            gap, force = measure(m, shadow.d, tips)
            active = bool(force > .01)
            counts["load_ms" if now < release else "release_ms"] += int(active)
            if last != flags or active != loaded or (now >= start > now-1000):
                events.append(dict(ms=int((now-start)//1000), packet_ms=int(rec.t[j]-start)//1000,
                                   raw_delta=(ref-rec.raw[j, channels]).round(3).tolist(),
                                   filtered_delta=(ref-state.last[channels]).round(3).tolist(),
                                   flags="".join(str(int(b)) for b in flags), down=control.down,
                                   up=control.up, pending=control.pending,
                                   strong_us=int(control.proof.get("strong", 0)),
                                   command=state.cmd[:3].round(3).tolist(),
                                   mm=round(float(gap), 4), n=round(float(force), 5), load=active))
            last, loaded = flags, active
        if not (np.array_equal(shadow.d.qpos, state.d.qpos)
                and np.array_equal(shadow.d.qvel, state.d.qvel)):
            raise RuntimeError("Physics replay mismatch")

    result = play(rec, profile, "k", m, h_lead_ms=lead, on_step=step)
    return dict(session=rec.name, h_ok=result["h_ok"], channels=channels,
                flags="lost wait closed joint inhibit down up away assist",
                events=events, **counts)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--episode", nargs="*", default=[])
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    sig = signature(args.profile)
    profile = GloveOnly.load(args.profile)
    recs = {r.name: r for r in read_cases(args.folders, profile.role)}
    table, sources, traces = {}, {}, []
    for condition in ("normal", "preview"):
        file = args.baseline/("final-"+condition+".json")
        data = json.loads(file.read_text(encoding="utf8"))
        if data["signature"] != sig or data["force_ms"] != 1:
            raise ValueError("Use unmodified 1 ms M reports")
        sources[condition] = digest(file)
        rows = [r for g in data["results"] if g["mode"] == "m" for r in g["rows"]]
        if condition == "normal" and set(recs) != {r["session"] for r in rows}:
            raise ValueError("Different development inputs")
        table[condition] = {r["session"]: classify(r, recs[r["session"]]) for r in rows}
        for group in ("paired", "transfer"):
            items = [table[condition][r["session"]] for r in rows if r["group"] == group]
            if items:
                print(condition, group, len(items), {k: sum(k in r for r in items)
                      for k in sorted({k for r in items for k in r})})
    model = model_for("free")
    for name in args.episode:
        result = timeline(recs[name], profile, model)
        print(name, result["load_ms"], len(result["events"]), flush=True)
        traces.append(result)
    if signature(args.profile) != sig:
        raise RuntimeError("Dependencies changed")
    write_report(args.out, dict(sources=sources, script=digest(__file__), flags=table, traces=traces))


if __name__ == "__main__":
    main()
