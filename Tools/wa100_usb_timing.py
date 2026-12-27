"""Offline audit of projected USB tip transitions. Never feeds the controller."""
import argparse
import json
from pathlib import Path

from wa100_usb_vision import contour_gap, photo, table


def transition(folder, event, box, pairs):
    """Bracket a persistent image threshold crossing by USB read-completion times."""
    start = int(event["start"])
    count = 0
    previous = first = None
    for row in pairs:
        if row["step"] != event["step"]:
            continue
        t = int(row["camera_us"])
        gap = contour_gap(photo(folder/row["image"]), box, side=True)
        if gap is None or abs(float(row["delta_ms"])) > 20:
            previous = None
            count = 0
            continue
        active = gap == 0 if event["label"] == "touch" else gap > 5
        if not active:
            previous = t
            count = 0
            continue
        if not count:
            first = t
        count += 1
        if count == 3:
            if previous is None or first-previous > 200000 or t-first > 400000:
                return None
            return [round((v-start)/1000, 1) for v in (previous, first)]
    return None


def audit(folder, report):
    reviewed = json.loads((folder/"fingertips.json").read_text(encoding="utf8"))
    crops = {str(r["step"]): r["crop"] for r in reviewed if r["silhouette"] == r["prompt"]}
    events = table(folder, "events.csv")
    pairs = table(folder, "pairs.csv")
    runs = [r for r in report["reports"] if r["session"] == folder.name and r["source"] == "USB"]
    if not runs:
        raise ValueError("No matching B replay")
    out = []
    for i, (prev, event) in enumerate(zip(events, events[1:]), 1):
        if {prev["label"], event["label"]} != {"hover", "touch"}:
            continue
        box = crops.get(event["step"])
        if not box or box != crops.get(prev["step"]):
            raise ValueError("Review a shared crop for both endpoints before the timing audit")
        interval = transition(folder, event, box, pairs)
        key = "contact_ms" if event["label"] == "touch" else "release_ms"
        result = {}
        for run in runs:
            hold = next(r for r in run["holds"] if r["step"] == i)
            if hold["pose"] != event["label"]:
                raise ValueError("Mismatched event order")
            result[run["mode"]] = hold.get(key)
        out.append(dict(step=i, event=key, projected_crossing_ms=interval, simulated_ms=result))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("recording", type=Path)
    p.add_argument("report", type=Path)
    args = p.parse_args()
    print(json.dumps(audit(args.recording, json.loads(args.report.read_text(encoding="utf8"))), indent=2))
