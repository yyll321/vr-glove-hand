"""Score displayed joint feedback after calibration in an actual Unity Play recording."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median


def read_csv(file):
    with file.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def approach_diagnostics(raw):
    """Compare the signed change for each prompt pair with that wearing's demonstration."""
    channels = ("r0", "r1", "r2", "r3", "r20", "r5", "r6", "r7")
    spans = (55, 50, 70, 60, 42, 60, 45, 20)

    def center(phase):
        frames = [r for r in raw if int(r["phase"]) == phase]
        cutoff = int(frames[-1]["source_us"]) - 750000
        tail = [r for r in frames if int(r["source_us"]) >= cutoff]
        return [median(float(r[key]) for r in tail) for key in channels]

    def delta(phase):
        return [b - a for a, b in zip(center(phase), center(phase + 1))]

    reference = delta(1)
    results = []
    for phase in (1, 4, 7, 10):
        movement = delta(phase)
        item = dict(hover_phase=phase, changes_deg={k: round(x, 3) for k, x in zip(channels, movement)})
        for key, indices in (("thumb", range(5)), ("index", range(5, 8))):
            length2 = sum((reference[i] / spans[i]) ** 2 for i in indices)
            along = sum(movement[i] * reference[i] / spans[i] ** 2 for i in indices)
            item[key + "_projection"] = round(along / length2, 3) if length2 >= .01 else None
        results.append(item)
    return results


def evaluate(folder):
    rows = read_csv(folder / "display.csv")
    raw = read_csv(folder / "glove.csv")
    # The first version of the recorder emitted the previous cached frame
    # immediately after ResetSessionGuide, before the first Observe call.
    discarded = 0
    if (len(raw) > 1 and not raw[0]["role"] and raw[0]["phase"] == "0"
            and raw[0]["pose"] == "open" and raw[1]["phase"] == "0"
            and int(raw[0]["source_us"]) < int(raw[1]["source_us"])):
        raw = raw[1:]
        discarded = 1
    roles = {r["role"] for r in raw}
    if not raw or len(roles) != 1 or not all(roles):
        raise ValueError("Need one right-glove role for the entire session")
    if any(int(a["source_us"]) >= int(b["source_us"]) for a, b in zip(raw, raw[1:])):
        raise ValueError("Glove timestamps must be strictly increasing")
    durations = {int(r.get("hold_s", 5)) for r in rows}
    if len(durations) != 1 or not durations <= {5, 7}:
        raise ValueError("Inconsistent hold duration")
    duration = durations.pop()
    for stream in (raw, rows):
        phases = [int(r["phase"]) for r in stream]
        if sorted(set(phases)) != list(range(13)) or phases != sorted(phases):
            raise ValueError("Missing or reordered phases")
        if any(r["pose"] != ("open", "hover", "touch")[int(r["phase"]) % 3] for r in stream):
            raise ValueError("Inconsistent pose labels")
    if not all(math.isfinite(float(r[f"r{i}"])) and abs(float(r[f"r{i}"])) <= 360
               for r in raw for i in range(24)):
        raise ValueError("Invalid glove samples")
    report = dict(source="Unity Play / MuJoCo", labels="prompt only, no physical contact sensor",
                  role=next(iter(roles)), glove_rows=len(raw), discarded_at_reset=discarded,
                  displayed_rows=len(rows), hold_seconds=duration,
                  calibration_phases=[0, 1, 2], approach=approach_diagnostics(raw), trials=[])
    for phase in range(4, 13):
        label = ("hover", "touch", "open")[(phase - 4) % 3]
        segment = [r for r in rows if int(r["phase"]) == phase and r["pose"] == label]
        hold = [r for r in segment if duration - .75 <= float(r["elapsed"]) <= duration + .2]
        if not hold:
            raise ValueError(f"No end-of-hold frames for phase {phase}")
        stamps = [round(float(r["elapsed"]), 4) for r in hold]
        src = [int(r["source_us"]) for r in hold]
        times = [duration - .75, *stamps, max(stamps[-1], duration)]
        gap = [float(r["gap_mm"]) for r in hold]
        contact = [int(r["contact"]) for r in hold]
        error = [float(r["display_error_deg"]) for r in hold]
        delays = [float(r["ms"]) for r in hold]
        if not all(map(math.isfinite, gap + error)) or min(error) < 0 or not set(contact) <= {0, 1}:
            raise ValueError(f"Invalid feedback, phase {phase}")
        fresh = (all(r["tracking"] == "1" for r in hold) and min(src) > 0 and
                 all(math.isfinite(d) and 0 <= d < 200 for d in delays) and
                 len(set(src)) >= 5 and stamps[-1] - stamps[0] >= .45 and
                 max(b - a for a, b in zip(times, times[1:])) <= .20)
        fraction = sum(contact) / len(hold)
        distance = median(gap)
        if label == "touch":
            ok = 0 < distance < 1.5 and fraction >= .80
        else:
            ok = distance >= (6 if label == "hover" else 20) and not any(contact)
        image = folder / f"{phase:02}-{label}.png"
        # Report transients separately, keeping the original end-of-hold criteria.
        events = [float(r["elapsed"]) for r in segment if r["tracking"] == "1" and r["contact"] == "1"]
        peak = [float(r["gap_mm"]) for r in segment if r["tracking"] == "1"]
        report["trials"].append(dict(phase=phase, pose=label, rows=len(hold), fresh=fresh,
            first_contact_s=events[0] if events else None, whole_segment_contact_rows=len(events),
            peak_gap_mm=round(max(peak), 3) if peak else None,
            image=image.name if image.is_file() else None, gap_mm=round(distance, 3),
            contact_fraction=round(fraction, 3), display_error_deg=max(error),
            median_to_apply_ms=round(median(delays), 2) if fresh else None,
            passed=ok and fresh and max(error) < .1))
    report["counts"] = {key: sum(r["passed"] for r in report["trials"] if r["pose"] == key)
                        for key in ("hover", "touch", "open")}
    report["passed"] = all(n == 3 for n in report["counts"].values())
    report["hover_with_transient_contact"] = [r["phase"] for r in report["trials"]
                                               if r["pose"] == "hover" and r["whole_segment_contact_rows"]]
    report["passed_without_hover_transients"] = report["passed"] and not report["hover_with_transient_contact"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    result = evaluate(args.folder)
    encoded = json.dumps(result, indent=2, allow_nan=False)
    (args.folder / "unity-report.json").write_text(encoded, encoding="utf-8")
    print(encoded)
    raise SystemExit(0 if result["passed"] else 2)
