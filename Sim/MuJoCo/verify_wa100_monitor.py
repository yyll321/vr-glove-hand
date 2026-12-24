"""Read-only and numerical regression checks for the original MuJoCo viewer HUD."""
from concurrent.futures import ThreadPoolExecutor
from copy import copy
import csv
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import mujoco as mj
import numpy as np

from monitor.panels import render
from sim_current import DEFAULT_KT_N, LoadedHand, RUN_SECONDS, TRIALS
from u1_stream import load_hand
from wa100_monitor import CurrentPanel, Currents, F8, F9, F10, JOINTS, WINDOW

HERE = Path(__file__).resolve().parent
LOGS = HERE.parents[1] / "Logs" / "MuJoCo"


class CurrentChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = load_hand()[1]

    def test_all_trial_samples_against_original_current(self):
        report = json.loads((HERE/"report.json").read_text(encoding="utf-8"))
        expected = report["checks"]["motor_current"]["trials"]
        for trial in TRIALS:
            with self.subTest(trial=trial.name):
                hand = LoadedHand(copy(self.model))
                hand.reset(trial)
                meter = Currents(hand.model)
                self.assertEqual(hand.motors.names, JOINTS)
                for _ in range(round(RUN_SECONDS/hand.model.opt.timestep)):
                    sample = hand.step()
                    meter.record(sample.time_s, sample.current_A)
                frame = meter.trial_reading(hand, sample, True, False)
                self.assertAlmostEqual(frame.force, trial.force_N)
                self.assertEqual(frame.gain, hand.trial_kp)
                self.assertEqual(frame.angles[frame.drive], sample.actual_deg)
                self.assertEqual(frame.targets[frame.drive], sample.target_deg)
                np.testing.assert_array_equal(frame.torque, sample.torque_Nm)
                np.testing.assert_array_equal(frame.amps, sample.current_A)
                times, current = zip(*meter.history)
                self.assertEqual(len(times), 5000)
                self.assertAlmostEqual(times[-1], 4.999)
                ref = expected[trial.name]["channels"]
                mean = [ref[name]["mean_I_sim_A"] for name in JOINTS]
                np.testing.assert_allclose(np.mean(current[-500:], axis=0), mean, atol=1e-7)
                archive = LOGS / f"wa100-current-{trial.name}.csv"
                if archive.exists():
                    with archive.open(encoding="utf-8-sig", newline="") as file:
                        rows = list(csv.DictReader(file))
                    np.testing.assert_allclose(times, [float(row["time_s"]) for row in rows], atol=1e-8)
                    amps = [[float(row[f"I_sim_{name}_A"]) for name in JOINTS] for row in rows]
                    np.testing.assert_allclose(current, amps, atol=1e-8, rtol=1e-6)

    def test_read_only_and_custom_kt(self):
        hand = LoadedHand(copy(self.model), kt_n=.7)
        hand.reset(TRIALS[1])
        for _ in range(400):
            hand.step()
        d = hand.data
        before = [v.copy() for v in (d.qpos, d.qvel, d.ctrl, d.qfrc_actuator)]
        reading = Currents(hand.model, .7).read(d)
        np.testing.assert_array_equal(reading.amps, hand.motors.currents(d)[1])
        for a, b in zip(before, (d.qpos, d.qvel, d.ctrl, d.qfrc_actuator)):
            np.testing.assert_array_equal(a, b)
        with self.assertRaises(ValueError):
            Currents(hand.model, 0.)

    def test_wrist_and_lift_actuators_are_excluded(self):
        from wearable_lab import model_for
        from verify_underwater import hand_and_displacement, pickup_geometry, contact_scene
        xml, assets, _ = hand_and_displacement()
        hand = mj.MjModel.from_xml_string(xml, assets)
        center, quat = pickup_geometry(hand)
        lift = contact_scene(xml, center=center, quat=quat, moving_wrist=True)
        for model in (model_for("free"), mj.MjModel.from_xml_string(lift, assets)):
            meter = Currents(model)
            data = mj.MjData(model)
            self.assertGreater(model.nu, 6)
            data.qfrc_actuator[:] = 999.
            data.ctrl[:] = 888.
            for i, name in enumerate(JOINTS):
                data.qfrc_actuator[model.joint(name).dofadr[0]] = -(i+1)*DEFAULT_KT_N
                data.ctrl[model.actuator("drive_"+name).id] = np.deg2rad(10+i)
            frame = meter.read(data)
            np.testing.assert_allclose(frame.amps, np.arange(1, 7))
            np.testing.assert_allclose(frame.targets, np.arange(10, 16))

    def test_bridge_only_reports_motor_torque_when_mujoco_drives(self):
        from verify_glove_precision import bridge, decode, fixture, synthetic
        xml = bridge.build_scene().xml
        assets = bridge.read_mesh_assets(bridge.ET.parse(bridge.MODEL).getroot())[1]
        for mode, profile in (("mujoco-retarget", synthetic()), ("unity", None)):
            state = decode(dict(fixture(), hand_control=mode))
            world = bridge.ObjectWorld(xml, assets, state, profile)
            frame = Currents(world.model).read(world.data)
            if mode == "unity":
                self.assertIsNone(frame)
            else:
                np.testing.assert_allclose(frame.angles, np.rad2deg(world.data.qpos[world.active]))

    def test_pause_reset_and_history_window(self):
        meter = Currents(self.model)
        for i in range(8):
            meter.record(i, np.arange(6)*i*.001)
        meter.record(7, np.ones(6))
        t, y = meter.series(4)
        np.testing.assert_array_equal(t, np.arange(2, 8))
        np.testing.assert_allclose(y, 4*t)
        self.assertLessEqual(t[-1]-t[0], WINDOW)
        meter.record(0., np.zeros(6))
        self.assertEqual(len(meter.history), 1)

    def test_alpha_and_panel_bounds(self):
        hand = LoadedHand(copy(self.model))
        hand.reset(TRIALS[1])
        meter = Currents(hand.model)
        sample = hand.step()
        meter.record(sample.time_s, sample.current_A)
        reading = meter.trial_reading(hand, sample, False, True)
        for width, height in ((1706, 960), (1280, 720), (910, 512)):
            alphas = []
            for opacity in range(3):
                image, margin = render(meter.series(3), meter.kt_n, reading, 3, opacity, width, height, "")
                self.assertLessEqual(image.width + margin, width)
                self.assertLessEqual(image.height + margin, height)
                self.assertEqual(image.getpixel((0, 0))[3], 0)
                alphas.append(image.getpixel((image.width//2, 10))[3])
            self.assertTrue(0 < alphas[1] < alphas[0] < alphas[2] < 255)

    def test_toggle_and_passthrough_on_original_viewer(self):
        sent = []
        panel = CurrentPanel(self.model, forward=sent.append)
        panel.enabled = False
        data = mj.MjData(self.model)
        viewer = SimpleNamespace(viewport=mj.MjrRect(100, 0, 1200, 800))
        layer = Mock()
        layer.bounds.return_value = (1600, 800)

        def attach():
            panel.layer = layer
            panel.worker = ThreadPoolExecutor(max_workers=1)
            panel.meter = Currents(self.model)

        with panel, patch.object(panel, "_attach", attach):
            self.assertFalse(panel.update(viewer, data))
            for key in (32, ord("3"), ord("R"), F8):
                panel.key(key)
            self.assertEqual(sent, [32, ord("3"), ord("R")])
            self.assertTrue(panel.update(viewer, data))
            panel.paint_job.result(timeout=3.)
            image, x, y = layer.paint.call_args.args
            self.assertGreaterEqual(x, 100)
            self.assertLessEqual(x+image.width, 1300)
            panel.key(F9)
            panel.key(F10)
            panel.update(viewer, data)
            self.assertEqual((panel.opacity, panel.focus), (1, 4))
            panel.update(viewer, data, available=False, status="等待手套")
            self.assertFalse(panel.meter.history)
            self.assertIsNone(panel.status)
            panel.key(F8)
            self.assertFalse(panel.update(viewer, data))
            layer.close.assert_called_once()

    def test_unavailable_overlay_leaves_original_display(self):
        panel = CurrentPanel(self.model, enabled=True)
        with patch.object(panel, "_attach", side_effect=OSError("无桌面")), patch("sys.stderr"):
            self.assertFalse(panel.update(None, None))
            self.assertFalse(panel.enabled)


if __name__ == "__main__":
    unittest.main()
