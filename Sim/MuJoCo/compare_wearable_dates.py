"""Retrospective day-held-out classification of paired prompts. No live control."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import numpy as np

from assess_wearable import load_paired


def feature(recording):
    label, start, end = recording.events[0]
    if not 750000 < recording.reference_us < start <= end-750000:
        raise ValueError("Expected a separate earlier hover reference")

    def median(stop):
        rows = recording.raw[(recording.t >= stop-750000) & (recording.t < stop)]
        # Two correlated index channels share one vote after scaling by angle range.
        return np.median(rows[:, [0, 2, 5, 6]], axis=0) / [80, 95, 100*np.sqrt(2), 80*np.sqrt(2)]

    absolute = median(end)
    return np.stack((absolute, absolute-median(recording.reference_us))), int(label == "touch")


def folds(folders, role):
    days = defaultdict(list)
    seen = set()
    for folder in folders:
        with (folder/"capture.jsonl").open(encoding="utf8") as stream:
            start = datetime.fromisoformat(json.loads(next(stream))["utc"])
        if start.tzinfo is None or start in seen:
            raise ValueError("Missing timezone or duplicate recording")
        seen.add(start)
        day = start.astimezone(timezone(timedelta(hours=8))).date()
        days[day].extend(feature(rec) for rec in load_paired(folder, role))
    if len(days) < 2:
        raise ValueError("Supply data from at least two different wearing dates")
    for test_day in sorted(days):
        train = [sample for day, values in days.items() if day != test_day for sample in values]
        x, y = map(np.array, zip(*train))
        if set(y) != {0, 1}:
            raise ValueError("Need both classes on the training dates")
        centres = np.stack([np.median(x[y == k], axis=0) for k in range(2)])
        data, truth = map(np.array, zip(*days[test_day]))
        dist = np.linalg.norm(data[:, None]-centres[None], axis=-1)
        for name, pred in zip(("absolute", "delta"), dist.argmin(axis=1).T):
            yield dict(test=str(test_day), method=name, train=len(y), n=len(truth),
                       correct=int(sum(pred == truth)), touch=int(truth.sum()),
                       hit=int(sum((pred == 1) & (truth == 1))),
                       hover_fp=int(sum((pred == 1) & (truth == 0))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--role", default="35")
    for row in folds(**vars(parser.parse_args())):
        print(json.dumps(row))
