import math
import unittest

from planner import DriveCommand, Planner, forward_position


class PlannerTest(unittest.TestCase):
    def assert_components(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for got, want in zip(actual, expected):
            self.assertAlmostEqual(got, want, places=8)

    def test_urdf_wrist_origin_and_joint_signs(self):
        self.assert_components(forward_position((0.0, 0.0, 0.0)), (0.0, 0.001, 0.8087))
        self.assert_components(
            forward_position((math.pi / 2, -math.pi / 2, 0.0)),
            (-0.001, 0.6807, 0.128),
        )

    def test_joint_velocity_split_and_feedback_relative_gripper(self):
        planner = Planner()
        feedback = (5.0, 0.0, -8.0, 8.0, 190.0)
        self.assertIsNone(planner.step(0.01, feedback))
        self.assertTrue(planner.accept(1, (40.0, -45.0, 12.5, 40.0, 100.0)))
        first = planner.step(0.01, feedback)
        self.assert_components(first.velocity_degrees, (30.0, -30.0, 12.5))
        self.assert_components(first.position_degrees, (8.4, 191.0))

        second = planner.step(0.01, (5.0, 0.0, -8.0, 8.0, 200.0))
        self.assert_components(second.velocity_degrees, first.velocity_degrees)
        self.assert_components(second.position_degrees, (8.8, 201.0))

    def test_cartesian_order_uses_world_rotation_and_one_step_per_packet(self):
        planner = Planner()
        feedback = (350.0, -32.5, 41.0, 350.0, 100.0)
        start = forward_position(tuple(map(math.radians, feedback)))
        self.assertTrue(planner.accept(2, (0.01, 0.02, 0.03, 5.0, 12.0)))
        first = planner.step(0.01, feedback)

        # Configured kp=1 s^-1 means the unsaturated velocities expose the target error.
        target = tuple(math.radians(angle + rate) for angle, rate in zip(feedback, first.velocity_degrees))
        self.assert_components(
            forward_position(target),
            (start[0] - 0.003, start[1] + 0.002, start[2] + 0.001),
        )
        self.assert_components(first.position_degrees, (386.5, 112.0))
        self.assertEqual(planner.step(0.01, feedback), first)

    def test_unreachable_cartesian_target_preserves_motion_joints(self):
        planner = Planner()
        planner.accept(2, (2.0, 0.0, 0.0, 10.0, -5.0))
        result = planner.step(0.01, (0.0, 0.0, 0.0, 0.0, 10.0))
        self.assert_components(result.velocity_degrees, (0.0, 0.0, 0.0))
        self.assert_components(result.position_degrees, (1.0, 5.0))

    def test_resync_and_zero_order(self):
        planner = Planner()
        feedback = (0.0, 0.0, 0.0, 0.0, 20.0)
        planner.accept(1, (4000.0, 0.0, 0.0, 15.0, 10.0))
        result = planner.step(0.01, feedback)
        self.assert_components(result.velocity_degrees, (30.0, 0.0, 0.0))
        self.assert_components(result.position_degrees, (0.0, 20.0))

        planner.accept(1, (0.0,) * 5)
        self.assertEqual(planner.step(0.01, feedback), DriveCommand((0.0, 0.0, 0.0), (0.0, 20.0)))

    def test_mode_four_has_no_action_and_invalid_input_is_ignored(self):
        planner = Planner()
        feedback = (0.0,) * 5
        self.assertTrue(planner.accept(4, (1.0, 2.0, 3.0, 4.0)))
        self.assertIsNone(planner.step(0.01, feedback))
        self.assertFalse(planner.accept(2, (1.0,)))
        self.assertFalse(planner.accept(2, (math.nan,) + (0.0,) * 4))
        self.assertIsNone(planner.step(0.01, feedback))

        self.assertTrue(planner.accept(4, (0.0,) * 4))
        self.assertEqual(planner.step(0.01, feedback), DriveCommand((0.0, 0.0, 0.0), (0.0, 0.0)))


if __name__ == "__main__":
    unittest.main()
