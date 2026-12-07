import socket
import struct
import time
import unittest

from protocol import Command, UdpBridge, decode_command, pack_command, pack_discovery, pack_feedback


class PacketTest(unittest.TestCase):
    def test_command_shapes_for_the_five_function_arm(self):
        for mode, count in ((1, 5), (2, 5), (4, 4)):
            values = tuple(float(index) for index in range(count))
            frame = struct.pack(f"<ii{count}f", 5, mode, *values)
            self.assertEqual(pack_command(mode, values), frame)
            self.assertEqual(decode_command(frame), Command(mode, values))
            self.assertIsNone(decode_command(frame[:-1]))
            self.assertIsNone(decode_command(frame + b"\0"))
        self.assertIsNone(decode_command(struct.pack("<ii3f", 5, 3, 0, 0, 0)))
        self.assertIsNone(decode_command(struct.pack("<ii7f", 7, 1, *range(7))))

    def test_feedback_reserves_two_tactile_fields(self):
        frame = pack_feedback((12.5, -2), (0.5,) * 6)
        self.assertEqual(len(frame), 52)
        self.assertEqual(
            struct.unpack("<i5f5fif", frame),
            (5, 12.5, -2.0, 0.0, 0.0, 0.0, 0.5, 0.5, 0.5, 0.5, 0.5, 0, 0.0),
        )
        future = pack_feedback((0,) * 5, (0,) * 5, gripper_status=2, gripper_force=1.5)
        self.assertEqual(struct.unpack("<if", future[-8:]), (2, 1.5))

    def test_discovery_includes_both_ports(self):
        frame = pack_discovery("Shenhao sandbox", 14550, 14551)
        self.assertEqual(len(frame), 34)
        self.assertEqual(
            struct.unpack("<4sBBiHH20s", frame),
            (b"RCD1", 1, 1, 5, 14550, 14551, b"Shenhaosandbox\0\0\0\0\0\0"),
        )


class LoopbackTest(unittest.TestCase):
    def bind_listener(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(1.0)
        return listener

    def command_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as socket_reservation:
            socket_reservation.bind(("127.0.0.1", 0))
            return socket_reservation.getsockname()[1]

    def test_receives_commands_and_sends_udp_feedback_and_discovery(self):
        feedback = self.bind_listener()
        discovery = self.bind_listener()
        command_port = self.command_port()
        feedback_port = feedback.getsockname()[1]
        discovery_port = discovery.getsockname()[1]
        command = Command(1, (0.0, 10.0, -10.0, 0.0, 3.0))
        with UdpBridge(
            command_port=command_port,
            feedback_port=feedback_port,
            discovery_port=discovery_port,
            discovery_name="Shenhao-test",
        ) as bridge, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            endpoint = ("127.0.0.1", command_port)
            sender.sendto(b"malformed", endpoint)
            sender.sendto(pack_command(2, (float("inf"), 0, 0, 0, 0)), endpoint)
            sender.sendto(pack_command(command.mode, command.values), endpoint)
            deadline = time.monotonic() + 1.0
            commands = []
            while not commands and time.monotonic() < deadline:
                commands = bridge.poll(1.0)
                time.sleep(0.001)
            self.assertEqual(commands, [command])

            bridge.publish(command.values, (1.0,) * 5, 1.0)
            self.assertEqual(feedback.recv(128), pack_feedback(command.values, (1.0,) * 5))
            self.assertEqual(
                discovery.recv(128), pack_discovery("Shenhao-test", command_port, feedback_port)
            )

    def test_auto_uses_source_ip_until_timeout_then_broadcast(self):
        command_port = self.command_port()
        with UdpBridge(
            command_port=command_port, broadcast_address="255.255.255.255", discovery_enabled=False
        ) as bridge, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            self.assertEqual(bridge._feedback_destination(1.0), ("255.255.255.255", 14551))
            sender.sendto(pack_command(4, (0, 0, 0, 0)), ("127.0.0.1", command_port))
            deadline = time.monotonic() + 1.0
            commands = []
            while not commands and time.monotonic() < deadline:
                commands = bridge.poll(1.0)
                time.sleep(0.001)
            self.assertEqual(commands, [Command(4, (0.0,) * 4)])
            self.assertEqual(bridge._feedback_destination(4.0), ("127.0.0.1", 14551))
            self.assertEqual(bridge._feedback_destination(4.01), ("255.255.255.255", 14551))


if __name__ == "__main__":
    unittest.main()
