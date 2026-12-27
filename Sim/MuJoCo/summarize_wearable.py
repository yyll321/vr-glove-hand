"""Summarize existing causal replay JSON without accessing recordings or re-fitting."""
from argparse import ArgumentParser
from collections import defaultdict
import json
from pathlib import Path

import numpy as np

from assess_wearable import summary


def distribution(samples):
    data = [x for x in samples if x is not None]
    return dict(n=len(data), missing=len(samples)-len(data),
                p50_p95=np.percentile(data, [50, 95]).round(3).tolist() if data else None)


def describe(runs):
    """Count holds once, and give every recording equal weight in timing medians."""
    rows = [h for r in runs for h in r["holds"]]
    bends = [h["thumb_deg"] for h in rows if h["pose"] in ("bend", "curl")]
    both = [h["thumb_deg"] for h in rows if h["pose"] == "both"]
    transitions = [(a["thumb_deg"], b["thumb_deg"]) for r in runs
                   for a, b in zip(r["holds"], r["holds"][1:])
                   if (a["pose"], b["pose"]) == ("oppose", "both")]
    kept = [(b[1]-a[1]) for a, b in transitions if b[0] >= 70 and a[0]-b[0] <= 10]
    result = summary(runs)
    result["release_ms"] = distribution(result["release_ms"])
    paired_hover = [h for h in rows if h["pose"] == "hover" and "finish_approach_contact_ms" in h]
    if paired_hover and all("cue_contact_ms" in h for h in paired_hover):
        # The full negative interval starts when the explicit reference ends.
        contacts = [h["finish_approach_contact_ms"] + h["cue_contact_ms"] for h in paired_hover]
        result["paired_hover_fp"] = [sum(v > 0 for v in contacts), len(contacts)]
        result["paired_hover_ms"] = sum(contacts)
    paired = [r for r in runs if r.get("phases")]
    if paired:
        neg = [r["phases"] for r in paired if r["holds"][0]["pose"] == "hover"]
        pos = [r for r in paired if r["holds"][0]["pose"] == "touch"]
        misses = [r["phases"]["post_reference"] for r in pos if not r["holds"][0]["hit"]]
        # Count every phase once, including premature contacts and any late ones on release.
        durations = [sum(v["contact_ms"] for k, v in phases.items() if k != "post_reference")
                     for phases in neg]
        result.update(
            full_hover_fp=[sum(v > 0 for v in durations), len(durations)],
            full_hover_ms=sum(durations),
            missed_despite_contact=sum(r["contact_ms"] > 0 for r in misses),
            # Conventional release latency is conditional on a successful hold.
            # Report residual force after a miss separately so it cannot disappear.
            missed_release_load_ms=sum(r["phases"]["release"]["contact_ms"]
                                       for r in pos if not r["holds"][0]["hit"]),
            missed_release_loaded=sum(r["phases"]["release"]["contact_ms"] > 0
                                      for r in pos if not r["holds"][0]["hit"]),
            peak_hover_n=max((r["post_reference"]["peak_n"] for r in neg), default=None),
            longest_hover_contact_ms=max((r["post_reference"]["longest_ms"] for r in neg), default=None),
            successful_contact_ms=distribution([r["phases"]["post_reference"]["first_ms"]
                                               for r in pos if r["holds"][0]["hit"]]),
            recontact_ms=sum(r["phases"]["release"].get("recontact_ms") or 0 for r in pos))
    result.update(
        h_rejected=sum(r.get("h_ok") is False for r in runs),
        h_accepted=sum(r.get("h_ok") is True for r in runs),
        sessions=len(runs), packets=sum(r["packets"] for r in runs), holds=len(rows),
        step_us_median_p50_p95=np.median([r["step_us_p50_p95"] for r in runs], axis=0).round(3).tolist(),
        hover_any_time=sum(h["full_contact_fraction"] > 0 for h in rows if h["pose"] == "hover"),
        hover_after_1s_ms=sum(h.get("after_1s_contact_ms", 0) for h in rows),
        premature_ms=sum(h.get("pre_reference_contact_ms", 0) + h.get("reference_contact_ms", 0)
                         for h in rows),
        approach_hover_ms=sum(h.get("finish_approach_contact_ms", 0) for h in rows if h["pose"] == "hover"),
        fist_to_touch=[int(h["hit"]) for h in rows if h["pose"] == "touch" and h["from"] == "fist"],
        fist_to_hover_fp=[int(h["force_fraction"] > 0) for h in rows
                          if h["pose"] == "hover" and h.get("from") == "fist"],
        rebound_mm=distribution([h["rebound_mm"] for h in rows if "rebound_mm" in h]),
        retained=[len(kept), len(transitions)],
        retained_and_bent=[sum(v >= 15 for v in kept), len(transitions)],
        both_opposed=[sum(a >= 75 for a, b in both), len(both)],
        isolated_flex=[sum(a <= 15 and b >= 20 for a, b in bends), len(bends)])
    for pose in ("hover", "touch"):
        result[pose+"_mm"] = distribution([h["mm"] for h in rows if h["pose"] == pose])
    return result


def grouped(report, by_date=False):
    groups = defaultdict(list)
    seen = set()
    for r in report["reports"]:
        identity = (r["session"], r["mode"])
        if identity in seen:
            raise ValueError("Duplicate mode and recording")
        seen.add(identity)
        key = (r["session"][:8]+" " if by_date else "") + r["mode"]
        groups[key].append(r)
    return {key: describe(values) for key, values in sorted(groups.items())}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("report", type=Path)
    cli.add_argument("--by-date", action="store_true")
    args = cli.parse_args()
    print(json.dumps(grouped(json.loads(args.report.read_text(encoding="utf8")), args.by_date),
                     allow_nan=False, indent=2))
