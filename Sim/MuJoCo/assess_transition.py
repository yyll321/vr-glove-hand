"""Compare explicit-H pinch controllers without changing the Dec 28 frozen replay."""
import argparse
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from assess_wearable import (ROOT, GloveOnly, Trial, fingerprint, load_paired,
                             load_recording, measure, model_for, replay, stable_after)
from assess_wearable_transfer import episodes
from wa100_transition import TransitionPinch


VARIANTS = {"k": {}, "k-short": dict(grace_ms=200), "k-long": dict(grace_ms=600),
            "k-unsigned": dict(directional=False), "k-50": dict(joint_level=.5),
            "k-no-weak": dict(joint_level=None)}
CONTROLS = ("anchored", "joint", "j-60")
DEFAULT = (*CONTROLS, "k")
STEP_US = 5000


def digest(file):
    return sha256(Path(file).read_bytes()).hexdigest()


def manifest(profile):
    here = Path(__file__).resolve()
    return dict(core=fingerprint(profile), extra={
        f.name: digest(f) for f in (here, here.with_name("assess_wearable_transfer.py"),
                                    here.parents[2]/"Tools/wa100_transition.py")})


def play(record, profile, mode, model, *, on_step=None, h_lead_ms=0):
    """Install K on a new trial during the uncalibrated preroll. No global patches."""
    if record.reference_us - 1000*h_lead_ms - record.t[0] < 750000:
        raise ValueError("Need 750 ms of actual packets before H")
    if mode in CONTROLS:
        return replay(record, profile, mode, model, on_step=on_step, h_lead_ms=h_lead_ms)
    controller = TransitionPinch(profile.axis, **VARIANTS[mode])

    def observe(state):
        # The frozen runner initializes H much later. The first tick has
        # identical relaxed output for G and K. The hook is local to this run.
        if state.steps == 1:
            if state.pinch.reference is not None:
                raise RuntimeError("H must follow initialization")
            state.pinch = controller
        if on_step is not None:
            on_step(state)

    result = replay(record, profile, "anchored", model, on_step=observe, h_lead_ms=h_lead_ms)
    result["mode"] = mode
    return result


def read_cases(folders, role, offset=0):
    cases = []
    for path in folders:
        if (path/"capture.jsonl").is_file():
            cases.extend(load_paired(path, role))
        else:
            cases.extend(episodes(load_recording(path, role)))
    if not cases or len({r.name for r in cases}) != len(cases):
        raise ValueError("No cases or duplicate inputs")
    if offset:
        # Stress test only. Add the same zero-point offset to both thumb
        # channels, including H. Neither clip nor change the original arrays.
        delta = np.zeros(24)
        delta[[0, 2]] = offset
        cases = [replace(r, raw=r.raw+delta) for r in cases]
    return cases


