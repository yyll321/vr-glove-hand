"""Local prospective K/L/M comparison. Preserve the parent K protocol and cutoff."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from assess_sampled import (ROOT, PRIMARY, GloveOnly, digest, model_for, read_cases, score,
                            signature, summary, write_report)
from audit_transition_timing import preview_lead
from transition_holdout import PAIRED, configuration, settings, verify_k


def protocol(profile):
    return dict(files=signature(profile), verifier=digest(__file__),
                primary=list(PRIMARY), force_ms=1, secondary="first-250")


def freeze(parent, profile, output):
    prior = json.loads(parent.read_text(encoding="utf8"))
    if ("sampled" in prior or prior.get("transition") != settings(profile)
            or prior["configuration"] != configuration(profile)
            or prior["role"] != GloveOnly.load(profile).role):
        raise ValueError("Use the matching original K manifest")
    known = [*ROOT.glob("*/glove.csv"), *PAIRED.glob("*/capture.jsonl")]
    data = dict(prior, parent_sha256=digest(parent), sampled=protocol(profile),
                prior_inputs=sorted(set(prior["prior_inputs"]).union(digest(f) for f in known)),
                frozen_at=datetime.now().astimezone().isoformat())
    write_report(output, data)
    print("Frozen locally", output, data["frozen_at"])


def verify(frozen, folder, profile):
    data = json.loads(frozen.read_text(encoding="utf8"))
    if data.get("sampled") != protocol(profile):
        raise ValueError("Missing or changed sampled comparison")
    return verify_k(frozen, folder, profile)


def compare(frozen, folder, profile):
    key, before = verify(frozen, folder, profile)
    target = frozen.parent/("sampled-score-"+key[:16]+".json")
    if target.exists():
        raise FileExistsError("Already scored")
    predictor = GloveOnly.load(profile)
    records = read_cases([folder], predictor.role)
    leads = [preview_lead(r, predictor) for r in records]
    model = model_for("free")
    reports = []
    for name in PRIMARY:
        for label, timing in (("fixed", [0]*len(records)), ("first-250", leads)):
            rows = [score(rec, predictor, model, name, lead=b)
                    for rec, b in zip(records, timing) if b is not None]
            reports.append(dict(mode=name, condition=label, attempts=len(records),
                                withheld=len(records)-len(rows), rows=rows,
                                stats=summary(rows) if rows else None))
    if (key, before) != verify(frozen, folder, profile):
        raise RuntimeError("Input changed while scoring")
    write_report(target, dict(audit=before, results=reports))
    print("Cue-based simulation only", target)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--freeze", nargs=2, type=Path, metavar=("K_PARENT", "NEW_MANIFEST"))
    group.add_argument("--score", nargs=2, type=Path, metavar=("MANIFEST", "NEW_RECORDING"))
    args = cli.parse_args()
    if args.freeze:
        freeze(args.freeze[0], args.profile, args.freeze[1])
    else:
        compare(*args.score, args.profile)
