"""Use Unity as the joint_abs input of the revised ManipulatorUI gateway."""

import argparse
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
import importlib
from ipaddress import IPv4Address
import json
import math
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time

if __name__ == "__main__":
    # The embeddable Windows Python uses a ._pth file and omits the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from manipulator_ui_link import DEFAULT_UI, DEFAULT_WORKSPACE, LOCAL, arm_package, coerce_port, serve_ui


COMMAND = struct.Struct("<3sii5f")
SIM_FEEDBACK = struct.Struct("<3si11fi")
FEEDBACK_AGE = 0.25
COMMAND_GAP = 0.25
HOLD_AGE = 0.5
JOINTS = 5


def native_frame(target):
    return {"type": "control", "mode": "joint_abs", "robotType": "5", "target": target}


def five_angles(values):
    if (isinstance(values, (list, tuple)) and len(values) == JOINTS
            and all(type(value) in (int, float) and -100000.0 < value < 100000.0 for value in values)):
        return tuple(float(value) for value in values)
    return None


def clamp(value, low, high):
    return min(high, max(low, value))


@dataclass(frozen=True)
class Limits:
    low: tuple
    high: tuple
    rate: tuple
    lead: tuple

    @classmethod
    def load(cls, path):
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        low, high, rate, lead = (five_angles(raw[key]) for key in
                                 ("min_deg", "max_deg", "max_deg_s", "max_follow_error_deg"))
        if (any(value is None for value in (low, high, rate, lead))
                or any(a >= b or r <= 0 or e <= 0 for a, b, r, e in zip(low, high, rate, lead))):
            raise ValueError("Every limit field must contain five finite values in J1–J5 order")
        return cls(low, high, rate, lead)

    def unsafe(self, positions):
        return any(not lo - 0.15 <= q <= hi + 0.15 for q, lo, hi in zip(positions, self.low, self.high))

    def bound(self, requested, actual, previous, dt, arm, gripper):
        target = []
        for i, (value, measured) in enumerate(zip(requested, actual)):
            lo, hi = self.low[i], self.high[i]
            if not (arm if i < 4 else gripper):
                target.append(clamp(measured, lo, hi))
                continue
            lead = self.lead[i]
            step = self.rate[i] * dt
            low = max(lo, measured - lead, previous[i] - step)
            high = min(hi, measured + lead, previous[i] + step)
            if low > high:
                return None
            target.append(clamp(value, low, high))
        return target

    def hold(self, actual):
        return [clamp(q, lo, hi) for q, lo, hi in zip(actual, self.low, self.high)]


SIM_LIMITS = Limits((-170, -105, -140, -180, 0), (170, 105, 140, 180, 400),
                    (5, 5, 5, 5, 24), (3, 3, 3, 3, 12))


