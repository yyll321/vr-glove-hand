"""Local ROS-TCP v0.7 test peer for ShenhaoRosPoseChecks.Loopback.

No ROS master or hardware. Only the two simulation String topics are supported.
Run from a Python with MuJoCo, pass the printed port to the editor batch test.
"""
import json
from pathlib import Path
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from arm_model import ArmSimulation
from ros_driver import VR_SIM_START
from ros_joint_servo import JointServo, JOINT_NAMES, SIM_LIMITS, topics
from sandbox import WINDOWS_SOURCE, source_workspace


def sized(data):
    return struct.pack("<I", len(data)) + data


def read_field(reader):
    length = reader.read(4)
    if not length:
        raise EOFError
    size, = struct.unpack("<I", length)
    if size > 16384:
        raise ValueError("Unexpected test packet length")
    return reader.read(size)


def run(client, arm):
    root = topics("sim")[0]
    servo = JointServo(SIM_LIMITS, [6, 6, 6])
    lock = threading.Lock()
    done = threading.Event()
    registered = set()
    events = set()

    def send(topic, data):
        packet = json.dumps(data, allow_nan=False).encode()
        client.sendall(sized(topic.encode()) + sized(sized(packet) if topic.startswith("/") else packet))

    def receive():
        try:
            with client.makefile("rb") as reader:
                while True:
                    topic, body = read_field(reader).decode(), read_field(reader)
                    if topic in ("__publish", "__subscribe"):
                        msg = json.loads(body)
                        suffix = "/command" if topic == "__publish" else "/state"
                        assert msg["topic"] == root + suffix and msg["message_name"] == "std_msgs/String"
                        if suffix == "/command":
                            assert not msg["latch"] and msg["queue_size"] == 1
                        registered.add(topic)
                    elif topic == root + "/command":
                        assert len(body) == 4 + struct.unpack_from("<I", body)[0]
                        with lock:
                            if servo.command(body[4:], time.monotonic()):
                                events.add(json.loads(body[4:])["action"])
        except (EOFError, ConnectionError):
            pass
        finally:
            done.set()

    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    send("__handshake", dict(version="v0.7.0", metadata=json.dumps(dict(protocol="ROS1"))))
    threading.Thread(target=receive, daemon=True).start()
    deadline = time.monotonic() + 15
    while not done.is_set() and time.monotonic() < deadline:
        start = time.monotonic()
        with lock:
            servo.feedback(JOINT_NAMES, arm.positions().tolist(), start, start, start)
            output = servo.tick(start)
            state = servo.state("sim", start)
        if len(registered) == 2:
            try:
                send(root + "/state", state)
            except ConnectionError:
                break
        for _ in range(5):
            arm.step(*(output or ([0] * 3, None)))
        time.sleep(max(0., start + .01 - time.monotonic()))
    print("Received", sorted(events), "MuJoCo", arm.positions(), flush=True)
    assert {"idle", "drive"} <= events and arm.positions()[3] > 18.8


if __name__ == "__main__":
    model = ArmSimulation(source_workspace(Path(sys.argv[1]) if len(sys.argv) > 1 else WINDOWS_SOURCE))
    model.reset(VR_SIM_START)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(180)
        listener.listen(1)
        print(listener.getsockname()[1], flush=True)
        with listener.accept()[0] as connection:
            run(connection, model)
