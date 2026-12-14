"""Absolute-control lease and feedback regression checks."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from manipulator_absolute_link import AbsoluteLink, COMMAND, LOCAL, SIM_LIMITS, native_frame


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch("manipulator_absolute_link.time.monotonic", return_value=100.0))
        gateway = SimpleNamespace(
            broadcast_state=Mock(),
            encode_command_frame=lambda frame: COMMAND.pack(b"ctl", 5, 1, *frame["target"]),
            UDP_SENDER=SimpleNamespace(send=Mock(return_value=COMMAND.size), describe_target=lambda: "sandbox"),
        )
        self.link = AbsoluteLink(gateway, LOCAL, 0, LOCAL, 14661, SIM_LIMITS)
        self.addCleanup(self.link.close)
        self.send = gateway.UDP_SENDER.send

    def feedback(self, encoding="sfb-le"):
        self.link.on_state({"type": "feedback", "arm": 5, "encoding": encoding, "joint_position": [0] * 5})

    def submit(self, action, seq, *, stream="test", epoch=None, target=None):
        frame = dict(native_frame(target or [2, -2, 1, 1, 15]), action=action, seq=seq, stream=stream,
                     epoch=epoch or self.link.epoch, feedback_seq=self.link.feedback_count,
                     arm_motion=True, gripper_motion=True)
        self.link.command(json.dumps(frame).encode())

    def test_idle_primes_limits_release_and_replay(self):
        self.feedback()
        self.submit("drive", 1)
        self.send.assert_not_called()
        self.submit("idle", 2)
        self.submit("drive", 3)
        payload = COMMAND.unpack(self.send.call_args.args[0])
        self.assertEqual(payload[:3], (b"ctl", 5, 1))
        self.assertAlmostEqual(payload[3], SIM_LIMITS.rate[0] / 30)
        self.submit("drive", 3)
        self.submit("idle", 4, stream="another client")
        self.assertEqual(self.send.call_count, 1)
        self.submit("idle", 4)
        self.assertEqual(COMMAND.unpack(self.send.call_args.args[0])[3:], (0.0,) * 5)
        self.assertTrue(self.link.ready)
        self.assertFalse(self.link.active)

    def test_feedback_and_command_expire_without_reopening_the_old_lease(self):
        self.feedback()
        self.submit("idle", 1)
        self.submit("drive", 2)
        epoch = self.link.epoch
        self.clock.return_value += 0.30
        self.submit("drive", 3, epoch=epoch)
        self.assertFalse(self.link.active)
        self.assertTrue(self.link.hold_sent)
        self.assertNotEqual(self.link.epoch, epoch)
        self.assertEqual(COMMAND.unpack(self.send.call_args.args[0])[3:], (0.0,) * 5)
        self.feedback(encoding="legacy-le")
        self.submit("idle", 4)
        self.submit("drive", 5)
        self.assertEqual(self.send.call_count, 2)

    def test_bounds_cannot_lead_stale_actuator_or_exceed_rate(self):
        actual = [0] * 5
        result = SIM_LIMITS.bound([100] * 5, actual, actual, 0.02, True, False)
        self.assertEqual(result, [0.1] * 4 + [0])
        self.assertIsNone(SIM_LIMITS.bound([100] * 5, [20] * 5, actual, 0.02, True, True))


if __name__ == "__main__":
    unittest.main()