class AbsoluteLink:
    def __init__(self, gateway, bind_host, command_port, unity_host, ws_port, limits):
        self.gateway = gateway
        self.bind_host = bind_host
        self.unity_host = unity_host
        self.command_port = command_port
        self.ws_port = ws_port
        self.limits = limits
        self.broadcast = gateway.broadcast_state
        self.lock = threading.Lock()
        self.running = threading.Event()
        self.running.set()
        self.feedback = deque(maxlen=64)
        self.actual = None
        self.last_feedback = -math.inf
        self.last_encoding = ""
        self.last_command = -math.inf
        self.target = None
        self.feedback_count = self.command_count = 0
        self.hold_sent = False
        self.reason = "waiting for five-axis sfb feedback"
        self.reset_lease()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind((bind_host, command_port))
            self.socket.settimeout(0.03)
        except OSError:
            self.socket.close()
            raise

    def reset_lease(self):
        self.epoch = secrets.token_hex(12)
        self.stream = ""
        self.seq = self.forwarded = 0
        self.ready = self.active = False

    def fresh(self, now):
        return self.actual is not None and now - self.last_feedback <= FEEDBACK_AGE

    def on_state(self, payload):
        if payload.get("type") != "feedback" or payload.get("arm") != JOINTS:
            self.broadcast(payload)
            return
        angles = five_angles(payload.get("joint_position"))
        if angles is None:
            return
        now = time.monotonic()
        with self.lock:
            self.last_encoding = payload.get("encoding", "")
            compatible = self.last_encoding in ("sfb-le", "sfb-be") and not self.limits.unsafe(angles)
            if compatible:
                self.actual = angles
                self.last_feedback = now
                self.feedback_count += 1
                self.feedback.append((self.feedback_count, now))
                if self.reason == "waiting for five-axis sfb feedback":
                    self.reason = "waiting for Unity grip release"
            else:
                self.actual = None
                self.feedback.clear()
                if self.active or self.ready:
                    self.stop("incompatible feedback", now)
                self.reason = "joint limits or sfb format mismatch"
            state = dict(payload, unity_epoch=self.epoch, unity_feedback_seq=self.feedback_count,
                         unity_protocol_ready=compatible, unity_active=self.active,
                         unity_stream=self.stream, unity_ready=self.ready,
                         unity_accepted_seq=self.forwarded, unity_target=self.target)
        self.broadcast(state)

    def forward(self, target):
        try:
            # Identical encoder and sender to GatewayWsHandler.handle_command_text.
            return self.gateway.UDP_SENDER.send(self.gateway.encode_command_frame(native_frame(target))) == COMMAND.size
        except OSError as error:
            self.gateway.log(f"Unity joint_abs UDP write failed: {error}")
            return False

    def hold_current(self, now):
        self.hold_sent = False
        if self.active and self.actual is not None and now - self.last_feedback <= HOLD_AGE:
            hold = self.limits.hold(self.actual)
            self.hold_sent = self.forward(hold)
            if self.hold_sent:
                self.target = hold
        self.active = False

    def stop(self, reason, now):
        self.hold_current(now)
        self.reset_lease()
        self.reason = reason

    def command(self, packet):
        try:
            frame = json.loads(packet)
        except (UnicodeError, ValueError, RecursionError):
            return
        if not isinstance(frame, dict):
            return
        action = frame.get("action")
        stream = frame.get("stream")
        seq = frame.get("seq")
        if (not isinstance(stream, str) or not 1 <= len(stream) <= 40
                or type(seq) is not int or not 0 < seq < 2**53):
            return
        with self.lock:
            # Check the watchdog before considering any packet that arrived after an outage.
            now = time.monotonic()
            self.check_timeout(now)
            if frame.get("epoch") != self.epoch or (stream == self.stream and seq <= self.seq):
                return
            if action == "hold" and stream == self.stream:
                self.stop("Unity released control", now)
                return
            feedback_seq = frame.get("feedback_seq")
            if (not self.fresh(now) or type(feedback_seq) is not int or
                    not any(n == feedback_seq and now - at <= FEEDBACK_AGE for n, at in self.feedback)):
                return
            if action == "idle":
                if self.active:
                    if stream != self.stream:
                        return
                    self.hold_current(now)
                    if not self.hold_sent:
                        self.stop("robot UDP hold failed", now)
                        return
                self.stream, self.seq = stream, seq
                self.ready = True
                self.reason = "Unity ready"
                return
            if action != "drive" or not self.ready or stream != self.stream:
                return
            target = five_angles(frame.get("target"))
            arm, gripper = frame.get("arm_motion"), frame.get("gripper_motion")
            if (frame.get("type") != "control" or frame.get("mode") != "joint_abs" or frame.get("robotType") != "5"
                    or not target or type(arm) is not bool or type(gripper) is not bool or not (arm or gripper)):
                return
            dt = clamp(now - self.last_command, 0.0, 0.05) if self.active else 1 / 30
            previous = self.target if self.active else self.actual
            bounded = self.limits.bound(target, self.actual, previous, dt, arm, gripper)
            if bounded is None:
                self.stop("joint tracking exceeded the configured range", now)
                return
            if not self.forward(bounded):
                self.stop("robot UDP send failed", now)
                return
            self.target = bounded
            self.seq = self.forwarded = seq
            self.last_command = now
            self.command_count += 1
            self.active = True
            self.reason = "Unity joint_abs active"

    def check_timeout(self, now):
        if self.active and (now - self.last_command > COMMAND_GAP or not self.fresh(now)):
            self.stop("command or robot feedback timed out", now)
        elif self.ready and not self.fresh(now):
            self.stop("robot feedback timed out", now)

    def serve(self):
        while self.running.is_set():
            try:
                data, address = self.socket.recvfrom(2048)
            except TimeoutError:
                pass
            except OSError as error:
                if not self.running.is_set():
                    break
                if getattr(error, "winerror", None) not in (10040, 10054):
                    self.gateway.log(f"Unity absolute UDP input closed: {error}")
                    break
            else:
                if address[0] == self.unity_host:
                    self.command(data)
            with self.lock:
                self.check_timeout(time.monotonic())
        with self.lock:
            self.stop("Unity UDP listener stopped", time.monotonic())

    def status(self):
        with self.lock:
            return {"mode": "joint_abs", "robot": self.gateway.UDP_SENDER.describe_target(),
                    "unity_command": f"{self.bind_host}:{self.command_port}",
                    "unity_feedback": f"ws://{self.bind_host}:{self.ws_port}/state",
                    "command_frames": self.command_count, "feedback_frames": self.feedback_count,
                    "feedback_fresh": self.fresh(time.monotonic()), "feedback_encoding": self.last_encoding,
                    "ready": self.ready, "active": self.active, "hold_sent": self.hold_sent,
                    "actual": self.actual, "target": self.target, "status": self.reason}

    def close(self):
        self.running.clear()
        with self.lock:
            if self.active:
                self.stop("gateway stopped", time.monotonic())
        self.socket.close()


