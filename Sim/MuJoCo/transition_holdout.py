"""Freeze an opt-in K comparison beside an existing, immutable WA100 manifest."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from assess_transition import (ROOT, GloveOnly, compare, digest, evaluate, manifest, model_for,
                               read_cases, summarize, write_report)
from audit_transition_timing import preview_lead
from wa100_holdout import PAIRED, configuration, verify

MODES = ("anchored", "joint", "j-60", "k", "k-long")


def settings(profile):
    here = Path(__file__).resolve()
    return dict(scoring=manifest(profile)["extra"], protocol=digest(here),
                session=digest(here.with_name("transition_lab.py")),
                timing=digest(here.with_name("audit_transition_timing.py")),
                primary=["j-60", "k"], modes=list(MODES))


def freeze(parent, profile, output):
    base = json.loads(parent.read_text(encoding="utf8"))
    predictor = GloveOnly.load(profile)
    if base["configuration"] != configuration(profile) or base["role"] != predictor.role:
        raise ValueError("The parent model or frozen code has changed")
    if "transition" in base:
        raise ValueError("Use the original WA100 manifest as parent")
    known = [*ROOT.glob("*/glove.csv"), *PAIRED.glob("*/capture.jsonl")]
    prior = sorted(set(base["prior_inputs"]).union(digest(f) for f in known))
    # Keep the original verification schema so that label-order and data
    # exclusion rules are identical. The new cutoff and K checks are additional.
    data = dict(configuration=base["configuration"], role=base["role"], prior_inputs=prior,
                parent_sha256=digest(parent), transition=settings(profile),
                frozen_at=datetime.now().astimezone().isoformat())
    write_report(output, data)
    print("Frozen K comparison", output, data["frozen_at"])


def verify_k(frozen, folder, profile):
    data = json.loads(frozen.read_text(encoding="utf8"))
    if data.get("transition") != settings(profile):
        raise ValueError("Missing or changed K comparison")
    _, key = verify(frozen, folder, profile)
    names = ("capture.jsonl", "status.json") if (folder/"capture.jsonl").exists() else (
        "glove.csv", "session.json", "events.csv")
    inputs = {name: digest(folder/name) for name in names}
    if key != inputs[names[0]]:
        raise ValueError("Input changed during validation")
    return key, dict(manifest=digest(frozen), inputs=inputs)


def hint_report(records, predictor):
    """Secondary timing experiment. Never score a withheld hint as a negative pass."""
    model = model_for("free")
    withheld, eligible = [], []
    for rec in records:
        lead = preview_lead(rec, predictor)
        if lead is None:
            withheld.append(dict(session=rec.name, pose=rec.events[-2][0]))
            continue
        row = evaluate(rec, predictor, "k", model, lead=lead)
        if not row["h_ok"]:
            raise RuntimeError("H readiness disagrees with replay")
        eligible.append(dict(lead_ms=lead, **row))
    return dict(attempts=len(records), offered=len(eligible), withheld=withheld,
                total_touch_cues=sum(r.events[-2][0] == "touch" for r in records),
                eligible_summary=summarize(eligible) if eligible else None, rows=eligible)


def score(frozen, folder, profile):
    key, before = verify_k(frozen, folder, profile)
    output = frozen.parent/("transition-score-"+key[:16]+".json")
    if output.exists():
        raise FileExistsError("This recording has already been scored")
    predictor = GloveOnly.load(profile)
    records = read_cases([folder], predictor.role)
    report = compare(records, predictor, MODES)
    report["simulated_first_hint"] = hint_report(records, predictor)
    if (key, before) != verify_k(frozen, folder, profile):
        raise RuntimeError("Scoring inputs changed during replay")
    write_report(output, dict(audit=before, **report))
    print("H-mode sequences only. Review human cues and redonning separately.", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--freeze", nargs=2, type=Path, metavar=("PARENT", "NEW_MANIFEST"))
    actions.add_argument("--score", nargs=2, type=Path, metavar=("MANIFEST", "NEW_RECORDING"))
    args = parser.parse_args()
    if args.freeze:
        freeze(args.freeze[0], args.profile, args.freeze[1])
    else:
        score(*args.score, args.profile)
