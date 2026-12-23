"""Exercise the ROS 1 host core at 100 Hz, without a ROS master or live output."""

from argparse import Namespace
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from arm_model import ArmSimulation
from planner import forward_position
from ros_driver import RosMotion, VR_SIM_START
from ros_joint_servo import (Admittance, JOINT_NAMES, JointServo, SIM_LIMITS, jacobian,
                             ordered_feedback, parameters, topics)
from sandbox import source_workspace, WINDOWS_SOURCE


class RosServoTest(unittest.TestCase):
    def setUp(self):
        self.servo = JointServo(SIM_LIMITS, (6, 6, 6))
        self.t = 100.0
        self.seq = 0
        self.q = [12., -25., 38., 17., 60.]
        self.goal = [14., -26.7, 39.6, 19., 75.]

    def update(self, force=None):
        self.servo.feedback(JOINT_NAMES, self.q, self.t, self.t, self.t)
        if force is not None:
            self.servo.wrench("base_link", force, self.t, self.t, self.t)

    def send(self, action, **extra):
        self.seq += 1
        data = dict(type="control", mode="joint_abs", robotType="5", stream="hand", seq=self.seq,
                    epoch=self.servo.epoch, feedback_seq=self.servo.sample, action=action,
                    arm_motion=True, gripper_motion=True, target=self.goal)
        data.update(extra)
        return self.servo.command(json.dumps(data), self.t)

    def prime(self):
        self.update()
        self.assertFalse(self.send("drive"))
        self.assertTrue(self.send("idle"))
        self.assertTrue(self.send("drive"))
        self.assertGreater(self.servo.tick(self.t)[0][0], 0)

    def test_named_feedback_and_topic_separation(self):
        self.assertEqual(ordered_feedback(JOINT_NAMES[::-1], self.q[::-1]), tuple(self.q))
        self.assertIsNone(ordered_feedback(["Joint2"] * 5, self.q))
        self.assertIsNone(ordered_feedback(JOINT_NAMES, [0] * 4))
        for mode in ("preview", "sim"):
            self.assertFalse(set(topics(mode)[2:]) & set(topics("hardware")[2:]))
        self.assertEqual(topics("hardware")[1:],
                         ("/erob_joint_state_real", "/target_velocity", "/target_position_order"))
        with self.assertRaises(ValueError):
            parameters(Namespace(mode="hardware", limits=None, admittance=False))
        with self.assertRaises(ValueError):
            parameters(Namespace(mode="hardware", limits="unused", admittance=True))

    def test_ros_vr_plant_uses_only_namespaced_topics_and_velocity_expires(self):
        ros = Mock()
        messages = SimpleNamespace(JointState=object, String=str)
        arm = Mock()
        arm.positions.return_value = VR_SIM_START
        with patch.dict(sys.modules, {"rospy": ros, "sensor_msgs.msg": messages, "std_msgs.msg": messages}), \
                patch("ros_driver.monotonic", return_value=self.t):
            plant = RosMotion(arm, vr_sim=True)
            plant.on_velocity(SimpleNamespace(name=JOINT_NAMES[:3], velocity=[.1, .2, .3]))
        arm.reset.assert_called_once_with(VR_SIM_START)
        self.assertEqual(ros.Publisher.call_args_list[0][0][0], topics("sim")[1])
        self.assertEqual([call[0][0] for call in ros.Subscriber.call_args_list], list(topics("sim")[2:]))
        self.assertEqual(plant.commands(arm, self.t)[0], (.1, .2, .3))
        self.assertEqual(plant.commands(arm, self.t + .22)[0], (0., 0., 0.))

    def test_expiry_replay_and_duplicate_source(self):
        self.prime()
        old = self.servo.epoch
        self.assertFalse(self.send("drive", stream="other"))
        self.assertFalse(self.send("drive", seq=1))
        for i in range(22):
            self.t += .01
            self.update()
            if i == 16:
                self.assertFalse(self.send("drive", feedback_seq=1))
            v, p = self.servo.tick(self.t)
        self.assertEqual(v, [0] * 3)
        self.assertEqual(tuple(self.q[3:]), p)
        self.assertNotEqual(old, self.servo.epoch)
        self.assertFalse(self.send("drive", epoch=old))

    def test_missing_feedback_and_repeated_ros_stamp(self):
        self.prime()
        self.servo.feedback(JOINT_NAMES, self.q, self.t, self.t, self.t)
        self.assertFalse(self.servo.fresh(self.t))
        self.assertEqual(self.servo.tick(self.t), ([0] * 3, None))
        self.t += 0.05
        self.prime()
        self.assertEqual(self.servo.tick(self.t + .11), ([0] * 3, None))
        self.assertFalse(self.servo.active)

    def test_release_and_tracking_faults(self):
        self.prime()
        self.assertTrue(self.send("idle"))
        self.assertEqual(self.servo.tick(self.t), ([0] * 3, tuple(self.q[3:])))
        self.assertTrue(self.send("drive", arm_motion=False))
        self.assertEqual(self.servo.tick(self.t)[0], [0] * 3)
        self.assertFalse(self.send("drive", target=[float('nan')] * 5))
        self.assertFalse(self.servo.active)
        self.assertEqual(self.servo.tick(self.t)[0], [0] * 3)

    def test_idle_gripper_does_not_accumulate_encoder_noise(self):
        self.update()
        self.assertTrue(self.send("idle"))
        self.assertTrue(self.send("drive", gripper_motion=False))
        self.servo.tick(self.t)
        self.t += .01
        self.q[4] += .12
        self.update()
        self.assertTrue(self.send("drive", gripper_motion=False))
        self.assertEqual(self.servo.tick(self.t)[1][1], 60.)
        self.t += .01
        self.q[4] += 20.
        self.update()
        self.assertEqual(self.servo.tick(self.t)[0], [0] * 3)
        self.assertFalse(self.servo.active)

    def test_jacobian_matches_fk_and_singular_posture_is_bounded(self):
        q = np.deg2rad(self.q[:3])
        numerical = [(np.subtract(forward_position(q + h), forward_position(q - h))) / 2e-6
                     for h in np.eye(3) * 1e-6]
        np.testing.assert_allclose(np.array(numerical).T, jacobian(self.q), atol=1e-8)
        admittance = Admittance()
        for _ in range(240):
            dq = admittance.correction([0] * 5, [8, 0, 0], .01)
            self.assertLessEqual(np.linalg.norm(dq), 2.000001)
            self.assertLessEqual(np.linalg.norm(admittance.x), 0.006001)

    def test_force_loss_invalidates_lease(self):
        self.servo = JointServo(SIM_LIMITS, (6, 6, 6), admittance=True)
        self.update()
        self.assertFalse(self.send("idle"))
        self.t += .01
        self.update([0, 2, 0])
        self.assertTrue(self.send("idle"))
        self.assertTrue(self.send("drive"))
        self.servo.tick(self.t)
        for _ in range(11):
            self.t += .01
            self.update()
            output = self.servo.tick(self.t)
        self.assertFalse(self.servo.active)
        self.assertEqual(output[0], [0] * 3)
        np.testing.assert_array_equal(self.servo.compliance.x, np.zeros(3))

    def test_mujoco_tracking_yield_and_return(self):
        self.servo = JointServo(SIM_LIMITS, (6, 6, 6), admittance=True)
        arm = ArmSimulation(source_workspace(WINDOWS_SOURCE))
        arm.reset(self.q)
        for i in range(900):
            self.t += .01
            self.q = arm.positions().tolist()
            self.update([0, 3.5 if 300 <= i < 600 else 0, 0])
            if i == 0:
                self.assertTrue(self.send("idle"))
            if i % 3 == 0:
                self.assertTrue(self.send("drive"))
            velocity, position = self.servo.tick(self.t)
            self.assertLessEqual(max(np.abs(velocity)) * 6, 5.000001)
            for _ in range(5):
                arm.step(velocity, position)
            if i == 299:
                nominal = arm.positions()
                np.testing.assert_allclose(nominal, self.goal, atol=.12)
            if i == 599:
                loaded = arm.positions()
                self.assertAlmostEqual(self.servo.compliance.x[1], .003, places=6)
        def xyz(q):
            return np.array(forward_position(np.deg2rad(q)))
        contact = (xyz(loaded) - xyz(nominal)) * 1000
        residual = np.linalg.norm(xyz(arm.positions()) - xyz(nominal)) * 1000
        print(f"MuJoCo deg {nominal.round(4)} | synthetic +3.5 N Y -> {contact.round(4)} mm | return {residual:.4f} mm")
        self.assertTrue(2.7 < contact[1] < 3.3)
        self.assertLess(residual, .1)


if __name__ == "__main__":
    unittest.main()
