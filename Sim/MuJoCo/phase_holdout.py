"""Local, prospective paired M/N holdout. Never overwrite M's manifest or reports."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from assess_phase import (ROOT, GloveOnly, digest, fingerprint, model_for, read_cases,
                          score, summary, write_report)
from audit_transition_timing import preview_lead
import sampled_holdout as parent


def protocol(profile):
    return dict(files=fingerprint(profile), verifier=digest(__file__), primary=["m", "n"],
                force_ms=1, secondary="first-250")


def freeze(source, profile, output):
    prior = json.loads(source.read_text(encoding="utf8"))
    if ("phase" in prior or prior.get("sampled") != parent.protocol(profile)
            or prior["transition"] != parent.settings(profile)
            or prior["configuration"] != parent.configuration(profile)
            or prior["role"] != GloveOnly.load(profile).role):
        raise ValueError("Use the matching original M manifest")
    known = [*ROOT.glob("*/glove.csv"), *parent.PAIRED.glob("*/capture.jsonl")]
    data = dict(prior, m_sha256=digest(source), phase=protocol(profile),
                prior_inputs=sorted(set(prior["prior_inputs"]).union(digest(f) for f in known)),
                frozen_at=datetime.now().astimezone().isoformat())
    write_report(output, data)
    print("Local N cutoff", output, data["frozen_at"])


def verify(frozen, folder, profile):
    data = json.loads(frozen.read_text(encoding="utf8"))
    if data.get("phase") != protocol(profile):
        raise ValueError("Missing or changed phase comparison")
    return parent.verify(frozen, folder, profile)


def compare(frozen, folder, profile):
    key, before = verify(frozen, folder, profile)
    output = frozen.parent/("phase-score-"+key[:16]+".json")
    if output.exists():
        raise FileExistsError("Already scored")
    predictor = GloveOnly.load(profile)
    records = read_cases([folder], predictor.role)
    leads = [preview_lead(r, predictor) for r in records]
    model = model_for("free")
    reports = []
    for name in ("m", "n"):
        for label, timing in (("fixed", [0]*len(records)), ("first-250", leads)):
            rows = [score(rec, predictor, model, name, lead=b)
                    for rec, b in zip(records, timing) if b is not None]
            reports.append(dict(mode=name, condition=label, attempts=len(records),
                                withheld=len(records)-len(rows), rows=rows,
                                stats=summary(rows) if rows else None))
    if (key, before) != verify(frozen, folder, profile):
        raise RuntimeError("Input changed while scoring")
    write_report(output, dict(audit=before, results=reports))
    print("Cue-based simulation only", output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--freeze", nargs=2, type=Path, metavar=("M_PARENT", "NEW_MANIFEST"))
    group.add_argument("--score", nargs=2, type=Path, metavar=("MANIFEST", "NEW_RECORDING"))
    args = cli.parse_args()
    if args.freeze:
        freeze(args.freeze[0], args.profile, args.freeze[1])
    else:
        compare(*args.score, args.profile)
