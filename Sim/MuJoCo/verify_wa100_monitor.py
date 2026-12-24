"""WA100 native monitor regressions. No visible window, glove or hardware required."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from monitor.panels import Area, Panels, stroke
from monitor.scene import URDF, UrdfHand
from monitor.state import (GLOVE, HERE, LOGS, MANUAL, NAMES, POSITIONS, REPLAY,
                           TRIALS, Workbench, load_trial)
from poses import control_at_percent


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = Workbench().model
        cls.robot = UrdfHand(cls.model)

    def test_visual_mesh_counts_and_materials(self):
        model = self.robot.model
        links = ET.parse(URDF).findall("link")
        self.assertEqual(len(links), model.ngeom)
        for link in links:
            with self.subTest(link=link.get("name")):
                body = model.body(link.get("name"))
                geom = int(body.geomadr[0])
                mesh = model.geom_dataid[geom]
                path = URDF.parent / link.find("visual/geometry/mesh").get("filename")
                with path.open("rb") as stream:
                    stream.seek(80)
                    self.assertEqual(int.from_bytes(stream.read(4), "little"), model.mesh_facenum[mesh])
                rgba = link.find("visual/material/color").get("rgba")
                np.testing.assert_allclose(model.geom_rgba[geom], np.fromstring(rgba, sep=" "))

    def test_link_transforms_and_signs(self):
        robot = self.robot
        model = self.model
        data = mj.MjData(model)
        reversed_names = {robot.model.joint(i).name for i in range(11) if robot.sign[i] < 0}
        self.assertEqual(reversed_names, {"Thumb_J1", "Thumb_J3"})
        poses = [*model.key_qpos, np.linspace(.01, 1.5, model.nq)]
        for qpos in poses:
            data.qpos[:] = qpos
            mj.mj_forward(model, data)
            robot.update(qpos)
            for i in range(1, model.nbody):
                j = robot.model.body(model.body(i).name).id
                np.testing.assert_allclose(data.xpos[i], robot.data.xpos[j], atol=1e-12)
                np.testing.assert_allclose(data.xmat[i], robot.data.xmat[j], atol=1e-12)

    def test_load_currents_against_original_report(self):
        report = json.loads((HERE/"report.json").read_text(encoding="utf-8"))
        baseline = report["checks"]["motor_current"]["trials"]
        gains = self.model.actuator_gainprm.copy()
        for case in TRIALS:
            with self.subTest(case=case.name):
                frames, index, source = load_trial(self.model, case)
                self.assertEqual(source, "原始仿真记录" if (LOGS/f"wa100-current-{case.name}.csv").exists()
                                 else "重新仿真")
                self.assertEqual(NAMES[index], case.joint)
                self.assertAlmostEqual(frames[-1].time, 4.999)
                self.assertAlmostEqual(frames[-1].force, case.force_N)
                self.assertTrue(np.all(np.diff([f.time for f in frames]) > 0))
                ref = baseline[case.name]["channels"]
                expected = [1000*ref[name]["mean_I_sim_A"] for name in NAMES]
                steady = np.array([f.current for f in frames if f.time >= 4.5])
                np.testing.assert_allclose(steady.mean(0), expected, atol=.02, rtol=0)
                np.testing.assert_array_equal(self.model.actuator_gainprm, gains)

    def test_manual_targets_guard_and_live_current(self):
        b = Workbench()
        self.assertEqual(tuple(POSITIONS), ("open", "half", "full"))
        for key, percent in zip(POSITIONS, (0, 50, 100)):
            b.position(key)
            goal = np.minimum(np.deg2rad(control_at_percent(percent)), b.hand.high)
            np.testing.assert_allclose(b.target, goal)
            for _ in range(12):
                b.advance(.1, 0)
            self.assertLessEqual(b.hand.max_accepted_penetration_m, 1e-5)
            if key != "full":
                self.assertFalse(b.hand.holding)
                np.testing.assert_allclose(np.deg2rad(b.frame.drive), goal, atol=1e-8)
                np.testing.assert_allclose(b.frame.current, 1000*b.motors.currents(b.hand.data)[1])
        self.assertTrue(b.hand.holding)
        self.assertGreater(np.max(np.abs(b.actual-np.rad2deg(b.target))), 1.)
        b.position("open")
        for _ in range(10):
            b.advance(.1, 0)
        self.assertFalse(b.hand.holding)
        self.assertLess(np.max(abs(b.actual)), 1.)
        b.set_target([-10, 20, 30, 50, 80, 110])
        self.assertEqual(b.target[0], 0.)
        self.assertEqual(b.target[-1], 1.57)
        for invalid in ([0]*5, [np.nan]*6, [np.inf]*6):
            with self.assertRaises(ValueError):
                b.set_target(invalid)

    def test_seek_pause_export_and_mode_isolation(self):
        b = Workbench()
        b.switch(REPLAY, 1)
        b.seek(2.3)
        b.advance(.05, 0)
        self.assertAlmostEqual(b.frame.time, 2.3)
        self.assertIs(b.samples()[-1], b.frame)
        self.assertEqual(len(b.samples()), 231)
        b.toggle()
        b.advance(4, 0)
        self.assertTrue(b.paused)
        self.assertAlmostEqual(b.frame.current[3], 801.55, delta=.05)
        b.toggle()
        self.assertAlmostEqual(b.frame.time, 0)
        with TemporaryDirectory() as temp:
            with b.export(Path(temp)).open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), len(b.frames))
                self.assertAlmostEqual(float(rows[-1]["中指等效电流（毫安）"]), b.frames[-1].current[3], places=5)
        b.switch(MANUAL)
        self.assertEqual(len(b.history), 1)
        self.assertEqual(b.frame.time, 0)

    def test_glove_waiting_and_timeout(self):
        packet = json.dumps({"35": {"Parameter": [{"Name": f"r{i}", "Value": i} for i in range(24)]}})
        with patch("wearable_lab.GloveOnly.load") as profile, patch("handdriver_mujoco.open_ingress") as ingress:
            profile.return_value.role = "35"
            profile.return_value.command.return_value = np.arange(6)*5
            receiver = ingress.return_value
            receiver.recvfrom.side_effect = [BlockingIOError, (packet.encode(), ("127.0.0.1", 13)),
                                             BlockingIOError, BlockingIOError]
            b = Workbench()
            b.switch(GLOVE)
            b.advance(.05, 1.)
            self.assertTrue(b.waiting)
            b.advance(.05, 1.05)
            self.assertTrue(b.live)
            np.testing.assert_allclose(np.rad2deg(b.target), np.arange(6)*5)
            held = b.frame
            b.advance(.1, 1.3)
            self.assertTrue(b.waiting)
            self.assertIs(b.frame, held)
            b.switch(MANUAL)
            receiver.close.assert_called_once()
        with patch("wearable_lab.GloveOnly.load", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "标定"):
                b.switch(GLOVE)
            self.assertEqual(b.mode, MANUAL)

    def test_draw_across_six_axes(self):
        b = Workbench()
        a = Area("draw", 0, 40, 25, 250, 120)
        for x1, x2 in ((40, 290), (290, 40)):
            i, degrees = stroke(b.target, a, (x1, 145), (x2, 25))
            direction = 1 if x2 > x1 else -1
            np.testing.assert_allclose(degrees[::direction], np.linspace(0, 90, 6))
            self.assertEqual(i, 5 if direction == 1 else 0)

    def test_hud_controls_and_alpha(self):
        b = Workbench()
        hud = Panels()
        for w, h in ((1080, 680), (1920, 1080)):
            rgba = hud.draw(b, w, h, np.zeros((6, 2)), 0)
            self.assertEqual(rgba.mode, "RGBA")
            self.assertTrue(0 < rgba.getpixel((int(hud.margin*hud.scale)+10, h//2))[3] < 255)
            for a in hud.areas:
                if a.kind != "panel":
                    self.assertIs(hud.hit(a.x+a.w/2, a.y+a.h/2), a)
            self.assertEqual(len([a for a in hud.areas if a.kind == "current"]), 6)


if __name__ == "__main__":
    unittest.main()
