"""A local rosbridge-envelope test double. This process has no robot driver."""

import argparse
import asyncio
import json
import math
from pathlib import Path
import time


REPO = Path(__file__).resolve().parents[2]
LOGS = REPO / "Logs" / "B1"
TOPIC = "/b1/dry_run/single_joint"
JOINT = "preview_joint_1"
PORT = 19090
LIMIT_DEG = 3.0
SPEED_DEG_S = 1.0
LEASE_S = 0.2
MOCK_ZERO_DEG = 24.0
SCENARIOS = ("release", "timeout", "disconnect")
SENDERS = {"unity": ("unity_editor", "unity.jsonl", "unity_value_deg"),
           "transport": ("dotnet_fixture", "transport_fixture.jsonl", "fixture_input_deg")}


def utc_us():
    return time.time_ns() // 1000


def append(record):
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / "receiver.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")


class MockJoint:
    def __init__(self):
        self.position = self.target = MOCK_ZERO_DEG
        self.updated = time.monotonic()
        self.deadline = None
        self.last_move = None
        self.faulted = False
        self.seq = 0
        self.session = self.scenario = self.sender = None
        self.last = {}

    def read(self):
        now = time.monotonic()
        step = SPEED_DEG_S * (now - self.updated)
        distance = self.target - self.position
        self.position += math.copysign(min(step, abs(distance)), distance)
        self.updated = now
        return self.position

    def log(self, event, intent=None, **details):
        intent = intent if intent is not None else self.last
        position = self.read()
        append({
            "mode": "offline_loopback", "source": "mock_receiver", "event": event,
            "session": self.session, "scenario": self.scenario, "joint": JOINT, "sender_source": self.sender,
            "seq": intent.get("seq"), "command_unix_us": intent.get("command_unix_us"),
            "unity_value_deg": intent.get("unity_value_deg"), "fixture_input_deg": intent.get("fixture_input_deg"),
            "command_value_deg": intent.get("command_value_deg") if event in {"accepted", "rejected"} else None,
            "measured_value_deg": None, "mock_encoder_deg": position, "mock_sample_monotonic_s": self.updated,
            **details,
        })

    def stop_and_hold(self, event, faulted, received=None):
        self.target = self.read()
        elapsed_ms = None if self.last_move is None else (self.updated - self.last_move) * 1000
        self.deadline = None
        self.faulted = self.faulted or faulted
        held = self.target
        seq = self.seq
        self.log("stop_and_hold", reason=event, mock_confirmed_unix_us=utc_us(), received_unix_us=received,
                 elapsed_ms_since_last_valid_move=elapsed_ms)

        def observe_hold():
            if self.deadline is None and self.seq == seq:
                self.log("hold_observed", reason=event, still_at_stop_angle=abs(self.read() - held) < 1e-12)

        asyncio.get_running_loop().call_later(0.1, observe_hold)

    def intent(self, packet, received):
        validate_packet(packet, received)
        if not self.session:
            self.session = packet["session"]
            self.scenario = packet["scenario"]
            self.sender = packet["source"]
        if ((packet["session"], packet["scenario"], packet["source"]) != (self.session, self.scenario, self.sender)
                or packet["seq"] <= self.seq):
            raise ValueError("A session change or duplicate sequence was rejected.")
        if self.faulted:
            self.log("rejected", packet, reason="latched_after_stop", received_unix_us=received)
            return
        self.seq = packet["seq"]
        self.last = packet
        if packet["action"] == "hold":
            self.stop_and_hold("release", False, received)
            return
        self.read()
        self.target = MOCK_ZERO_DEG + packet["command_value_deg"]
        self.last_move = time.monotonic()
        self.deadline = self.last_move + LEASE_S
        self.log("accepted", received_unix_us=received, mock_confirmed_unix_us=utc_us(),
                 mock_target_deg=self.target, loopback_receive_latency_us=received - packet["command_unix_us"])


def validate_packet(packet, received):
    if (
        not isinstance(packet, dict) or packet.get("joint") != JOINT
        or packet.get("action") not in ("move", "hold") or type(packet.get("seq")) is not int or packet["seq"] < 1
        or type(packet.get("command_unix_us")) is not int
        or not isinstance(packet.get("session"), str) or len(packet["session"]) != 32
        or packet.get("scenario") not in (*SCENARIOS, "manual")
        or packet.get("source") not in ("unity_editor", "dotnet_fixture")
    ):
        raise ValueError("Malformed loopback single-joint packet.")
    field, other = ("unity_value_deg", "fixture_input_deg") if packet["source"] == "unity_editor" else (
        "fixture_input_deg", "unity_value_deg")
    sample = packet.get(field)
    if type(sample) not in (int, float) or not math.isfinite(sample) or other in packet:
        raise ValueError("Invalid or ambiguous virtual angle provenance.")
    age = received - packet["command_unix_us"]
    if not -50_000 <= age <= 200_000:
        raise ValueError("Packet timestamp is outside the local freshness window.")
    if packet["action"] == "move":
        value = packet.get("command_value_deg")
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > LIMIT_DEG:
            raise ValueError("Target is outside the single-joint bounds.")
    elif "command_value_deg" in packet:
        raise ValueError("A hold message must carry no numeric target.")


