"""Repeatable causal replay of WA100 right-glove recordings, with no hardware I/O."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import time

import mujoco as mj
import numpy as np

from wearable_lab import GloveOnly, H_MODES, ROOT, Trial, model_for, read_rows
from wa100_temporal import AnchoredPinch, OppositionMemory, TemporalAssist

ABLATIONS = {"axis-only": dict(secondary=False), "no-turn": dict(regrasp=False),
             "no-retain": dict(retain=False), "no-confirm": dict(confirm=False)}
H_VARIANTS = {"h-55": dict(entry_fraction=.55), "h-60": dict(entry_fraction=.60),
              "h-70": dict(entry_fraction=.70), "h-75": dict(entry_fraction=.75),
              "j-index": dict(joint_level=.5, require_thumb=False),
              "j-40": dict(joint_level=.40), "j-60": dict(joint_level=.60)}
MODES = ["free", "relative", "temporal", "opposition", *ABLATIONS, "oppose-only",
         "pinch", *H_MODES, *H_VARIANTS]


@dataclass
class Recording:
    name: str
    source: str
    t: np.ndarray
    raw: np.ndarray
    events: list
    excluded: int = 0
    reference_us: int = 0
    reference_start_us: int = 0
    approach_start_us: int = 0


def load_paired(folder, role):
    """One controller per natural discontinuity, never reset inside a segment."""
    meta = json.loads((folder / "status.json").read_text(encoding="utf8"))
    if (meta["state"] != "complete" or meta["protocol"] != "paired"
            or meta["role"] != role or meta["side"] != "r" or meta.get("step_seconds") != 7):
        raise ValueError("Expected a complete right-hand paired 7 s session")
    notes = folder / "user_annotations.json"
    annotations = json.loads(notes.read_text(encoding="utf8")) if notes.exists() else {}
    captures = []
    total = count = 0
    with (folder / "capture.jsonl").open(encoding="utf8") as stream:
        def block(row):
            # Early recordings predate the explicit segment number.
            return row.get("segment", (row["wrist"], row["take"], row["pose"]))

        for _, data in groupby(map(json.loads, stream), key=block):
            rows = list(data)
            total += len(rows)
            count += 1
            segment = rows[0].get("segment", count)
            if segment != count or any(r["role"] != role or r["side"] != "r" for r in rows):
                raise ValueError("Invalid segment or role")
            if annotations.get(str(segment), {}).get("usable") is False:
                continue
            poses = {r["pose"] for r in rows}
            phases = [k for k, _ in groupby(r["phase"] for r in rows)]
            if len(poses) != 1 or phases != [
                    "open", "approach", "reference", "finish_approach", "terminal", "release"]:
                raise ValueError("Unexpected paired protocol")
            label = {"index_pinch": "touch", "index_hover": "hover"}[poses.pop()]
            t = np.array([round(1e6*r["t_s"]) for r in rows], dtype=np.int64)
            raw = np.array([[float(r["raw"][f"r{k}"]) for k in range(24)] for r in rows])
            validate(t, raw)
            a, b = [next(t[i] for i, r in enumerate(rows) if r["phase"] == phase)
                    for phase in ("terminal", "release")]
            if not 6500000 <= b-a <= 7500000 or not 40000000 <= t[-1]-t[0] <= 45000000:
                raise ValueError("Incomplete paired trial")
            events = [(label, int(a), int(b)), ("release", int(b), int(t[-1]))]
            approach, start, stop = [int(next(t[i] for i, r in enumerate(rows) if r["phase"] == phase))
                                     for phase in ("approach", "reference", "finish_approach")]
            if not 6500000 <= stop-start <= 7500000:
                raise ValueError("Incomplete paired reference")
            if any(not 6500000 <= hi-lo <= 7500000 for lo, hi in (
                    (t[0], approach), (approach, start), (stop, a), (b, t[-1]))):
                raise ValueError("Incomplete paired movement")
            captures.append(Recording(f"{folder.name}#{segment}", "paired", t, raw, events,
                                      reference_us=stop, reference_start_us=start, approach_start_us=approach))
    if total != meta["samples"] or count != meta["segments"] or not captures:
        raise ValueError("Paired record count mismatch")
    return captures


def validate(t, x):
    if (len(t) < 2 or not np.isfinite(x).all() or abs(x).max() > 360
            or min(np.diff(t)) <= 0 or max(np.diff(t)) > 200000):
        raise ValueError("Invalid angles, packet order or dropout >200 ms")


def load_thumb_check(folder, role):
    """Historical opposition and isolated flex trials, including recorded pauses."""
    meta = json.loads((folder/"status.json").read_text(encoding="utf8"))
    labels = dict(open="open", opposition="oppose", thumb_flex="bend", index_pinch="touch")
    protocols = {"opposition_range": ["open", "oppose", "bend", "touch"],
                 "isolated_flex": ["open", "bend"]}
    pattern = protocols.get(meta["protocol"])
    if (not pattern or meta["state"] != "complete" or meta["side"] != "r"
            or meta["role"] != role or meta["segments"] != meta["completed_segments"]
            or meta["segments"] % len(pattern) or (folder/"user_annotations.json").exists()):
        raise ValueError("Expected a complete right-hand thumb check without exclusions")
    with (folder/"capture.jsonl").open(encoding="utf8") as f:
        rows = list(map(json.loads, f))
    if not rows or len(rows) != meta["samples"] or any(
            r["role"] != role or r["side"] != "r" for r in rows):
        raise ValueError("Missing or mixed thumb data")
    t = np.array([round(r["t_s"]*1e6) for r in rows], dtype=np.int64)
    raw = np.array([[float(r["raw"][f"r{k}"]) for k in range(24)] for r in rows])
    groups = [(r["take"], labels[r["pose"]]) for r in rows]
    order = [(i+1, p) for i in range(meta["segments"]//len(pattern)) for p in pattern]
    if [key for key, _ in groupby(groups)] != order:
        raise ValueError("Unexpected thumb cue sequence")
    recordings = []
    cuts = np.flatnonzero(np.diff(t) > 200000) + 1
    if any(groups[i] == groups[i-1] for i in cuts):
        raise ValueError("Dropout inside a thumb cue")
    # A paused operator can resume at the next cue. Never interpolate across a pause.
    for first, last in zip([0, *cuts], [*cuts, len(t)]):
        validate(t[first:last], raw[first:last])
        events = []
        indices = [first] + [i for i in range(first+1, last) if groups[i] != groups[i-1]]
        for i, j in zip(indices, indices[1:]+[last]):
            stop = int(t[j] if j < last else t[j-1])
            if not 6500000 <= stop-t[i] <= 7500000:
                raise ValueError("Incomplete 7 s thumb cue")
            events.append((groups[i][1], int(t[i]), stop))
        recordings.append(Recording(f"{folder.name}#{len(recordings)+1}", "thumb",
                                    t[first:last], raw[first:last], events))
    return recordings


def load_recording(folder, role):
    """Read independent timestamps; event labels are used only for scoring."""
    folder = Path(folder)
    source = folder.parent.name
    if source not in ("UnityPlay", "Live"):
        source = "USB"
    filename, key = {"Live": ("frames.csv", "t_us"), "UnityPlay": ("glove.csv", "source_us"),
                     "USB": ("glove.csv", "us")}[source]
    rows = read_rows(folder / filename)
    if (source == "UnityPlay" and len(rows) > 1 and rows[0]["role"] == ""
            and rows[0]["pose"] == "open" and rows[0]["phase"] == rows[1]["phase"] == "0"
            and int(rows[0][key]) < int(rows[1][key])):
        rows = rows[1:]  # the startup cache is not a packet
    if len(rows) < 2 or any(r["role"] != role for r in rows):
        raise ValueError("Missing or mixed right-hand data")
    t = np.array([int(r[key]) for r in rows], dtype=np.int64)
    x = np.array([[float(r[f"r{k}"]) for k in range(24)] for r in rows])
    validate(t, x)
    if source == "USB":
        meta = json.loads((folder / "session.json").read_text(encoding="utf8"))
        if (not meta["complete"] or meta["group"] not in ("B", "D") or meta["role"] != role
                or meta["packets"] != len(rows)):
            raise ValueError("Use a complete B or D recording matching the profile")
        if meta["group"] == "D":
            if meta.get("frames") != 0 or (folder/"camera.csv").exists() or any(folder.glob("*.jpg")):
                raise ValueError("D is reserved for glove-only recordings")
            source = "Angles"
        events = [(r["label"], int(r["start"]), int(r["end"])) for r in read_rows(folder / "events.csv")]
        if not events or events[0][0] != "ready" or any(
                b <= a or (i and a != events[i-1][2]) for i, (_, a, b) in enumerate(events)):
            raise ValueError("Invalid cue times")
        if t[0] > events[0][1]+200000 or t[-1] < events[-1][2]-200000:
            raise ValueError("Incomplete packet coverage")
        return Recording(folder.name, source, t, x, events, 1)

    def phase(r):
        return (r.get("wrist"), r.get("round"), r.get("phase"), r["pose"])

    starts = [(k[-1], int(next(items)[key])) for k, items in groupby(rows, phase)]
    stops = [v for _, v in starts[1:]] + [int(t[-1])]
    events = [(k, a, b) for (k, a), b in zip(starts, stops)]
    if source == "UnityPlay":
        if ([e[0] for e in events] != ["open", "hover", "touch"]*4 + ["open"]
                or [int(k) for k, _ in groupby(r["phase"] for r in rows)] != list(range(13))):
            raise ValueError("Incomplete Unity sequence")
        # Discard the demonstration and all its history before running the controller.
        events = events[3:]
        start = np.searchsorted(t, events[0][1])
        t, x = t[start:], x[start:]
    elif not (folder / "report.json").is_file():
        raise ValueError("Missing completion report for Live data")
    return Recording(folder.name, source, t, x, events)


def measure(m, d, tips):
    mm = 1000 * mj.mj_geomDistance(m, d, *tips, .5, None)
    force = 0.
    for k, c in enumerate(d.contact):
        if tuple(sorted(c.geom)) == tips:
            f = np.empty(6)
            mj.mj_contactForce(m, d, k, f)
            force += max(0., f[0])
    return mm, force


def stable_after(mask, n=20):
    if len(mask) < n:
        return None
    found = np.flatnonzero(np.convolve(mask.astype(int), np.ones(n, int), "valid") == n)
    return int(found[0]) if len(found) else None


def contact_interval(ticks, distance, newtons, lo, hi):
    """Geometry and normal force for one half-open interval, at the 5 ms controller cadence."""
    begin, end = np.searchsorted(ticks, [lo, hi])
    if end <= begin:
        raise ValueError("Empty contact measurement interval")
    mm, force = distance[begin:end], newtons[begin:end]
    hit = force > .01
    changes = np.flatnonzero(np.diff(np.r_[False, hit, False]))
    spans = changes[1::2]-changes[::2]
    first = int(ticks[begin+changes[0]]-lo)//1000 if len(changes) else None
    return dict(min_mm=round(float(mm.min()), 5), median_mm=round(float(np.median(mm)), 4),
                peak_n=round(float(force.max()), 6), contact_ms=int(hit.sum())*5,
                longest_ms=int(spans.max(initial=0))*5, runs=len(spans), first_ms=first)


def paired_trace(rec, ticks, trace, newtons):
    """Score all phases, including closure before the terminal hold and re-contact on release."""
    _, terminal, release = rec.events[0]
    bounds = [ticks[0], rec.approach_start_us, rec.reference_start_us, rec.reference_us,
              terminal, release, rec.events[1][2]]
    names = ("open", "approach", "reference", "finish_approach", "terminal", "release")
    phases = {key: contact_interval(ticks, trace[:, 0], newtons, lo, hi)
              for key, lo, hi in zip(names, bounds, bounds[1:])}
    phases["post_reference"] = contact_interval(ticks, trace[:, 0], newtons, rec.reference_us, release)
    mask = ticks >= release
    # Measure clearance only on a loaded fingertip pair. Do not credit an already open hand.
    if np.any(newtons[(ticks >= release-100000) & (ticks < release)] > .01):
        clear = stable_after((newtons[mask] <= .01) & (trace[mask, 0] >= 6))
        phases["release"]["recontact_ms"] = (
            None if clear is None else int((newtons[mask][clear+20:] > .01).sum())*5)
    return phases


def replay(rec, profile, mode, m, *, on_step=None, h_lead_ms=0):
    task = mode
    if mode in ABLATIONS:
        task = "temporal"
    elif mode == "oppose-only":
        task = "opposition"
    elif mode in H_VARIANTS:
        task = "anchored"
    state = Trial(m, task, profile)
    if mode in ABLATIONS:
        state.temporal = TemporalAssist(profile, **ABLATIONS[mode])
    if mode == "oppose-only":
        state.opposition = OppositionMemory(profile, flex_first=False)
    if mode in H_VARIANTS:
        state.pinch = AnchoredPinch(profile.axis, **H_VARIANTS[mode])
    tips = tuple(sorted(m.geom(k).id for k in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    ticks = np.arange(rec.t[0], rec.t[-1], 5000)
    # Previous packet only. No interpolation with the next sample.
    inputs = np.searchsorted(rec.t, ticks, side="right")-1
    trace = np.empty((len(ticks), 10))
    newtons = np.empty(len(ticks))
    thumb = [m.jnt_qposadr[m.joint(k).id] for k in ("Thumb_J1", "Thumb_J2")]
    elapsed = np.empty(len(ticks))
    calibration = None
    needs_reference = task == "pinch" or task in H_MODES
    if needs_reference and not rec.reference_us:
        raise ValueError("H-only comparison requires a separate reference phase")
    h_at = rec.reference_us - 1000*h_lead_ms
    if h_lead_ms < 0 or (h_lead_ms and not needs_reference) or (
            needs_reference and h_at-750000 < rec.reference_start_us):
        raise ValueError("H calibration must be wholly inside the separate reference phase")
    for i, j in enumerate(inputs):
        if needs_reference and calibration is None and ticks[i] >= h_at:
            # The same 750 ms lookback at an optional earlier H. Never read future samples.
            samples = rec.raw[(rec.t >= h_at-750000) & (rec.t < h_at)]
            calibration = state.pinch.calibrate("H", samples)
        start = time.perf_counter_ns()
        state.step(rec.raw[j])
        elapsed[i] = (time.perf_counter_ns()-start) / 1000
        trace[i, 0], newtons[i] = measure(m, state.d, tips)
        trace[i, 1] = newtons[i] > .01
        trace[i, 2:8] = state.cmd[:6]
        trace[i, 8:] = np.rad2deg(state.d.qpos[thumb])
        if on_step is not None:
            on_step(state)
    rows = []
    for i, (label, a, b) in enumerate(rec.events):
        if i < rec.excluded or label == "neutral":
            continue
        timed_plan = rec.source in ("USB", "Angles")
        end = b-250000 if timed_plan else b
        length = 1500000 if timed_plan else 750000
        if end-length < a:
            raise ValueError("Cue too short")
        section = trace[(ticks > end-length) & (ticks < end)]
        if len(section) < .95*length/5000:
            raise ValueError("Missing test interval")
        gap, contact = np.median(section[:, 0]), np.mean(section[:, 1])
        row = dict(step=i, pose=label, mm=round(float(gap), 3), force_fraction=round(float(contact), 4),
                   deg=np.median(section[:, 2:8], axis=0).round(2).tolist(),
                   thumb_deg=np.median(section[:, 8:], axis=0).round(2).tolist())
        prev = rec.events[i-1][0] if i else ""
        row["from"] = prev
        window = trace[(ticks >= a) & (ticks < b)]
        row["full_contact_fraction"] = round(float(window[:, 1].mean()), 4)
        if rec.reference_start_us and i == 0:
            # Labels delimit measurement windows only. Include premature closure
            # before the terminal cue, even when the terminal result is correct.
            for key, lo, hi in (("pre_reference", ticks[0], rec.reference_start_us),
                                ("reference", rec.reference_start_us, rec.reference_us),
                                ("finish_approach", rec.reference_us, a)):
                row[key+"_contact_ms"] = int(trace[(ticks >= lo) & (ticks < hi), 1].sum())*5
        if label == "hover":
            row["after_1s_contact_ms"] = int(window[200:, 1].sum()) * 5
            row["cue_contact_ms"] = int(window[:, 1].sum()) * 5
        if label == "touch":
            row["hit"] = bool(0 < gap < 1.5 and contact >= .8)
            if prev == "hover":
                start = stable_after(window[:, 1] > 0)
                row["contact_ms"] = None if start is None else int(ticks[ticks >= a][start]-a)//1000
                row["approach_max_mm"] = round(float(window[:, 0].max()), 2)
                row["rebound_mm"] = round(float(np.max(window[:, 0]-np.minimum.accumulate(window[:, 0]))), 2)
        if label == "hover":
            row["target"] = bool(6 <= gap <= 14 and not contact)
        if prev == "touch" and label in ("release", "open", "hover"):
            # Do not reward a missed touch as an instant release.
            if rows and rows[-1].get("hit") and np.any(trace[(ticks >= a-100000) & (ticks < a), 1]):
                start = stable_after((window[:, 1] == 0) & (window[:, 0] >= 6))
                row["release_ms"] = None if start is None else int(ticks[ticks >= a][start]-a)//1000
        rows.append(row)
    # Occupancy of repeatedly observed UDP limits, not a claim of physical sensor saturation.
    at_limit = np.mean(rec.raw[:, [0, 2, 5, 6]] <= [-59.9, -59.9, -99.9, -79.9], axis=0)
    phases = paired_trace(rec, ticks, trace, newtons) if rec.approach_start_us else None
    return dict(session=rec.name, source=rec.source, mode=mode, packets=len(rec.t), h_ok=calibration,
                h_lead_ms=h_lead_ms, phases=phases,
                lower_limit_fraction=dict(zip(("r0", "r2", "r5", "r6"), at_limit.round(5).tolist())),
                ticks=len(ticks), step_us_p50_p95=np.percentile(elapsed, [50, 95]).round(1).tolist(),
                holds=rows)


def summary(reports):
    rows = [r for report in reports for r in report["holds"]]
    pos = [r for r in rows if r["pose"] == "touch"]
    hover = [r for r in rows if r["pose"] == "hover"]
    neg = [r for r in rows if r["pose"] not in ("touch", "hover", "fist")]
    released = [r["release_ms"] for r in rows if "release_ms" in r]
    return dict(touch=[sum(r["hit"] for r in pos), len(pos)],
                hover_contact=[sum(r["force_fraction"] > 0 for r in hover), len(hover)],
                hover_after_1s=sum(r["after_1s_contact_ms"] > 0 for r in hover),
                hover_target=sum(r["target"] for r in hover),
                other_contact=[sum(r["force_fraction"] > 0 for r in neg), len(neg)],
                release_ms=released)


def fingerprint(model_path):
    sim = Path(__file__).resolve().parent
    tools = sim.parents[1] / "Tools"
    files = [tools/"wa100_glove_only.py", tools/"wa100_temporal.py", sim/"wearable_lab.py",
             sim/"dexterity_lab.py", sim/"dexterity_scene.py", sim/"wa100.xml", Path(__file__)]
    return dict(profile_sha256=sha256(model_path.read_bytes()).hexdigest(),
                files={f.name: sha256(f.read_bytes()).hexdigest() for f in files},
                mujoco=mj.__version__, numpy=np.__version__)


def assess(paths, modes, model_path, output, *, audit=None, h_lead_ms=0):
    if output.exists():
        raise FileExistsError("Choose an unused report path")
    profile = GloveOnly.load(model_path)
    recordings = []
    for folder in paths:
        if (folder / "capture.jsonl").is_file():
            protocol = json.loads((folder/"status.json").read_text(encoding="utf8"))["protocol"]
            reader = load_paired if protocol == "paired" else load_thumb_check
            recordings.extend(reader(folder, profile.role))
        else:
            recordings.append(load_recording(folder, profile.role))
    if len({r.name for r in recordings}) != len(recordings):
        raise ValueError("Duplicate session")
    snapshot = fingerprint(model_path)
    m = model_for("free")
    reports = []
    for mode in modes:
        group = []
        for rec in recordings:
            result = replay(rec, profile, mode, m, h_lead_ms=h_lead_ms)
            print(mode, rec.name, summary([result]), result["step_us_p50_p95"], flush=True)
            group.append(result)
        print(mode, "total", summary(group), flush=True)
        reports.extend(group)
    if snapshot != fingerprint(model_path):
        raise RuntimeError("Controller or profile changed during evaluation")
    payload = dict(fingerprint=snapshot, reports=reports)
    if audit is not None:
        payload["audit"] = audit
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf8") as stream:
        json.dump(payload, stream, allow_nan=False, indent=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", type=Path, nargs="+")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES[:3])
    parser.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    parser.add_argument("--h-lead-ms", type=int, default=0, help="Press H this many ms before the end of the reference")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    assess(args.recordings, args.modes, args.profile, args.out, h_lead_ms=args.h_lead_ms)
