"""Loopback U2 service. Receive six WA100 actuator targets and publish actual qpos."""

import argparse
from itertools import combinations
import json
import math
from pathlib import Path
import socket
import time

import mujoco as mj
import numpy as np

from u1_stream import LOGS, PUBLISH_EVERY, TIMESTEP, frame, load_hand


PORT = 15002
PROTOCOL = "wa100-u2-v1"
WATCHDOG_S = 0.200
CLOSE_RAD_S = math.radians(100)
OPEN_RAD_S = math.radians(160)
CONTACT_TOLERANCE_M = 1e-5
RESUME_CHANGE_RAD = math.radians(0.5)
REPORTS = LOGS.parent / "U2"


class Hand:
    def __init__(self):
        self.mapping, self.model, self.addresses = load_hand()
        self.data = mj.MjData(self.model)
        model = self.model
        if model.nu != 6 or model.neq != 5:
            raise ValueError("U2 requires six position actuators and five equality constraints")
        joints = model.actuator_trnid[:, 0]
        self.active = model.jnt_qposadr[joints]
        self.low = np.maximum(model.jnt_range[joints, 0], model.actuator_ctrlrange[:, 0])
        self.high = np.minimum(model.jnt_range[joints, 1], model.actuator_ctrlrange[:, 1])
        self.names = [model.joint(joint).name for joint in joints]
        palm = model.geom("base_link_mesh").id
        digits = {i: model.body(model.geom_bodyid[i]).name.split("_")[0]
                  for i in range(model.ngeom) if i != palm}
        # CAD hulls overlap where parts fit together (e.g., the thumb mounting pocket).
        # Inspect independent digits, every fingertip vs the palm, and the nonadjacent thumb links.
        pairs = [(a, b) for a, b in combinations(digits, 2) if digits[a] != digits[b]]
        pairs += [(palm, model.geom(f"{digit}_Finger_L2_mesh").id)
                  for digit in ("Index", "Middle", "Ring", "Little")]
        thumb_root = model.geom("Thumb_L1_mesh").id
        thumb_tip = model.geom("Thumb_L3_mesh").id
        pairs += [(palm, thumb_tip), (thumb_root, thumb_tip)]
        self.pairs = np.array(pairs)
        self.broad_phase_distance = np.sum(model.geom_rbound[self.pairs], axis=1) + 0.001
        self.guard_target = None
        self.guard_pair = None
        self.holding = False
        self.reason = "awaiting_input"
        self.steps = self.physics_steps = self.guard_trips = self.clamped_packets = 0
        self.max_ramp_deg_s = self.max_accepted_penetration_m = self.max_guard_candidate_penetration_m = 0.0
        mj.mj_forward(model, self.data)

    def clip_command(self, values):
        target = np.clip(values, self.low, self.high)
        self.clamped_packets += int(not np.array_equal(target, values))
        return target

    def minimum_distance(self):
        positions = self.data.geom_xpos[self.pairs]
        nearby = np.linalg.norm(positions[:, 0] - positions[:, 1], axis=1) <= self.broad_phase_distance
        distance, pair = 0.001, None
        for a, b in self.pairs[nearby]:
            depth = mj.mj_geomDistance(self.model, self.data, a, b, 0.001, None)
            if depth < distance:
                distance, pair = depth, (int(a), int(b))
        return distance, pair

    def hold(self, reason):
        if not self.holding:
            self.data.qvel[:] = 0
            self.data.qacc_warmstart[:] = 0
            self.data.ctrl[:] = np.clip(self.data.qpos[self.active], self.low, self.high)
            mj.mj_forward(self.model, self.data)
        self.reason = reason
        self.holding = True

    def tick(self, target):
        self.steps += 1
        next_time = self.steps * TIMESTEP
        if target is None:
            self.hold("input_timeout")
        elif self.guard_target is not None and np.max(np.abs(target - self.guard_target)) < RESUME_CHANGE_RAD:
            self.hold("collision_guard")
        else:
            self.guard_target = self.guard_pair = None
            self.holding = False
            self.reason = "tracking"
            last_pose = self.data.qpos.copy()
            delta = target - self.data.ctrl
            increment = np.clip(delta, -OPEN_RAD_S * TIMESTEP, CLOSE_RAD_S * TIMESTEP)
            self.data.ctrl[:] += increment
            self.max_ramp_deg_s = max(self.max_ramp_deg_s, float(np.rad2deg(np.max(np.abs(increment)) / TIMESTEP)))
            mj.mj_step(self.model, self.data)
            self.physics_steps += 1
            if not np.isfinite(self.data.qpos).all() or not np.isfinite(self.data.qvel).all():
                raise RuntimeError("Nonfinite WA100 simulation state")
            mj.mj_kinematics(self.model, self.data)
            distance, pair = self.minimum_distance()
            if distance < -CONTACT_TOLERANCE_M:
                self.max_guard_candidate_penetration_m = max(self.max_guard_candidate_penetration_m, -distance)
                self.guard_trips += 1
                self.guard_target = target.copy()
                self.guard_pair = [self.model.geom(i).name for i in pair]
                self.data.qpos[:] = last_pose
                self.hold("collision_guard")
            else:
                self.max_accepted_penetration_m = max(self.max_accepted_penetration_m, -distance)
        # Time still advances at 1 ms in a watchdog or contact hold. The hand state is frozen.
        self.data.time = next_time

    def evidence(self):
        return {"model": "wa100.xml", "step_s": TIMESTEP, "clock_steps": self.steps,
                "physics_steps": self.physics_steps, "active_order": self.names, "checked_geom_pairs": len(self.pairs),
                "command_limits_rad": np.column_stack((self.low, self.high)).tolist(),
                "max_ramp_deg_s": self.max_ramp_deg_s, "clamped_packets": self.clamped_packets,
                "guard_trips": self.guard_trips, "contact_tolerance_m": CONTACT_TOLERANCE_M,
                "max_accepted_penetration_m": self.max_accepted_penetration_m,
                "max_guard_candidate_penetration_m": self.max_guard_candidate_penetration_m,
                "warnings": sum(entry.number for entry in self.data.warning)}


