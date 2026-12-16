"""Fast regression checks for the standalone WA100 experiments, no camera or glove required."""
import json
import unittest

import numpy as np

from dexterity_lab import (POLICY, TEST, TRAIN, aperture, demo, hull_distance, independent_axes,
                           manipulate, nominal, random_cases)


class DexterityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = json.loads(POLICY.read_text(encoding="utf-8"))

    def test_passive_fixture_and_negative_controls(self):
        for task in TEST:
            cfg, target = TEST[task][0]
            m = nominal(task)
            drives = [m.joint(j).name for j in m.actuator_trnid[:, 0]]
            self.assertEqual(len(drives), 7)
            self.assertEqual(drives[-1], "wrist")
            self.assertFalse(set(drives) & {"rise", "twist"})
            for a, b in zip(m.eq_obj1id, m.eq_obj2id):
                self.assertEqual(m.joint(a).name == "rise", m.joint(b).name == "twist")
                self.assertNotIn("wrist", (m.joint(a).name, m.joint(b).name))
            kw = dict(balance=self.policy["balance"], servo=self.policy["servo"][task])
            empty = manipulate(m, cfg, target, self.policy[task], empty=True, **kw)
            self.assertEqual(empty["peak_tip_n"], 0.)
            self.assertLess(abs(empty["rotation_deg"]), .5)
            clamp = manipulate(m, cfg, 0., self.policy[task], **kw)
            self.assertLess(abs(clamp["rotation_deg"]), 2.)
            actual = demo(m, task, self.policy, None)
            self.assertTrue(actual["passed"], actual)
            if task == "cap":
                self.assertGreater(actual["rise_mm"], .35)
            else:
                self.assertLess(actual["wrist_peak_deg"], .1)

    def test_gap_in_both_directions(self):
        m = nominal("gap")
        def check(sim, phase, goal):
            if goal > 0 and sim.tick % 180 >= 141:
                reference = 1000 * hull_distance(m, sim.d, sim.tips)
                self.assertLess(abs(sim.gap - reference), .01)
        rows = aperture(m, self.policy, check)
        self.assertEqual(len(rows), 9)
        self.assertTrue(all(r["passed"] for r in rows), rows)
        self.assertEqual(rows[4]["contact_fraction"], 1.)

    def test_axis_tracking(self):
        cases = independent_axes(nominal("axes"))
        self.assertEqual(len(cases), 12)
        self.assertTrue(all(r["passed"] for r in cases), cases)
        self.assertLess(max(r["idle_deg"] for r in cases), 1.)

    def test_disjoint_fixtures(self):
        dev = {cfg for group in (TRAIN, TEST) for cases in group.values() for cfg, _ in cases}
        dev.update(c for c, _ in random_cases(20261216, 32))
        validation = {c for c, _ in random_cases(20261217, 64)}
        self.assertEqual(len(validation), 128)
        self.assertFalse(validation & dev)
        self.assertTrue(np.all(np.diff(np.asarray(self.policy["aperture"]), axis=0) > 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
