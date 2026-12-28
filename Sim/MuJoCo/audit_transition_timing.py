"""Separate commanded closure from physical clearance. Optional K UDP decoder parity.

All inputs are local files. No sockets, devices or graphics are opened.
"""
import argparse
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from assess_transition import (ROOT, GloveOnly, digest, evaluate, manifest, measure, model_for, play,
                               read_cases, stable_after, write_report)
from transition_lab import Session, readiness


def preview_lead(rec, profile, *, dwell_ms=250, headroom=True):
    """Model an operator checking STEADY at 20 Hz during the last pre-H second.

    No scored sample is eligible. If there was no usable signal, return
    None and never count the skipped interval as a negative success.
    """
    for lead in range(1000, -1, -50):
        stamp = rec.reference_us - 1000*lead
        i, j = np.searchsorted(rec.t, (stamp-750000-1000*dwell_ms, stamp))
        history = list(zip(rec.t[max(i, j-512):j], rec.raw[max(i, j-512):j]))
        if readiness(profile, history, stamp, dwell_ms=dwell_ms, headroom=headroom) == "STEADY":
            return lead
    return None


def timing(rec, profile, mode, model, *, parity=False):
    """Probe identical 200 Hz simulated poses, optionally via a second input path."""
    tips = tuple(sorted(model.geom(n).id for n in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    stream = Session(model, profile) if parity else None
    cursor, accepted = 0, None
    if parity and mode != "k":
        raise ValueError("Only K has a timestamped session")
    trace = []

    def step(state):
        nonlocal cursor, accepted
        stamp = int(rec.t[0]) + (state.steps-1)*5000
        if stream:
            while cursor < len(rec.t) and rec.t[cursor] <= stamp:
                when = int(rec.t[cursor])
                if when >= rec.reference_us and accepted is None:
                    accepted = stream.calibrate(rec.reference_us)
                # Repack angles into the HandDriver schema, not original network traffic.
                values = [{"Name": f"r{i}", "Value": float(x)} for i, x in enumerate(rec.raw[cursor])]
                packet = json.dumps({profile.role: {"Parameter": values}}).encode()
                if not stream.receive(packet, "offline", when):
                    raise RuntimeError("Packet rejected")
                cursor += 1
            if stamp >= rec.reference_us and accepted is None:
                accepted = stream.calibrate(rec.reference_us)
            if (not stream.advance(stamp) or state.steps != stream.trial.steps
                    or not np.array_equal(state.cmd, stream.trial.cmd)
                    or not np.array_equal(state.d.qpos, stream.trial.d.qpos)
                    or not np.array_equal(state.d.qvel, stream.trial.d.qvel)):
                raise RuntimeError(f"Input paths disagree in {rec.name} at tick {state.steps}")
        mm, force = measure(model, state.d, tips)
        trace.append((stamp, state.pinch.closed or state.pinch.joint_closed, mm, force))

    run = play(rec, profile, mode, model, on_step=step)
    if stream and accepted != run["h_ok"]:
        raise RuntimeError("Calibration mismatch")
    stamp, latched, gap, force = np.asarray(trace).T
    pose, _, release = rec.events[-2]
    loaded = force > .01
    after = (stamp >= release) & (stamp < rec.events[-1][2])
    row = dict(session=rec.name, mode=mode, pose=pose, h_ok=run["h_ok"],
               group="paired" if rec.source == "paired" else "transfer",
               ticks=len(trace), parity=parity, hit=run["holds"][-2].get("hit", False))
    # A cue cannot define the start of a human movement. Latencies are measured
    # only if there was a load in the preceding 100 ms, even on a missed hold.
    if pose == "touch" and np.any(loaded[(stamp >= release-100000) & (stamp < release)]):
        def first(mask):
            i = stable_after(mask[after], n=20)
            return None if i is None else int(stamp[after][i]-release)//1000

        off = first(latched == 0)
        unloaded = first(~loaded)
        clear = first(~loaded & (gap >= 6))
        row.update(command_off_ms=off, unloaded_ms=unloaded, clear_ms=clear,
                   command_to_clear_ms=None if off is None or clear is None else clear-off)
        if row["hit"] and run["holds"][-1].get("release_ms") != clear:
            raise RuntimeError("Release timings disagree")
    return row


def files(profile):
    here = Path(__file__).resolve()
    return dict(controller=manifest(profile), audit=digest(here),
                session=digest(here.with_name("transition_lab.py")),
                parser=digest(here.parents[2]/"Tools/handdriver_packet.py"),
                mujoco=mj.__version__)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose a new output")
    before = files(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    m = model_for("free")
    rows = []
    for mode in ("joint", "k"):
        group = [timing(r, profile, mode, m, parity=mode == "k") for r in records]
        print(mode, "sessions", len(group), "checked live-path ticks",
              sum(r["ticks"] for r in group if r["parity"]), flush=True)
        rows.extend(group)
    previews = {"instant": (0, False), "range": (0, True), "dwell": (250, False),
                "steady": (250, True), "long": (500, True)}
    preview = {name: [] for name in previews}
    for rec in records:
        cache = {}
        for name, (dwell, headroom) in previews.items():
            lead = preview_lead(rec, profile, dwell_ms=dwell, headroom=headroom)
            if lead is None:
                group = "paired" if rec.source == "paired" else "transfer"
                preview[name].append(dict(session=rec.name, group=group, pose=rec.events[-2][0],
                                          lead_ms=None))
                continue
            if lead not in cache:
                cache[lead] = evaluate(rec, profile, "k", m, lead=lead)
            preview[name].append(dict(lead_ms=lead, **cache[lead]))
    if before != files(args.profile):
        raise RuntimeError("Code or model changed")
    write_report(args.out, dict(files=before, rows=rows, preview=preview))


if __name__ == "__main__":
    main()
