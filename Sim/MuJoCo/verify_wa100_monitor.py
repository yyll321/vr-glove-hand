"""Regression tests for the WA100 workbench. No display or hardware required."""
import json
from unittest.mock import patch
import unittest

import numpy as np

import wa100_monitor as monitor


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = monitor.load_hand()[1]
        cls.gains = cls.model.actuator_gainprm.copy()
        cls.book = monitor.workbook(cls.model)

    def test_all_actions_and_channels(self):
        data = self.book
        self.assertEqual(data["drives"], [0, 1, 3, 5, 7, 9])
        self.assertEqual(len(data["parts"]), 12)
        self.assertEqual(len(data["pads"]), 5)
        self.assertEqual(len(data["clips"]), 10)
        np.testing.assert_array_equal(self.model.actuator_gainprm, self.gains)
        for name, clip in data["clips"].items():
            with self.subTest(action=name):
                frames = np.array(clip["rows"])
                self.assertEqual(frames.shape[1], 31)
                self.assertTrue(np.isfinite(frames).all())
                self.assertTrue(np.all(np.diff(frames[:, 0]) > 0))
                self.assertTrue(np.all(frames[:, 18:24] >= 0))
                self.assertEqual(clip["phases"][0][0], 0)
                self.assertFalse(clip.get("stopped"))

    def test_load_currents_against_original_report(self):
        report = json.loads((monitor.HERE/"report.json").read_text(encoding="utf-8"))
        baseline = report["checks"]["motor_current"]["trials"]
        for case in monitor.TRIALS:
            with self.subTest(action=case.name):
                clip = self.book["clips"][case.name]
                frames = np.array(clip["rows"])
                self.assertAlmostEqual(frames[-1, 0], 4.999)
                self.assertAlmostEqual(frames[-1, 29], case.force_N)
                ref = baseline[case.name]["channels"]
                expected = [1000*ref[name]["mean_I_sim_A"] for name in monitor.NAMES]
                steady = frames[frames[:, 0] >= 4.5, 18:24]
                np.testing.assert_allclose(steady.mean(0), expected, atol=.02, rtol=0)

    def test_contact_tasks(self):
        for task in ("cap", "pen"):
            clip = self.book["clips"][task]
            frames = np.array(clip["rows"])
            self.assertTrue((frames[:, 27:29].min(axis=1) > .01).any())
            self.assertAlmostEqual(frames[-1, 25]-clip["startAngle"], clip["target"], delta=2)

    def test_custom_pose(self):
        target = [39, 24, 38, 34, 55, 64]
        trial = monitor.gesture(target)
        self.assertEqual(len(trial["rows"]), 251)
        np.testing.assert_allclose(trial["rows"][-1][12:18], target)
        self.assertGreater(sum(trial["rows"][-1][18:24]), 0)
        stopped = monitor.gesture([90]*6)
        self.assertTrue(stopped["stopped"])
        self.assertLess(stopped["rows"][-1][0], 1.25)
        for invalid in ([0]*5, [-1]*6, [91]*6, [float("nan")]*6):
            with self.assertRaises(ValueError):
                monitor.gesture(invalid)

    def test_missing_glove_profile(self):
        with patch("wearable_lab.GloveOnly.load", side_effect=FileNotFoundError):
            self.assertIn("error", next(monitor.glove_frames(5555)))


if __name__ == "__main__":
    unittest.main()