def decode_command(packet, *, with_wrist=False):
    if len(packet) > 1400:
        raise ValueError("U2 packet too long")
    command = json.loads(packet)
    if not isinstance(command, dict) or command.get("protocol") != PROTOCOL:
        raise ValueError("Wrong U2 command protocol")
    session, seq, received = (command.get(name) for name in ("session", "seq", "glove_rx_us"))
    if any(type(value) is not int or value <= 0 or value >= 2**63 for value in (session, seq, received)):
        raise ValueError("Invalid U2 session, sequence or timestamp")
    targets = command.get("target_rad")
    if not isinstance(targets, list) or len(targets) != 6 or any(
            type(value) not in (int, float) or not math.isfinite(value) for value in targets):
        raise ValueError("Expected exactly six finite actuator targets in radians")
    if with_wrist:
        wrist = command.get("wrist_target_m")
        if not isinstance(wrist, list) or len(wrist) != 2 or any(
                type(value) not in (int, float) or not math.isfinite(value) for value in wrist):
            raise ValueError("Expected finite wrist X and Z targets in metres")
        targets = targets + wrist
    return session, seq, received, np.asarray(targets, dtype=float)


def serve(port, duration, stop_file=None, *, world=None, report_dir=REPORTS):
    hand = Hand() if world is None else world
    run = time.time_ns()
    peer, target = None, None
    session = seq = received = accepted = malformed = stale = 0
    deadline = -math.inf
    report_dir.mkdir(parents=True, exist_ok=True)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as relay:
        relay.bind(("127.0.0.1", port))
        relay.setblocking(False)
        start = time.perf_counter()
        mode = "U3" if world is not None else "U2"
        print(f"{mode} listening on 127.0.0.1:{port}: {', '.join(hand.names)}", flush=True)
        try:
            while duration is None or time.perf_counter() - start < duration:
                if stop_file and hand.steps % 250 == 0 and stop_file.is_file():
                    break
                for _ in range(64):
                    try:
                        payload, address = relay.recvfrom(1401)
                    except BlockingIOError:
                        break
                    except ConnectionResetError:
                        continue
                    try:
                        client, command, stamp, values = decode_command(payload, with_wrist=world is not None)
                    except (ValueError, OverflowError, TypeError):
                        malformed += 1
                        continue
                    now = time.perf_counter()
                    age = (time.time_ns() // 1000 - stamp) / 1e6
                    if age < -0.005 or age >= WATCHDOG_S or client < session or (
                            client == session and (command <= seq or address != peer)) or (
                            client != session and now < deadline):
                        stale += 1
                        continue
                    peer, session, seq, received = address, client, command, stamp
                    target = hand.clip_command(values)
                    deadline = now + WATCHDOG_S - max(0, age)
                    accepted += 1
                hand.tick(target if time.perf_counter() < deadline else None)
                if peer is not None and hand.steps % PUBLISH_EVERY == 0:
                    packet = frame(hand.mapping, hand.data, hand.addresses, run, hand.steps, "u3" if world else "u2")
                    packet.update(command_session=session, command_seq=seq, glove_rx_us=received,
                                  hold_reason=hand.reason, guard_pair=hand.guard_pair)
                    if world is not None:
                        packet["world"] = world.state()
                    try:
                        relay.sendto(json.dumps(packet, allow_nan=False, separators=(",", ":")).encode("utf-8"), peer)
                    except ConnectionResetError:
                        pass
                delay = start + hand.steps * TIMESTEP - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
        except KeyboardInterrupt:
            pass
        finally:
            report = hand.evidence() | {"accepted_packets": accepted, "malformed_packets": malformed, "stale_packets": stale}
            (report_dir / "service_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def verify_safety():
    hand = Hand()
    goal = hand.clip_command(hand.model.key("full").ctrl)
    positions = []
    for _ in range(1600):
        hand.tick(goal)
        positions.append(hand.data.qpos.copy())
    closed = np.asarray(positions)
    increments_deg = np.rad2deg(np.diff(closed, axis=0))
    guard = {"reason": hand.reason, "pair": hand.guard_pair, "actual_deg": np.rad2deg(closed[-1]).tolist(),
             "max_step_deg": float(np.max(np.abs(increments_deg))),
             "max_backward_step_deg": max(0.0, float(-np.min(increments_deg))),
             "settled_span_deg": float(np.rad2deg(np.max(np.ptp(closed[-250:], axis=0))))}
    for _ in range(1300):
        hand.tick(np.zeros(6))
    hand.tick(goal)
    for _ in range(220):
        hand.tick(goal)
    last = hand.data.qpos.copy()
    for _ in range(500):
        hand.tick(None)
    stationary = np.array_equal(last, hand.data.qpos) and not np.any(hand.data.qvel)
    forced = hand.clip_command(np.array([2, -1, 2, -1, 2, -1]))
    clipped = bool(np.array_equal(forced, np.where(np.arange(6) % 2 == 0, hand.high, hand.low)))
    bad_packets = 0
    header = {"protocol": PROTOCOL, "session": 1, "seq": 1, "glove_rx_us": time.time_ns() // 1000}
    for values in ([0] * 11, [0] * 5, [0] * 5 + [float("nan")]):
        try:
            decode_command(json.dumps(header | {"target_rad": values}).encode("utf-8"))
        except ValueError:
            bad_packets += 1
    passed = (stationary and clipped and bad_packets == 3 and guard["settled_span_deg"] < 0.1 and
              guard["max_backward_step_deg"] < 0.05 and hand.max_ramp_deg_s <= 160.000001 and
              hand.max_accepted_penetration_m <= CONTACT_TOLERANCE_M and not any(entry.number for entry in hand.data.warning))
    report = hand.evidence() | {"status": "pass" if passed else "fail", "rapid_fist": guard,
                                "disconnect_holds_exact_pose": stationary, "out_of_range_commands_clamped": clipped,
                                "invalid_command_shapes_rejected": bad_packets}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "safety_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=PORT)
    cli.add_argument("--duration", type=float, help="Stop after this many wall seconds")
    cli.add_argument("--stop-file", type=Path, help="Local stop signal used by the Play verification")
    cli.add_argument("--verify-safety", action="store_true")
    args = cli.parse_args()
    if not 1 <= args.port <= 65535 or args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
        cli.error("Invalid port or duration")
    if args.verify_safety:
        verify_safety()
    else:
        serve(args.port, args.duration, args.stop_file)