class AbsoluteSimulation:
    """Loopback-only plant for the new ctl/sfb wire protocol."""

    def __init__(self, command_port, feedback_port):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((LOCAL, command_port))
        self.socket.setblocking(False)
        self.feedback_target = (LOCAL, feedback_port)
        self.next_feedback = 0.0
        self.target = None
        self.expires = 0.0

    def reset(self, arm):
        self.target = None

    def commands(self, arm, now):
        actual = arm.positions()
        while True:
            try:
                packet, source = self.socket.recvfrom(2048)
            except BlockingIOError:
                break
            if source[0] == LOCAL and len(packet) == COMMAND.size:
                magic, robot, mode, *angles = COMMAND.unpack(packet)
                if (magic, robot, mode) == (b"ctl", 5, 1) and five_angles(angles):
                    self.target = SIM_LIMITS.hold(angles)
                    self.expires = now + COMMAND_GAP
        if self.target is None or now > self.expires:
            self.target = tuple(actual)
            self.expires = math.inf
        return None, self.target

    def publish(self, arm, now):
        if now < self.next_feedback:
            return
        self.next_feedback = now + 1 / 30
        packet = SIM_FEEDBACK.pack(b"sfb", 5, *arm.positions(), *arm.current_feedback(), 0.0, 0)
        self.socket.sendto(packet, self.feedback_target)

    def running(self):
        return True

    def close(self):
        self.socket.close()


def serve_plant(args, robot_port, robot_feedback):
    from arm_model import ArmSimulation
    from sandbox import run, source_workspace

    arm = ArmSimulation(source_workspace(args.source))
    plant = AbsoluteSimulation(robot_port, robot_feedback)
    print(f"MuJoCo joint_abs ctl/sfb ready on {LOCAL}:{robot_port}", flush=True)
    try:
        run(arm, plant, headless=args.headless, duration=None)
    finally:
        plant.close()