async def receive(socket):
    from websockets.exceptions import ConnectionClosed

    axis = MockJoint()
    try:
        header = json.loads(await asyncio.wait_for(socket.recv(), 2.0))
        if header != {"op": "advertise", "topic": TOPIC, "type": "std_msgs/String"}:
            raise ValueError("Unexpected advertisement for the isolated test topic.")
        while True:
            remaining = None if axis.deadline is None else axis.deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                axis.stop_and_hold("timeout", True)
                continue
            try:
                text = await asyncio.wait_for(socket.recv(), remaining)
            except TimeoutError:
                axis.stop_and_hold("timeout", True)
                continue
            received = utc_us()
            if axis.deadline is not None and time.monotonic() >= axis.deadline:
                axis.stop_and_hold("timeout", True)
            envelope = json.loads(text)
            if envelope.get("op") != "publish" or envelope.get("topic") != TOPIC:
                raise ValueError("Unexpected rosbridge operation or topic.")
            axis.intent(json.loads(envelope["msg"]["data"]), received)
    except ConnectionClosed:
        pass
    except (AttributeError, TypeError, KeyError, ValueError, TimeoutError) as error:
        if axis.deadline is not None:
            axis.stop_and_hold("invalid_input", True)
        axis.log("protocol_error", reason=str(error))
        await socket.close(code=1008, reason="invalid offline test message")
    finally:
        if axis.deadline is not None:
            axis.stop_and_hold("disconnect", True)


async def serve():
    from websockets.asyncio.server import serve as websocket_serve

    async with websocket_serve(receive, "127.0.0.1", PORT, max_size=4096, max_queue=4, close_timeout=0.25):
        print(f"B1_LOOPBACK_LISTENING ws://127.0.0.1:{PORT}/", flush=True)
        await asyncio.Future()


def records(name):
    return [json.loads(line) for line in (LOGS / name).read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def verify(sender):
    sender_source, filename, input_field = SENDERS[sender]
    sent = records(filename)
    receiver = records("receiver.jsonl")
    checks = {}
    for reason in SCENARIOS:
        source = [row for row in sent if row["scenario"] == reason and row["source"] == sender_source]
        session = source[-1]["session"] if source else None
        source = {row["seq"]: row for row in source if row["session"] == session}
        journal = [row for row in receiver if row["session"] == session and row["scenario"] == reason]
        moves = [row for row in journal if row["event"] == "accepted"]
        stopped = [row for row in journal if row["event"] == "stop_and_hold" and row["reason"] == reason]
        held = [row for row in journal if row["event"] == "hold_observed" and row["reason"] == reason
                and row["still_at_stop_angle"]]
        latencies = [row["loopback_receive_latency_us"] for row in moves]
        bounded_and_matched = bool(moves) and all(
            row["seq"] in source and row["command_unix_us"] == source[row["seq"]]["command_unix_us"]
            and row["sender_source"] == sender_source and row[input_field] == source[row["seq"]][input_field]
            and abs(row["command_value_deg"]) <= LIMIT_DEG and row["command_value_deg"] == source[row["seq"]]["command_value_deg"]
            and row["command_unix_us"] <= row["received_unix_us"] <= row["mock_confirmed_unix_us"]
            and abs(row["mock_encoder_deg"] - MOCK_ZERO_DEG) <= LIMIT_DEG
            for row in moves)
        late_rejected = reason != "timeout" or any(
            row["event"] == "rejected" and row["reason"] == "latched_after_stop" for row in journal)
        offline_labels = all(row["measured_value_deg"] is None for row in (*journal, *source.values()))
        if sender == "transport":
            offline_labels = offline_labels and all(row["unity_value_deg"] is None for row in (*journal, *source.values()))
        samples = [row for row in journal if "mock_sample_monotonic_s" in row]
        speeds = [abs(b["mock_encoder_deg"] - a["mock_encoder_deg"])
                  / (b["mock_sample_monotonic_s"] - a["mock_sample_monotonic_s"])
                  for a, b in zip(samples, samples[1:]) if b["mock_sample_monotonic_s"] > a["mock_sample_monotonic_s"]]
        max_speed = max(speeds, default=0.0)
        passed = (bounded_and_matched and late_rejected and offline_labels and bool(stopped) and bool(held)
                  and any(abs(row[input_field]) > abs(row["command_value_deg"]) for row in moves)
                  and max_speed <= SPEED_DEG_S + 1e-6
                  and abs(stopped[0]["mock_encoder_deg"] - MOCK_ZERO_DEG) > 0.01)
        checks[reason] = {
            "status": "pass" if passed else "fail", "session": session, "matched_moves": len(moves),
            "measured_value_field_empty": offline_labels, "late_frame_rejected_when_required": late_rejected,
            "max_loopback_receive_latency_us": max(latencies) if latencies else None,
            "mock_max_observed_speed_deg_s": max_speed,
            "stop_ms_since_last_valid_move": stopped[0]["elapsed_ms_since_last_valid_move"] if stopped else None,
            "mock_hold_confirmed": bool(held),
            "mock_stop_angle_deg": stopped[0]["mock_encoder_deg"] if stopped else None,
        }
        print(f"{checks[reason]['status'].upper()} {reason}")
    report = {
        "scope": "offline loopback with the B1 C# sender and rosbridge-envelope test double",
        "sender_source": sender_source, "unity_editor_exercised": sender == "unity",
        "status": "pass" if all(row["status"] == "pass" for row in checks.values()) else "fail",
        "hardware_status": "pending_robot_driver_and_site_test",
        "limits": {"joint": JOINT, "relative_deg": LIMIT_DEG, "mock_speed_deg_s": SPEED_DEG_S,
                   "receiver_timeout_ms": LEASE_S * 1000},
        "checks": checks,
    }
    (LOGS / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return int(report["status"] != "pass")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("serve", "verify"))
    parser.add_argument("--sender", choices=tuple(SENDERS), default="unity")
    args = parser.parse_args()
    if args.operation == "serve":
        asyncio.run(serve())
    else:
        raise SystemExit(verify(args.sender))


if __name__ == "__main__":
    main()