def evaluate(rec, profile, mode, m, *, lead=0, substeps=False, on_step=None):
    """Keep cue scoring identical. Audit the entire force trace independently."""
    pair = rec.source == "paired"
    pose, start, release = rec.events[0 if pair else 1]
    if pose not in ("touch", "hover") or (not pair and pose != "touch"):
        raise ValueError("Expected paired or hover-touch-open")
    h_at = rec.reference_us - lead*1000
    shadow = Trial(m, "free", profile) if substeps else None
    if shadow and (shadow.substeps != 5 or not np.isclose(m.opt.timestep, .001)):
        raise ValueError("Require 1 ms physics")
    tips = tuple(sorted(m.geom(n).id for n in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    trace = []
    waiting = 0
    first_loss = None

    def observe(state):
        nonlocal waiting, first_loss
        tick = int(rec.t[0]) + (state.steps-1)*STEP_US
        if h_at <= tick < release:
            if state.pinch.reference is None and first_loss is None:
                first_loss = (tick-h_at)//1000
            waiting += 5 * int(getattr(state.pinch, "pending", 0) > 0)
        if shadow:
            d = shadow.d
            d.ctrl[:] = state.d.ctrl
            for _ in range(5):
                mj.mj_step(m, d)
                trace.append(measure(m, d, tips))
            if not (np.array_equal(d.qpos, state.d.qpos) and np.array_equal(d.qvel, state.d.qvel)):
                raise RuntimeError("Different trajectory during substep verification")
        else:
            trace.append(measure(m, state.d, tips))
        if on_step:
            on_step(state)

    r = play(rec, profile, mode, m, h_lead_ms=lead, on_step=observe)
    dt = 1 if shadow else 5
    ticks = rec.t[0]+np.arange(len(trace))*dt*1000
    valid = ticks < rec.events[-1][2]
    gap, force = np.array(trace)[valid].T
    ticks = ticks[valid]
    if not np.isfinite(gap).all() or not np.isfinite(force).all():
        raise ValueError("Nonfinite measurement")
    loaded = force > .01
    after = ticks >= release
    # For paired negatives include all six phases. For short triplets only
    # pre-touch time *after* H is a negative, including any extra lead time.
    negative = np.ones(len(ticks), bool) if pose == "hover" else (
        np.zeros(len(ticks), bool) if pair else (ticks >= h_at) & (ticks < start))
    end, size = (release-250000, 1500000) if rec.source in ("USB", "Angles") else (release, 750000)
    hold = (ticks > end-size) & (ticks < end)
    if hold.sum()*dt*1000 < .95*size:
        raise ValueError("Insufficient hold data")
    mm = float(np.median(gap[hold]))
    fraction = float(loaded[hold].mean())
    hit = pose == "touch" and 0 < mm < 1.5 and fraction >= .8
    clearance = None
    recontact = None
    release_loaded = pose == "touch" and bool(loaded[(ticks >= release-100000) & ~after].any())
    if release_loaded:
        k = stable_after(~loaded[after] & (gap[after] >= 6), n=100//dt)
        if k is not None:
            clearance = int(ticks[after][k]-release)//1000
            recontact = int(loaded[after][k+100//dt:].sum())*dt
    if not shadow:
        check = r["holds"][0 if pair else 1]
        if (hit != check.get("hit", False) or round(mm, 3) != check["mm"]
                or (hit and r["holds"][-1].get("release_ms") != clearance)):
            raise RuntimeError("Inconsistent hold score")
    before = (ticks >= h_at) & ~after
    return dict(session=rec.name, mode=mode, group="paired" if pair else "transfer",
                pose=pose, h_ok=r["h_ok"], lost_ms=first_loss if r["h_ok"] else None,
                waiting_ms=waiting, hit=hit, mm=round(mm, 3), hold_load=round(fraction, 4),
                fp_ms=int(loaded[negative].sum())*dt, negative_ms=int(negative.sum())*dt,
                load_ms=int(loaded[before].sum())*dt,
                peak_n=round(float(force.max()), 6), release_loaded=release_loaded,
                release_load_ms=int(loaded[after].sum())*dt, clearance_ms=clearance,
                recontact_ms=recontact, step_us=r["step_us_p50_p95"])


def summarize(rows):
    pos = [r for r in rows if r["pose"] == "touch"]
    neg = [r for r in rows if r["negative_ms"]]
    hits = [r for r in pos if r["hit"]]
    delays = [r["clearance_ms"] for r in hits if r["clearance_ms"] is not None]
    return dict(hits=[len(hits), len(pos)], false=[sum(r["fp_ms"] > 0 for r in neg), len(neg)],
                rejected=sum(not r["h_ok"] for r in rows),
                lost=sum(r["lost_ms"] is not None for r in rows),
                waiting=sum(r["waiting_ms"] > 0 for r in rows),
                fp_ms=sum(r["fp_ms"] for r in rows),
                missed_release_ms=sum(r["release_load_ms"] for r in pos if not r["hit"]),
                recontact_ms=sum(r["recontact_ms"] or 0 for r in pos),
                touch_mm=round(float(np.median([r["mm"] for r in pos])), 3) if pos else None,
                releases=len(delays), no_clearance=sum(r["release_loaded"] and
                    r["clearance_ms"] is None for r in pos),
                release_ms=np.percentile(delays, [50, 95]).round(2).tolist() if delays else None,
                step_us=np.median([r["step_us"] for r in rows], axis=0).round(2).tolist())


def compare(records, profile, modes, *, lead=0, substeps=False):
    if not modes or len(set(modes)) != len(modes):
        raise ValueError("Select distinct modes")
    model = model_for("free")
    rows, summary = [], {}
    for mode in modes:
        groups = defaultdict(list)
        for rec in records:
            r = evaluate(rec, profile, mode, model, lead=lead, substeps=substeps)
            groups[r["group"]].append(r)
            rows.append(r)
        for group, values in groups.items():
            label = group+" "+mode
            s = summary[label] = summarize(values)
            print(label, "hit", s["hits"], "FP", s["false"], "H rejected/lost", s["rejected"],
                  s["lost"], "load on missed release", s["missed_release_ms"], flush=True)
    return dict(lead_ms=lead, sample_ms=1 if substeps else 5, summary=summary, rows=rows)


def write_report(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--modes", choices=(*CONTROLS, *VARIANTS), default=DEFAULT, nargs="+")
    cli.add_argument("--lead-ms", type=int, default=0)
    cli.add_argument("--offset-deg", type=int, choices=(-5, 0, 5), default=0)
    cli.add_argument("--substeps", action="store_true")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report path")
    snapshot = manifest(args.profile)
    predictor = GloveOnly.load(args.profile)
    data = read_cases(args.folders, predictor.role, args.offset_deg)
    res = compare(data, predictor, args.modes, lead=args.lead_ms, substeps=args.substeps)
    if snapshot != manifest(args.profile):
        raise RuntimeError("Controller, scoring code or model changed")
    write_report(args.out, dict(manifest=snapshot, offset_deg=args.offset_deg, **res))
