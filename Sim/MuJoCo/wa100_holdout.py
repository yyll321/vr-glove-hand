"""Freeze a WA100 candidate and score one new wearing without fitting a model."""
from argparse import ArgumentParser
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import platform

from assess_wearable import ROOT, GloveOnly, assess, fingerprint, load_recording, load_paired
from wa100_glove_capture import paired_segments
from wa100_temporal import TemporalAssist

B_ORDER = "ready open middle oppose index both little hover touch open ring bend fist touch hover".split()
D_ORDER = ("ready open oppose both open bend open hover touch hover open fist touch open "
           "fist hover open oppose both oppose bend open").split()
PAIRED = ROOT.parent / "ObjectBridge/GloveAnchorsLive"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def configuration(profile):
    result = fingerprint(profile)
    base = Path(__file__).resolve().parents[2]
    result["capture"] = {name: digest(base/"Tools"/name) for name in
                         ("wa100_glove_capture.py", "wa100_usb_capture.py", "handdriver_packet.py")}
    result["holdout_script"] = digest(Path(__file__))
    result["summary_script"] = digest(Path(__file__).with_name("summarize_wearable.py"))
    result["python"] = platform.python_version()
    return result


def freeze(profile, output):
    model = GloveOnly.load(profile)
    TemporalAssist(model)  # fail early if the required image-reviewed axis is absent
    known = list(ROOT.glob("*/glove.csv")) + list(PAIRED.glob("*/capture.jsonl"))
    data = dict(configuration=configuration(profile), role=model.role,
                prior_inputs=sorted({digest(f) for f in known}),
                frozen_at=datetime.now().astimezone().isoformat())
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf8") as stream:
        json.dump(data, stream, indent=2)
    print("Frozen locally", output, data["frozen_at"])


def verify_paired_order(rows, count):
    # A balanced label count alone can still consist entirely of one wrist.
    if count not in (8, 12):
        raise ValueError("Expected 8 or 12 paired segments")
    expected = [(take, pose, wrist) for take, pose, wrist, _ in paired_segments(count//4)]
    last = 0
    for row in rows:
        i = row.get("segment")
        if (not isinstance(i, int) or not 1 <= i <= count or i not in (last, last+1)
                or (row.get("take"), row.get("pose"), row.get("wrist")) != expected[i-1]):
            raise ValueError("Unexpected paired wrist, take or pose order")
        last = i
    if last != count:
        raise ValueError("Missing paired segment")


def verify(freeze_file, folder, profile):
    manifest = json.loads(freeze_file.read_text(encoding="utf8"))
    if configuration(profile) != manifest["configuration"]:
        raise ValueError("Code, dependencies or profile changed after freeze")
    role = manifest["role"]
    cutoff = datetime.fromisoformat(manifest["frozen_at"])
    paired = (folder/"capture.jsonl").is_file()
    source = folder/("capture.jsonl" if paired else "glove.csv")
    key = digest(source)
    if key in manifest["prior_inputs"]:
        raise ValueError("Prior recording: use assess_wearable.py for retrospective replay")
    if paired:
        with source.open(encoding="utf8") as stream:
            started = datetime.fromisoformat(json.loads(next(stream))["utc"])
        modes = ["free", "relative", "temporal", "opposition", "pinch", "h-45", "h-60",
                 "anchored", "joint", "j-index", "j-60"]
        if (folder/"user_annotations.json").exists():
            raise ValueError("Report exclusions separately. Do not filter a prospective run.")
        recordings = load_paired(folder, role)
        with source.open(encoding="utf8") as stream:
            verify_paired_order(map(json.loads, stream), len(recordings))
    else:
        if folder.parent.name in ("UnityPlay", "Live"):
            raise ValueError("Expected a new B, D or paired recording")
        rec = load_recording(folder, role)
        group, order = ("D", D_ORDER) if rec.source == "Angles" else ("B", B_ORDER)
        started = datetime.strptime(folder.name, "%Y%m%d-%H%M%S-%f-"+group).astimezone()
        if [label for label, _, _ in rec.events] != order or any(
                not 6500000 <= b-a <= 8000000 for _, a, b in rec.events[1:]):
            raise ValueError(f"{group} requires all {len(order)-1} holds with the standard 7 s cues")
        modes = ["free", "relative", "temporal", "opposition"]
    if started <= cutoff or started > datetime.now().astimezone():
        raise ValueError("Recording must start after the freeze and before evaluation")
    return modes, key


def score(freeze_file, folder, profile):
    modes, key = verify(freeze_file, folder, profile)
    out = freeze_file.parent / ("score-" + key[:16] + ".json")
    files = ("capture.jsonl", "status.json") if (folder/"capture.jsonl").exists() else (
        "glove.csv", "events.csv", "session.json")
    audit = dict(manifest=digest(freeze_file), inputs={name: digest(folder/name) for name in files})
    assess([folder], modes, profile, out, audit=audit)
    print("Local prompt-based replay. Verify redonning and contact labels separately.", out)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--freeze", type=Path, metavar="NEW_MANIFEST")
    actions.add_argument("--score", nargs=2, type=Path, metavar=("MANIFEST", "NEW_RECORDING"))
    args = parser.parse_args()
    if args.freeze:
        freeze(args.profile, args.freeze)
    else:
        score(*args.score, args.profile)
