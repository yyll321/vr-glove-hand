"""Drive the simulated WA100 directly from HandDriver's local JSON angle stream."""

import argparse
from contextlib import nullcontext
import json
import math
from pathlib import Path
import socket
from statistics import median
import sys
import time

import mujoco as mj
import numpy as np

from admittance import Admittance, device_units_to_radians, radians_to_device_units
from sim_current import DEFAULT_KT_N
from u2_bridge import Hand, PROTOCOL, TIMESTEP, WATCHDOG_S

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "Tools"))
from handdriver_packet import parse_packet
from wa100_glove_fit import evaluate_free

ACTIVE = ("Thumb_J1", "Thumb_J2", "Index_Finger_J1", "Middle_Finger_J1", "Ring_Finger_J1", "Little_Finger_J1")
MAX_ANGLE_RAD = 1.57
NEUTRAL_SECONDS = 1.0
NEUTRAL_MIN_PACKETS = 12
DEFAULT_PORT = 5555


def load_profile(path):
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(profile, dict) or profile.get("version") != 1 or profile.get("synthetic")
            or profile.get("continuousReady") is not True or not isinstance(profile.get("role"), str)
            or not profile["role"] or profile.get("side") not in ("l", "r")):
        raise ValueError("Select a real profile.json with continuousReady=true.")
    channels = profile["channels"]
    expected = {f"{profile['side']}{index}" for index in range(24)}
    if (not isinstance(channels, list) or not 2 <= len(channels) <= 24 or
            not all(isinstance(name, str) for name in channels) or
            len(set(channels)) != len(channels) or not set(channels) <= expected):
        raise ValueError("The profile's finger channels are invalid.")
    free = profile["free"]
    if not isinstance(free, dict):
        raise ValueError("The profile's mapping coefficients are invalid.")
    if free.get("fingerThumbCoupling") is None:
        free.pop("fingerThumbCoupling", None)
    vectors = [free["neutral"], free["closedShift"]]
    axes = [row["values"] for row in free["axes"]]
    coupling = [row["values"] for row in free.get("fingerThumbCoupling", [])]
    if (len(axes) != 6 or len(coupling) not in (0, 4)
            or not all(len(row) == len(channels) for row in vectors + axes)
            or not all(len(row) == 2 for row in coupling)
            or not all(math.isfinite(value) for row in vectors + axes + coupling for value in row)):
        raise ValueError("The profile's mapping coefficients are invalid.")
    travel = free.get("oppositionRange")
    if travel is not None and not isinstance(travel, dict):
        raise ValueError("Invalid opposition travel calibration.")
    if travel and travel.get("enabled"):
        open_floor, full, flex_start, flex_end, flex_leak = (
            travel[key] for key in ("openDeadbandDegrees", "fullInputDegrees", "flexionStartDegrees",
                                    "flexionEndDegrees", "flexionLeakDegrees"))
        max_degrees = math.degrees(MAX_ANGLE_RAD) + 1e-5
        if not (0 <= open_floor < full <= max_degrees and 0 <= flex_start < flex_end <= max_degrees
                and 0 <= flex_leak <= max_degrees):
            raise ValueError("Invalid opposition travel calibration.")
        match = [travel["matchScale"]]
        labels = ["isolatedFlexion", "combinedThumb"]
        if "indexLeakTrajectory" in travel:
            labels.append("indexLeakTrajectory")
        if "indexLeakScale" in travel:
            match.append(travel["indexLeakScale"])
        for label in labels:
            if not travel[label]:
                raise ValueError("Missing thumb motion references.")
            match.extend(row["values"] for row in travel[label])
        radius = travel["matchRadius"]
        if (not math.isfinite(radius) or radius <= 0 or
                not all(len(row) == len(channels) and all(map(math.isfinite, row)) for row in match)):
            raise ValueError("Invalid thumb motion references.")
    return profile


