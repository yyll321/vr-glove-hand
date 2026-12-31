"""Pre-H evidence and clocked UDP decoder parity. Offline only, no sockets."""
import argparse
import json
from pathlib import Path

import numpy as np

from assess_guarded import (ROOT, GloveOnly, digest, fingerprint, model_for, read_cases,
                             run_case, summary, write_report)
from assess_transition import play
from audit_transition_timing import preview_lead
from guarded_lab import GuardedSession, hint
from transition_lab import readiness
from wa100_guarded import GuardedTransitionPinch


def windows(rec, profile):
    """At 20 Hz inspect only pre-H packets, including the 250 ms lookback."""
    states = []
    for lead in range(1250, -1, -50):
        stamp = rec.reference_us-lead*1000
        i, j = np.searchsorted(rec.t, (stamp-1000000, stamp))
        history = list(zip(rec.t[max(i, j-512):j], rec.raw[max(i, j-512):j]))
        state = readiness(profile, history, stamp, dwell_ms=0)
        states.append(state)
        if lead <= 1000:
            stable = all(s == "STEADY" for s in states[-6:])
            if hint(profile, history, stamp).startswith("STEADY") != stable:
                raise RuntimeError("Session hint mismatch")
    leads = {}
    for ms in (200, 250):
        n = ms//50+1
        leads[ms] = next((1250-50*i for i in range(5, len(states))
                          if all(s == "STEADY" for s in states[i+1-n:i+1])), None)
    if leads[250] != preview_lead(rec, profile):
        raise RuntimeError("Disagreement with frozen 250 ms preview")
    reason = ("offered" if leads[250] is not None else
              "brief" if "STEADY" in states[5:] else
              "limit" if "LIMIT" in states[5:] else "unstable")
    return dict(session=rec.name, leads=leads, reason=reason,
                windows="".join(s[0] for s in states))


def parity(rec, profile, model):
    """Repack local angles as HandDriver JSON, never resetting at cue boundaries."""
    session = GuardedSession(model, profile)
    cursor = 0
    accepted = None

    def step(state):
        nonlocal cursor, accepted
        if state.steps == 1:
            state.pinch = GuardedTransitionPinch(profile.axis)
        stamp = int(rec.t[0])+(state.steps-1)*5000
        while cursor < len(rec.t) and rec.t[cursor] <= stamp:
            t = int(rec.t[cursor])
            if t >= rec.reference_us and accepted is None:
                accepted = session.calibrate(rec.reference_us)
            values = [{"Name": f"r{i}", "Value": float(v)} for i, v in enumerate(rec.raw[cursor])]
            packet = json.dumps({profile.role: {"Parameter": values}}).encode()
            if not session.receive(packet, "offline", t):
                raise RuntimeError("Packet rejected")
            cursor += 1
        if stamp >= rec.reference_us and accepted is None:
            accepted = session.calibrate(rec.reference_us)
        other = session.trial
        if (not session.advance(stamp) or state.steps != other.steps
                or not np.array_equal(state.cmd, other.cmd)
                or not np.array_equal(state.d.qpos, other.d.qpos)
                or not np.array_equal(state.d.qvel, other.d.qvel)):
            raise RuntimeError(f"Session mismatch {rec.name} at tick {state.steps}")

    base = play(rec, profile, "k", model, on_step=step)
    if base["h_ok"] != accepted:
        raise RuntimeError("H mismatch")
    return base["ticks"]


def files(profile):
    here = Path(__file__).resolve()
    return dict(guarded=fingerprint(profile), audit=digest(here), sources={
        f.name: digest(f) for f in (here.with_name("guarded_lab.py"),
                                    here.with_name("transition_lab.py"),
                                    here.with_name("audit_transition_timing.py"),
                                    here.parents[2]/"Tools/handdriver_packet.py")})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    snapshot = files(args.profile)
    profile = GloveOnly.load(args.profile)
    records = read_cases(args.folders, profile.role)
    model = model_for("free")
    audits = []
    previews = {200: [], 250: []}
    for rec in records:
        status = windows(rec, profile)
        status["ticks"] = parity(rec, profile, model)
        audits.append(status)
        if rec.source == "paired":
            continue
        cache = {}
        for dwell, lead in status["leads"].items():
            if lead is None:
                continue
            if lead not in cache:
                row = run_case(rec, profile, model, "l", substeps=True, lead=lead)
                if not row["h_ok"]:
                    raise RuntimeError("Preview signaled an invalid H")
                cache[lead] = row
            previews[dwell].append(cache[lead])
    if snapshot != files(args.profile):
        raise RuntimeError("Changed inputs")
    print("Parity checks", sum(s["ticks"] for s in audits))
    for dwell, group in previews.items():
        if group:
            print(dwell, summary(group))
    write_report(args.out, dict(files=snapshot, audits=audits, short=previews))


if __name__ == "__main__":
    main()
