"""Offline measured WA100 hinge frames for the Unity U1 reader. No network I/O."""
import argparse
import json
from pathlib import Path

import numpy as np

from assess_wearable import ROOT, H_MODES, GloveOnly, model_for, load_paired, load_recording, replay
from assess_wearable_transfer import episodes
from assess_transition import VARIANTS, play
from audit_transition_reentry import ReentryCheck
from diagnose_transition_offset import shifted
from wa100_guarded import GuardedTransitionPinch
from sampled_lab import ReplayClock, SampledPinch
from wa100_phase import PhasePinch
from phase_limit import LimitedPinch
from u1_stream import frame, unity_anchor_fixture, PUBLISH_EVERY, TIMESTEP


def select_recording(folder, role, segment, episode=None):
    if episode is not None:
        if segment is not None or (folder/"capture.jsonl").is_file():
            raise ValueError("Select a short-protocol episode or a paired segment")
        rec = load_recording(folder, role)
        for part in episodes(rec):
            if part.name == f"{rec.name}#{episode}":
                return part
        raise ValueError("No hover-touch-release episode at that cue index")
    if not (folder/"capture.jsonl").is_file():
        if segment is not None:
            raise ValueError("--segment requires a paired recording")
        return load_recording(folder, role)
    if segment is None:
        raise ValueError("Specify one original paired --segment number")
    matches = [r for r in load_paired(folder, role) if r.name == f"{folder.name}#{segment}"]
    if len(matches) != 1:
        raise ValueError("Segment missing or excluded by annotations")
    return matches[0]


def export(folder, model_path, out, mode, segment=None, episode=None, offset=0, clip=False, lead=0):
    profile = GloveOnly.load(model_path)
    rec = select_recording(folder, profile.role, segment, episode)
    transition = mode in VARIANTS or mode in ("j-60", "k-veto", "l", "m", "n", "nl")
    if lead and not transition:
        raise ValueError("H timing controls are for explicit transition modes")
    if offset or clip:
        if not transition or not offset:
            raise ValueError("Synthetic offset requires a transition mode and a nonzero shift")
        rec = shifted(rec, offset, offset, clip)
    explicit = transition or mode in H_MODES or mode == "pinch"
    if explicit and not rec.reference_us:
        raise ValueError("Select a paired segment or a short-protocol episode for H")
    if not explicit and episode is not None:
        raise ValueError("Use a full continuous recording for automatic modes")
    model = model_for("free")
    mapping = json.loads(Path(__file__).with_name("u1_joint_map.json").read_text(encoding="utf8"))
    anchors = unity_anchor_fixture(mapping)
    indexes = [model.joint(row["mjcf_joint"]).id for row in mapping["joints"]
               if row["status"] == "mapped"]
    if (len(set(indexes)) != 11 or model.joint("wrist").id in indexes
            or not np.isclose(model.opt.timestep, TIMESTEP)):
        raise ValueError("Expected 11 U1 hinges and a separate wrist")
    addresses = model.jnt_qposadr[indexes]
    if out.exists():
        raise FileExistsError("Choose a new replay directory")
    frames = []
    controller = {"m": SampledPinch, "n": PhasePinch, "nl": LimitedPinch}.get(mode)
    clock = ReplayClock(rec, controller(profile.axis)) if controller else None

    def emit(state):
        if mode == "k-veto" and state.steps == 1:
            state.pinch = ReentryCheck(profile.axis)
        if mode == "l" and state.steps == 1:
            state.pinch = GuardedTransitionPinch(profile.axis)
        if clock:
            clock(state)
        step = state.steps*state.substeps
        if step % PUBLISH_EVERY == 0:
            # Export actual coupled qpos. Do not send setpoints or prompt labels.
            packet = frame(mapping, state.d, addresses, 1, step, mode)
            frames.append(json.dumps(packet, allow_nan=False, separators=(",", ":"))+"\n")

    # Reuse the scoring loop and check H before creating any playback artifacts.
    runner = play if transition else replay
    result = runner(rec, profile, "k" if mode in ("k-veto", "l", "m", "n", "nl") else mode, model,
                    on_step=emit, h_lead_ms=lead)
    if result["h_ok"] is False or not frames:
        raise ValueError("Empty replay or rejected H calibration")
    if sum(map(len, frames)) > 32*1024*1024:
        raise ValueError("Recording exceeds the Unity viewer's 32 MB limit")
    out.mkdir(parents=True, exist_ok=False)
    (out/"anchors.json").write_text(json.dumps(anchors, allow_nan=False), encoding="utf8")
    with (out/"frames.jsonl").open("x", encoding="utf8", newline="\n") as dest:
        dest.writelines(frames)
    print(len(frames), "U1 frames in", out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("recording", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--mode", choices=["free", "temporal", "relative", "opposition",
                                       *H_MODES, "pinch", "j-60", *VARIANTS, "k-veto", "l", "m", "n", "nl"],
                     default="temporal")
    cli.add_argument("--lead-ms", type=int, default=0, help="Use an earlier H inside the reference phase")
    cli.add_argument("--offset-deg", type=int, default=0, choices=(-5, 0, 5),
                     help="Synthetic r0/r2 shift, including H. Offline stress test only.")
    cli.add_argument("--clip", action="store_true", help="Clip shifted angles to observed ranges")
    subset = cli.add_mutually_exclusive_group()
    subset.add_argument("--segment", type=int, help="Original paired segment number (before exclusions)")
    subset.add_argument("--episode", type=int, help="Hover cue index after # in a transfer report")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    export(args.recording, args.profile, args.out, args.mode, args.segment, args.episode,
           args.offset_deg, args.clip, args.lead_ms)