class GloveInput:
    def __init__(self, profile):
        self.profile = profile
        self.neutral = None if profile.get("useLiveNeutral") else np.zeros(len(profile["channels"]))
        self.neutral_settle_s = 2.0 if (profile["free"].get("oppositionRange") or {}).get("enabled") else 0.0
        self.neutral_samples = []
        self.neutral_start = None
        self.last_stamp = -math.inf
        self.last_target = None
        self.valid_packets = 0
        self.target_packets = 0
        self.sender = None

    def offer(self, packet, stamp, sender=None):
        for role, angles in parse_packet(packet):
            if role == self.profile["role"] and all(name in angles for name in self.profile["channels"]):
                return self.offer_angles(angles, stamp, sender)
        return None

    def offer_angles(self, angles, stamp, sender=None):
        """Evaluate a complete packet from the already-matched HandDriver role."""
        if stamp < self.last_stamp:
            return None
        if sender is not None and self.sender is not None and sender != self.sender:
            if stamp - self.last_stamp < WATCHDOG_S:
                return None
            if self.profile.get("useLiveNeutral"):
                self.neutral = None
            self.last_target = None
        if stamp - self.last_stamp >= WATCHDOG_S:
            self.neutral_samples.clear()
            self.neutral_start = None
        self.sender = sender
        self.last_stamp = stamp
        self.valid_packets += 1
        raw = [angles[name] for name in self.profile["channels"]]
        if self.neutral is None:
            if self.neutral_start is None:
                self.neutral_start = stamp
            elapsed = stamp - self.neutral_start
            if elapsed < self.neutral_settle_s:
                return None
            self.neutral_samples.append(raw)
            if elapsed < self.neutral_settle_s + NEUTRAL_SECONDS or len(self.neutral_samples) < NEUTRAL_MIN_PACKETS:
                return None
            self.neutral = np.array([median(values) for values in zip(*self.neutral_samples)])
            self.neutral_samples.clear()
            print("Open-hand reference ready. WA100 is tracking six targets.", flush=True)

        reference_adjusted = np.asarray(raw) - self.neutral
        self.last_target = MAX_ANGLE_RAD * np.asarray(evaluate_free(self.profile["free"], reference_adjusted))
        self.target_packets += 1
        return self.last_target

    def target(self, now):
        return self.last_target if now - self.last_stamp < WATCHDOG_S else None


def u2_packet(session, sequence, received_us, target):
    return json.dumps({"protocol": PROTOCOL, "session": session, "seq": sequence, "glove_rx_us": received_us,
                       "target_rad": np.asarray(target).tolist()}, separators=(",", ":"), allow_nan=False).encode("utf-8")


def load_replay(path, take, profile):
    frames = []
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            row = json.loads(line)
            if row["take"] != take or row["role"] != profile["role"] or row["side"] != profile["side"]:
                continue
            params = [{"Name": name, "Value": value} for name, value in row["raw"].items()]
            stamp = float(row["t_s"])
            frames.append((stamp, json.dumps({row["role"]: {"Parameter": params}}).encode("utf-8"), row["pose"]))
    if not frames or (profile.get("useLiveNeutral") and frames[0][2] != "open"):
        raise ValueError("Choose a matching take that starts with a recorded open hand.")
    if any(not math.isfinite(row[0]) for row in frames) or any(b[0] < a[0] for a, b in zip(frames, frames[1:])):
        raise ValueError("Replay receive times must be finite and ordered.")
    first = frames[0][0]
    return [(stamp - first, packet, pose) for stamp, packet, pose in frames]


def open_ingress(port):
    relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            relay.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        relay.bind(("127.0.0.1", port))
        relay.setblocking(False)
        return relay
    except OSError:
        relay.close()
        raise


class MotorController:
    def __init__(self, hand, enabled):
        self.hand = hand
        self.enabled = enabled
        self.controllers = None
        self.dofs = hand.model.jnt_dofadr[hand.model.actuator_trnid[:, 0]]
        self.max_offset = 0.0

    def command(self, targets):
        if not self.enabled:
            return targets
        if targets is None:
            self.controllers = None
            return None
        if self.controllers is None:
            self.controllers = [Admittance() for _ in ACTIVE]
        current_mA = np.abs(self.hand.data.qfrc_actuator[self.dofs]) * (1000 / DEFAULT_KT_N)
        shaped = []
        for controller, current, position in zip(self.controllers, current_mA, targets, strict=True):
            sample = controller.step(float(current), radians_to_device_units(float(position)), TIMESTEP)
            self.max_offset = max(self.max_offset, sample.offset_units)
            shaped.append(device_units_to_radians(sample.command_units))
        return np.asarray(shaped)


def display_context(hand, headless, key_callback=None):
    if headless:
        return nullcontext()
    from mujoco import viewer

    return viewer.launch_passive(hand.model, hand.data, key_callback=key_callback,
                                 show_left_ui=False, show_right_ui=False)


def update_display(viewer, glove, hand, targets, replay_pose):
    state = "Hold your glove open for calibration" if glove.neutral is None else hand.reason
    if replay_pose:
        state = f"Recorded {replay_pose} | {state}"
    actual = np.rad2deg(hand.data.qpos[hand.active])
    desired = "Waiting for glove" if targets is None else "  ".join(f"{value:5.1f}" for value in np.rad2deg(targets))
    viewer.set_texts((None, mj.mjtGridPos.mjGRID_TOPLEFT,
                      "WA100\nGoal deg\nActual deg\nAxes",
                      f"{state}\n{desired}\n{'  '.join(f'{value:5.1f}' for value in actual)}\nOpp / Flex / Index / Middle / Ring / Little"))
    viewer.sync()


