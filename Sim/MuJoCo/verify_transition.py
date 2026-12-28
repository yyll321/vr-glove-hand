"""K-mode regressions. Synthetic inputs only, no real socket or display."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mujoco as mj
import numpy as np

from assess_wearable import Recording
from assess_transition import evaluate, play
from audit_transition_timing import preview_lead, timing
from audit_transition_reentry import ReentryCheck, bouts
from export_wearable_u1 import select_recording
from transition_lab import Session, live, readiness
import transition_holdout as holdout
from verify_wearable_lab import glove
from wa100_holdout import D_ORDER, configuration
from wa100_temporal import AnchoredPinch
from wa100_transition import TransitionPinch
from wearable_lab import model_for
import wa100_wearable_menu as menu


def pose(flex=30., root=0., prox=30., distal=24.):
    raw = np.zeros(24)
    raw[[0, 2, 5, 6]] = -np.array([flex, root, prox, distal])
    return raw


def packet(x, role="35"):
    return json.dumps({role: {"Parameter": [{"Name": f"r{i}", "Value": float(v)}
                                           for i, v in enumerate(x)]}}).encode()


def repeat(ctl, x, n):
    for _ in range(n):
        result = ctl.command(x)
    return result


def sample():
    stamps = np.arange(0, 6500001, 50000)
    raw = np.array([pose() if t < 3000000 else pose(root=20) if t < 5000000
                    else pose(0, -8, 2, 2) for t in stamps])
    return Recording("mock#3", "Live", stamps, raw,
                     [("hover", 2000000, 3000000), ("touch", 3000000, 5000000),
                      ("release", 5000000, 6500000)], reference_us=2000000)


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.profile = glove()
        self.k = TransitionPinch(self.profile.axis)
        self.assertTrue(self.k.calibrate("H", [pose()]*15))

    def test_wait_requires_new_contact_dwell(self):
        c = self.k
        repeat(c, pose(root=20), 25)
        self.assertTrue(c.closed)
        self.assertEqual(repeat(c, pose(5, 20), 35), c.HOVER)
        self.assertFalse(c.closed or c.joint_closed)
        repeat(c, pose(root=20), 24)
        self.assertFalse(c.closed)
        c.command(pose(root=20))
        self.assertTrue(c.closed)

    def test_recovery_is_bounded_and_needs_two_index_channels(self):
        for _ in range(80):
            self.assertEqual(self.k.command(pose(5, 20, 3, 22)), self.k.HOVER)
        self.assertIsNone(self.k.command(pose(root=20)))
        self.assertIsNone(repeat(self.k, pose(root=20), 100))
        self.assertTrue(self.k.calibrate("H", [pose()]*15))
        self.k.command(pose(5, 20))
        self.assertEqual(repeat(self.k, pose(30, 20, 3, 22), 20), self.k.HOVER)
        self.assertFalse(self.k.closed)

    def test_release_fist_and_large_rotation_cancel_wait(self):
        fist = pose(5, 20)
        fist[13] = -60
        for raw in (pose(5, -5), pose(5, 20, 30, 2), pose(5, 60), fist):
            self.k.calibrate("H", [pose()]*15)
            self.k.command(pose(5, 20))
            self.assertIsNone(self.k.command(raw))
            self.assertIsNone(self.k.reference)

    def test_invalid_recalibration_clears_everything(self):
        self.k.command(pose(5, 20))
        self.assertFalse(self.k.calibrate("H", [pose()]*11))
        self.assertFalse(self.k.pending)
        self.assertIsNone(self.k.command(pose(root=20)))
        with self.assertRaises(ValueError):
            TransitionPinch(self.profile.axis, grace_ms=850)

    def test_no_grace_is_identical_to_j60(self):
        base = AnchoredPinch(self.profile.axis, joint_level=.6)
        disabled = TransitionPinch(self.profile.axis, grace_ms=0)
        for control in [base, disabled]:
            control.calibrate("H", [pose()]*15)
        for row in [pose(46, 1, 46, 36)]*62+[pose(root=25)]*40+[pose(4, 20)]*22:
            self.assertEqual(base.command(row), disabled.command(row))

    def test_reentry_only_blocked_after_a_dip_and_two_retreats(self):
        for prox, distal, veto in ((39, 34, True), (47, 34, False), (39, 43, False)):
            c = ReentryCheck(self.profile.axis)
            self.assertTrue(c.calibrate("H", [pose(40, 0, 60, 50)]*15))
            c.command(pose(5, 20, 40, 35))
            result = repeat(c, pose(40, 20, prox, distal), 6)
            self.assertEqual(c.vetoes, int(veto))
            self.assertEqual(result is None, veto)
            self.assertEqual(c.reference is None, veto)

    def test_second_bout_needs_a_sustained_gap_and_load(self):
        self.assertEqual(bouts([1]*20+[0]*19+[1]*20), 1)
        self.assertEqual(bouts([1]*20+[0]*20+[1]*19), 1)
        self.assertEqual(bouts([1]*20+[0]*20+[1]*20), 2)

    def test_readiness_never_sets_or_replaces_reference(self):
        session = Session(model_for("free"), self.profile)
        for i in range(15):
            self.assertTrue(session.receive(packet(pose()), "a", i*50000))
        self.assertEqual(readiness(self.profile, session.history, 750000), "WAIT")
        self.assertEqual(readiness(self.profile, session.history, 750000, dwell_ms=0), "STEADY")
        self.assertIsNone(session.trial.pinch.reference)
        self.assertTrue(session.calibrate(750000))
        before = session.trial.pinch.reference.copy()
        self.assertEqual(readiness(self.profile, session.history, 850000), "WAIT")
        np.testing.assert_array_equal(before, session.trial.pinch.reference)
        # A packet exactly on the reference boundary or beyond cannot enter H.
        history = list(session.history)+[(750000+i, pose(root=-40)) for i in range(12)]
        self.assertEqual(readiness(self.profile, history, 750000, dwell_ms=0), "STEADY")

    def test_plateau_at_both_index_limits_is_not_a_ready_signal(self):
        history = [(i*50000, pose(prox=95, distal=78)) for i in range(20)]
        self.assertEqual(readiness(self.profile, history, 1000000), "LIMIT")
        self.assertEqual(readiness(self.profile, history, 1000000, headroom=False), "STEADY")
        self.assertEqual([self.k.pending, self.k.closed], [0, False])

    def test_no_signal_is_not_a_valid_negative(self):
        rec = sample()
        rec.raw[:, 5:7] = [-100, -80]
        self.assertIsNone(preview_lead(rec, self.profile))
        self.assertEqual(preview_lead(rec, self.profile, headroom=False), 1000)
        result = holdout.hint_report([rec], self.profile)
        self.assertEqual((result["attempts"], result["offered"], result["total_touch_cues"]),
                         (1, 0, 1))
        self.assertIsNone(result["eligible_summary"])

    def test_input_rejects_foreign_stale_and_partial_packets(self):
        s = Session(model_for("free"), self.profile)
        self.assertFalse(s.receive(packet(pose()[:-1]), "a", 0))
        self.assertFalse(s.receive(packet(pose(), "36"), "a", 1))
        self.assertFalse(s.receive(packet(pose(root=400)), "a", 2))
        for i in range(15):
            s.receive(packet(pose()), "a", 10+i*50000)
        self.assertFalse(s.receive(packet(pose()), "b", 720000))
        self.assertTrue(s.calibrate(750000))
        self.assertFalse(s.advance(900010))
        self.assertIsNone(s.trial.pinch.reference)
        self.assertTrue(s.receive(packet(pose()), "b", 930000))
        with self.assertRaisesRegex(ValueError, "backwards"):
            s.advance(920000)

    def test_calibration_and_decoder_match_replay(self):
        rec = sample()
        m = model_for("free")
        row = timing(rec, self.profile, "k", m, parity=True)
        self.assertTrue(row["hit"] and row["parity"])
        self.assertGreaterEqual(row["command_to_clear_ms"], 0)
        for physics in (False, True):
            result = evaluate(rec, self.profile, "k", m, substeps=physics)
            self.assertTrue(result["hit"])
            self.assertEqual(result["fp_ms"], 0)
        with self.assertRaisesRegex(ValueError, "750 ms"):
            play(rec, self.profile, "k", m, h_lead_ms=1500)

    def test_preview_uses_only_preceding_packets(self):
        rec = sample()
        rec.raw[np.flatnonzero(rec.t < 1000000)[::2]] = pose(root=30)
        lead = preview_lead(rec, self.profile)
        self.assertGreater(lead, 0)
        self.assertLess(lead, 1000)
        rec.raw[rec.t >= rec.reference_us] = -55
        self.assertEqual(preview_lead(rec, self.profile), lead)

    def test_short_export_selects_only_available_sequences(self):
        rec = sample()
        rec.name = "short"
        rec.events[:2] = [("hover", 0, 4000000), ("touch", 4000000, 5000000)]
        with patch("export_wearable_u1.load_recording", return_value=rec):
            ep = select_recording(Path("unused"), self.profile.role, None, 0)
            self.assertEqual(ep.reference_us, 2000000)
            with self.assertRaises(ValueError):
                select_recording(Path("unused"), self.profile.role, None, 1)
            with self.assertRaises(ValueError):
                select_recording(Path("unused"), self.profile.role, 1, 0)

    def test_k_launch_uses_explicit_live_option(self):
        with patch.object(menu, "run") as run:
            menu.launch("K")
            run.assert_called_once_with(menu.LAB.with_name("transition_lab.py"), "--live")

    def test_window_does_not_need_real_socket_or_camera(self):
        class Window:
            cam = mj.MjvCamera()
            loops = 0

            def is_running(self):
                return self.loops < 2

            def sync(self):
                self.loops += 1

            @contextmanager
            def lock(self):
                yield

            def set_texts(self, texts):
                self.text = texts[2]

        win = Window()
        with patch("transition_lab.socket.socket") as s, patch("mujoco.viewer.launch_passive") as viewer:
            sock = s.return_value.__enter__.return_value
            sock.recvfrom.side_effect = [(packet(pose()), ("127.0.0.1", 1)), BlockingIOError, BlockingIOError]
            viewer.return_value.__enter__.return_value = win
            live(model_for("free"), self.profile)
        self.assertIn("WA100 / K", win.text)

    def test_extension_refuses_prior_inputs_and_changed_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root/"profile.json"
            model.write_text("{}")
            parent = root/"parent.json"
            parent.write_text(json.dumps(dict(configuration=configuration(model), role="35",
                                               prior_inputs=[])))
            original = parent.read_bytes()
            target = root/"new.json"
            old = root/"old"
            old.mkdir()
            (old/"glove.csv").write_text("before")
            with (patch.object(holdout, "ROOT", root), patch.object(holdout, "PAIRED", root),
                  patch.object(holdout.GloveOnly, "load", return_value=self.profile)):
                holdout.freeze(parent, model, target)
                self.assertEqual(original, parent.read_bytes())
                with self.assertRaises(FileExistsError):
                    holdout.freeze(parent, model, target)
                with self.assertRaisesRegex(ValueError, "Prior recording"):
                    holdout.verify_k(target, old, model)
                with self.assertRaisesRegex(ValueError, "K comparison"):
                    holdout.verify_k(parent, old, model)
                folder = root/datetime.now().strftime("%Y%m%d-%H%M%S-%f-D")
                folder.mkdir()
                for name in ("glove.csv", "session.json", "events.csv"):
                    (folder/name).write_text("synthetic")
                rec = Recording("D", "Angles", np.arange(2), np.zeros((2, 24)),
                                [(label, 0, 7000000) for label in D_ORDER])
                with (patch("wa100_holdout.load_recording", return_value=rec),
                      patch.object(holdout, "read_cases", return_value=[sample()])):
                    holdout.score(target, folder, model)
                    with self.assertRaises(FileExistsError):
                        holdout.score(target, folder, model)
                with patch.object(holdout, "MODES", ("k",)):
                    with self.assertRaisesRegex(ValueError, "changed"):
                        holdout.verify_k(target, folder, model)


if __name__ == "__main__":
    unittest.main(verbosity=2)