def serve_gateway(args, robot_port, robot_feedback, limits):
    ui_root = args.ui_root.resolve()
    if not (ui_root / "index.html").is_file() or not (ui_root / "udp_gateway.py").is_file():
        raise ValueError(f"Could not find the revised ManipulatorUI at {ui_root}")
    robot = str(args.robot_host or LOCAL)
    bind = str(args.unity_bind)
    unity = str(args.unity_host or args.unity_bind)
    os.environ.update(UI_SERVER_HOST=LOCAL, UI_SERVER_PORT=str(args.http_port),
                      UDP_GATEWAY_HOST=LOCAL, UDP_WS_PORT=str(args.ws_port), ROBOT_COMMAND_HOST=robot,
                      ROBOT_COMMAND_PORT=str(robot_port), ROBOT_FEEDBACK_PORT=str(robot_feedback),
                      ROBOT_FEEDBACK_BIND_HOST=LOCAL if robot == LOCAL else "0.0.0.0",
                      HAPTIC_ENABLED="false", SIGMA7_ENABLED="false", OMNI_FORCE_ENABLED="false", STATE_PUSH_HZ="0")
    sys.path.insert(0, str(ui_root))
    gateway = importlib.import_module("udp_gateway")
    ui = importlib.import_module("ui_server")
    probe = [1.5, -2, 3.25, -4, 15]
    if gateway.encode_command_frame(native_frame(probe)) != COMMAND.pack(b"ctl", 5, 1, *probe):
        raise ValueError("This UI does not encode five-axis joint_abs as ctl/5/1; use the revised outer project")

    class MonitorSocket(gateway.GatewayWsHandler):
        def handle_command_text(self, _text):
            self.send_json({"ok": False, "error": "Unity 绝对角接管控制，网页用于监视"})

    class StateServer(gateway.ThreadedTcpServer):
        def verify_request(self, _request, address):
            return address[0] in (LOCAL, unity)

    with ExitStack() as stack:
        link = AbsoluteLink(gateway, bind, args.command_port, unity, args.ws_port, limits)
        stack.callback(link.close)
        gateway.feedback_source_allowed = lambda source: source == robot
        gateway.broadcast_state = link.on_state
        http = stack.enter_context(serve_ui(ui, arm_package(args.source), args.ws_port, link, args.three_module,
                                           operator="Unity 绝对角"))
        servers = [stack.enter_context(StateServer((address, args.ws_port), MonitorSocket))
                   for address in dict.fromkeys((LOCAL, bind))]
        if args.robot_host is None:
            cmd = [sys.executable, "-B", "-X", "utf8", __file__, "--plant", "--source", str(args.source),
                   "--robot-command-port", str(robot_port), "--robot-feedback-port", str(robot_feedback)]
            if args.headless:
                cmd.append("--headless")
            plant = subprocess.Popen(cmd)

            def close_plant():
                if plant.poll() is None:
                    plant.terminate()
                    plant.wait(timeout=5)

            stack.callback(close_plant)
        for target in (gateway.feedback_loop, gateway.ws_write_watchdog, link.serve,
                       *(server.serve_forever for server in servers)):
            threading.Thread(target=target, daemon=True).start()
        for server in servers:
            stack.callback(server.shutdown)
        print(f"ManipulatorUI http://{LOCAL}:{args.http_port} | Unity UDP {bind}:{args.command_port} | "
              f"feedback ws://{bind}:{args.ws_port}/state | robot {robot}:{robot_port} ctl/5/1", flush=True)
        http.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-root", type=Path, default=DEFAULT_UI)
    parser.add_argument("--source", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--three-module", type=Path)
    parser.add_argument("--unity-bind", type=IPv4Address, default=IPv4Address(LOCAL))
    parser.add_argument("--unity-host", type=IPv4Address, help="allowed PICO/Unity IPv4, default is loopback")
    parser.add_argument("--robot-host", type=IPv4Address, help="enable the real ctl/sfb controller at this IPv4")
    parser.add_argument("--limits", type=Path, help="measured real-arm joint range/rate/lead JSON")
    parser.add_argument("--command-port", type=coerce_port, default=14660)
    parser.add_argument("--ws-port", type=coerce_port, default=14661)
    parser.add_argument("--http-port", type=coerce_port, default=4263)
    parser.add_argument("--robot-command-port", type=coerce_port)
    parser.add_argument("--robot-feedback-port", type=coerce_port)
    parser.add_argument("--headless", action="store_true", help="sandbox without a window")
    parser.add_argument("--plant", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    unity = args.unity_host or args.unity_bind
    for address in (args.unity_bind, unity, args.robot_host):
        if address and (address.is_unspecified or address.is_multicast or int(address) == 0xFFFFFFFF):
            parser.error("Specify fixed unicast IPv4 addresses")
    if args.unity_bind.is_loopback != unity.is_loopback:
        parser.error("Use two loopback addresses or the computer and PICO LAN addresses")
    if not args.unity_bind.is_loopback and (args.unity_host is None or unity == args.unity_bind):
        parser.error("Set --unity-host to the PICO/Unity device's IPv4")
    if args.robot_host and (args.robot_host.is_loopback or args.robot_host in (args.unity_bind, unity) or not args.limits):
        parser.error("Real control requires a distinct robot IPv4 and verified --limits")
    if args.three_module and not args.three_module.is_file():
        parser.error("--three-module must point to three.module.js")
    command = args.robot_command_port or (14550 if args.robot_host else 14650)
    feedback = args.robot_feedback_port or (14551 if args.robot_host else 14651)
    try:
        if args.plant:
            serve_plant(args, command, feedback)
        else:
            limits = Limits.load(args.limits) if args.limits else SIM_LIMITS
            serve_gateway(args, command, feedback, limits)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, AttributeError, KeyError) as error:
        parser.exit(2, f"ManipulatorUI joint_abs: {error}\n")


if __name__ == "__main__":
    main()