def run(profile, args, replay, relay):
    hand = Hand()
    if tuple(hand.names) != ACTIVE:
        raise ValueError("The WA100 actuator order does not match the glove profile.")
    glove = GloveInput(profile)
    control = MotorController(hand, args.admittance)
    run_id = time.time_ns() // 1000
    emitted = 0
    replay_index = 0
    pose = None
    summaries = {}
    hold_steps = 0
    real_time = replay is None or not args.headless or args.forward_port is not None
    duration = args.duration if args.duration is not None else (replay[-1][0] + .4 if replay else None)

    def input_packet(packet, stamp, sender=None):
        nonlocal emitted
        received_us = time.time_ns() // 1000
        target = glove.offer(packet, stamp, sender)
        if target is not None and args.forward_port is not None:
            emitted += 1
            relay.sendto(u2_packet(run_id, emitted, received_us, target),
                         ("127.0.0.1", args.forward_port))

    from wa100_monitor import CurrentPanel
    panel = CurrentPanel(hand.model)
    with display_context(hand, args.headless, panel.key) as viewer, panel:
        if viewer is not None:
            with viewer.lock():
                viewer.cam.type = mj.mjtCamera.mjCAMERA_FREE
                viewer.cam.lookat[:] = (0, 0, .107)
                viewer.cam.distance = .49
                viewer.cam.azimuth = 128
                viewer.cam.elevation = -18
        start = time.perf_counter()
        wall_clock = lambda: time.perf_counter() - start
        while (viewer is None or viewer.is_running()) and (duration is None or hand.steps * TIMESTEP < duration):
            step_time = hand.steps * TIMESTEP
            if replay is None:
                for _ in range(64):
                    try:
                        packet, address = relay.recvfrom(65535)
                    except (BlockingIOError, ConnectionResetError):
                        break
                    input_packet(packet, wall_clock(), address)
                now = wall_clock()
            else:
                while replay_index < len(replay) and replay[replay_index][0] <= step_time:
                    stamp, packet, pose = replay[replay_index]
                    input_packet(packet, stamp)
                    replay_index += 1
                now = step_time

            desired = glove.target(now)
            with (viewer.lock() if viewer is not None else nullcontext()):
                target = control.command(desired)
                if target is None:
                    hold_steps += 1
                hand.tick(None if target is None else hand.clip_command(target))
            if pose is not None and desired is not None:
                row = summaries.setdefault(pose, {"target_deg": [], "actual_deg": []})
                if hand.steps % 20 == 0:
                    row["target_deg"].append(np.rad2deg(desired).tolist())
                    row["actual_deg"].append(np.rad2deg(hand.data.qpos[hand.active]).tolist())
            if viewer is not None and hand.steps % 17 == 0:
                panel.update(viewer, hand.data, available=desired is not None,
                             status="等待手套" if desired is None else "接触保护" if hand.holding else "实时仿真")
                update_display(viewer, glove, hand, desired, pose)
            if real_time:
                delay = start + hand.steps * TIMESTEP - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)

    return hand.evidence() | {
        "mode": "saved_replay" if replay else "live_udp",
        "role": profile["role"],
        "handdriver_channels": profile["channels"],
        "neutral_ready": glove.neutral is not None,
        "accepted_glove_packets": glove.valid_packets,
        "target_packets": glove.target_packets,
        "profile_index_pinch_ready": profile.get("indexPinchReady", False),
        "forwarded_u2_packets": emitted,
        "hold_steps": hold_steps,
        "final_hold_reason": hand.reason,
        "admittance_a4b_enabled": control.enabled,
        "max_admittance_offset_units": control.max_offset,
        "pose_median_deg": {name: {field: np.median(rows, axis=0).tolist()
                                   for field, rows in values.items() if rows}
                            for name, values in summaries.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--replay", type=Path)
    source.add_argument("--standalone-live", action="store_true",
                        help="Bench only. Own the raw HandDriver input while Unity is stopped.")
    parser.add_argument("--take", type=int, default=2)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--duration", type=float)
    parser.add_argument("--forward-port", type=int, help="Also emit adapted U2 targets to this loopback port.")
    parser.add_argument("--admittance", action="store_true", help="Enable current-based A4b compliance.")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if (not 1 <= args.port <= 65535 or
            (args.forward_port is not None and (not 1 <= args.forward_port <= 65535 or args.forward_port == args.port))):
        parser.error("Use valid, separate UDP input and output ports.")
    if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
        parser.error("--duration must be a positive number of seconds.")
    try:
        profile = load_profile(args.profile)
        replay = load_replay(args.replay, args.take, profile) if args.replay else None
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"WA100 role {profile['role']} profile {args.profile} | continuous mapping", flush=True)
    if replay:
        print(f"Replaying {len(replay)} saved packets, take {args.take}.", flush=True)
        ingress = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    else:
        try:
            ingress = open_ingress(args.port)
        except OSError as exc:
            parser.error(f"Cannot listen on 127.0.0.1:{args.port}. Close the other receiver or use another HandDriver port. {exc}")
        print(f"Listening on 127.0.0.1:{args.port}. Hold the glove open until the open-hand reference is ready.", flush=True)
    with ingress:
        report = run(profile, args, replay, ingress)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Packets {report['accepted_glove_packets']}, targets {report['target_packets']}, "
          f"MuJoCo warnings {report['warnings']}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
