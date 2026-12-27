"""Retrospective H-mode transfer to complete hover -> touch -> release sequences.

No paired-session thresholds are fitted here. The front half of the hover is
reserved for H calibration and never counted as a successful negative.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from assess_wearable import (ROOT, GloveOnly, H_MODES, H_VARIANTS, Recording,
                             fingerprint, load_recording, model_for, replay)
from summarize_wearable import describe

DEFAULT_MODES = ("pinch", "h-45", "anchored", "joint", "j-index", "j-60")


def episodes(rec):
    if rec.source not in ("UnityPlay", "Live", "USB", "Angles"):
        raise ValueError("Expected complete continuous cue data")
    for i in range(rec.excluded, len(rec.events)-2):
        first, second, third = rec.events[i:i+3]
        if first[0] != "hover" or second[0] != "touch" or third[0] not in ("release", "open", "hover"):
            continue
        _, a, b = first
        h = (a+b)//2
        if (h-a < 750000 or b-h < 1750000 or b != second[1] or second[2] != third[1]):
            raise ValueError("Insufficient or discontinuous calibration and scoring windows")
        # Include a packet on the final boundary to cover the last integration
        # interval. replay() only samples ticks strictly before that boundary.
        j = np.searchsorted(rec.t, a)
        k = np.searchsorted(rec.t, third[2], side="right")
        if j >= k or rec.t[j] > a+200000 or rec.t[k-1] < third[2]-200000:
            raise ValueError("Missing episode coverage")
        # No history from the previous pose. Only the end of this first half is used for H.
        yield Recording(f"{rec.name}#{i}", rec.source, rec.t[j:k], rec.raw[j:k],
                        [("hover", h, b), second, third], reference_us=h)


def transfer(folders, model_path, output, modes=DEFAULT_MODES):
    if output.exists():
        raise FileExistsError("Choose an unused report path")
    if not modes or len(set(modes)) != len(modes):
        raise ValueError("Choose distinct modes")
    profile = GloveOnly.load(model_path)
    snapshot = fingerprint(model_path)
    cases = [episode for path in folders for episode in episodes(load_recording(path, profile.role))]
    if not cases or len({r.name for r in cases}) != len(cases):
        raise ValueError("No complete triplets or duplicate recordings")
    reports = []
    model = model_for("free")
    for mode in modes:
        runs = [replay(rec, profile, mode, model) for rec in cases]
        stats = describe(runs)
        print(mode, "episodes", len(runs), "H rejected", sum(not r["h_ok"] for r in runs),
              "hits", stats["touch"], "hover any", stats["hover_any_time"],
              "release", stats["release_ms"], flush=True)
        reports.extend(runs)
    if snapshot != fingerprint(model_path):
        raise RuntimeError("Controller or profile changed during evaluation")
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(fingerprint=snapshot, transfer_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                   split="historical replay, H at midpoint of hover", reports=reports)
    with output.open("x", encoding="utf8") as stream:
        json.dump(payload, stream, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("recordings", type=Path, nargs="+")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--modes", nargs="+", choices=("pinch", *H_MODES, *H_VARIANTS),
                     default=DEFAULT_MODES)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    transfer(args.recordings, args.profile, args.out, args.modes)
