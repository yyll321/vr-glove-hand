"""Release checks for the CAD model, motion topic routing and real binary UDP."""

from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic
import unittest

import mujoco
import numpy as np

from arm_model import ArmSimulation
from planner import forward_position
from protocol import FEEDBACK_PACKET, pack_command
from ros_driver import joint_entries
from sandbox import WINDOWS_SOURCE, source_workspace


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.arm = ArmSimulation(source_workspace(WINDOWS_SOURCE))

    def test_urdf_wrist_pose_and_four_joints_match_planner(self):
        for angles in [(0, 0, 0, 0, 0), (18, -27, 43, 68, 180), (-35, 14, -30, -5, 400)]:
            self.arm.reset(angles)
            wrist_id = mujoco.mj_name2id(self.arm.model, mujoco.mjtObj.mjOBJ_BODY, "link4")
            self.assertGreaterEqual(wrist_id, 0)
            np.testing.assert_allclose(self.arm.positions(), angles, atol=1e-10)
            np.testing.assert_allclose(
                self.arm.data.xpos[wrist_id], forward_position(np.deg2rad(angles[:4])), atol=2e-5,
            )

    def test_joint_state_names_keep_sparse_routing(self):
        self.assertEqual(
            list(joint_entries(["joint 5", "Joint6", "bare", "Joint2"], [90, 99, 7, -20])),
            [(5, 90), (3, 7), (2, -20)],
        )
        self.assertEqual(list(joint_entries([], [3, 4])), [(1, 3), (2, 4)])

    def test_tracks_absolute_targets_on_all_five_channels(self):
        target = (2.0, -1.7, 1.6, 2.0, 15.0)
        for _ in range(1500):
            self.arm.step(position_degrees=target)
        np.testing.assert_allclose(self.arm.positions(), target, atol=0.3)


class SandboxUdpTest(unittest.TestCase):
    def test_external_controller_moves_the_plant_and_reads_feedback(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as feedback, socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM,
        ) as controller, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reserve:
            feedback.bind(("127.0.0.1", 0))
            reserve.bind(("127.0.0.1", 0))
            command_port = reserve.getsockname()[1]
            reserve.close()
            endpoint = ("127.0.0.1", command_port)
            feedback.settimeout(4.0)
            process = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).with_name("sandbox.py")), "--headless",
                 "--command-port", str(command_port), "--feedback-port", str(feedback.getsockname()[1]),
                 "--no-discovery", "--seconds", "9"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            try:
                first = FEEDBACK_PACKET.unpack(feedback.recv(512))
                self.assertEqual(first[0], 5)
                packet = first
                deadline = monotonic() + 1.1
                while monotonic() < deadline:
                    controller.sendto(pack_command(1, (20, 0, 0, 0, 30)), endpoint)
                    packet = FEEDBACK_PACKET.unpack(feedback.recv(512))
                self.assertGreater(packet[1] - first[1], 5.0)
                self.assertGreater(packet[5] - first[5], 0.1)
                self.assertTrue(np.isfinite(packet[6:11]).all())
                # The real eRob field is mA, quantized by its rated-current values.
                np.testing.assert_array_equal(np.mod(packet[6:11], [18, 18, 12, 12, 6]), 0)
                self.assertGreater(max(abs(value) for value in packet[6:11]), 100.0)
                self.assertEqual(packet[-2:], (0, 0.0))

                before_cartesian = packet
                deadline = monotonic() + 1.15
                while monotonic() < deadline:
                    controller.sendto(pack_command(2, (-0.01, 0, 0, 16, 4)), endpoint)
                    packet = FEEDBACK_PACKET.unpack(feedback.recv(512))
                self.assertGreater(max(abs(packet[i] - before_cartesian[i]) for i in (2, 3)), 0.25)
                self.assertGreater(packet[4] - before_cartesian[4], 0.1)
                self.assertGreater(packet[5] - before_cartesian[5], 0.1)
                controller.sendto(pack_command(1, (0,) * 5), endpoint)
                settle_until = monotonic() + 0.7
                while monotonic() < settle_until:
                    packet = FEEDBACK_PACKET.unpack(feedback.recv(512))
                stopped_at = packet[1]
                settle_until = monotonic() + 0.35
                while monotonic() < settle_until:
                    packet = FEEDBACK_PACKET.unpack(feedback.recv(512))
                self.assertLess(abs(packet[1] - stopped_at), 0.5)
            finally:
                if process.poll() is None:
                    process.terminate()
                output, _ = process.communicate(timeout=5)
                if "Traceback" in output:
                    self.fail(output)


if __name__ == "__main__":
    unittest.main()
