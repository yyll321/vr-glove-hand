"""Offline M regressions. Synthetic right-hand angles only."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mujoco as mj
import numpy as np

from assess_sampled import perturb, score
from assess_transition import measure, Trial
from audit_packet_timing import single_packet
from audit_sampled_arrivals import parity
from diagnose_transition_offset import shifted
from guarded_lab import GuardedSession, hint
from transition_lab import Session
from sampled_lab import ReplayClock, SampledPinch, SampledSession
from verify_transition import glove, model_for, packet, pose, sample
from wa100_guarded import GuardedTransitionPinch
from wa100_transition import TransitionPinch
import wa100_wearable_menu as menu
import sampled_holdout as holdout


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.profile = glove()
        self.c = SampledPinch(self.profile.axis)
        self.assertTrue(self.c.calibrate("H", [pose()]*16))

    def step(self, row, tick, stamp=None):
        self.c.observe(tick*1000, (tick if stamp is None else stamp)*1000, row)
        return self.c.command(row)

    def silence(self, session_type, profile, m):
        """One strong packet after 1 s of calibrated hover. Count each physics step."""
        tips = tuple(sorted(m.geom(n).id for n in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
        s = session_type(m, profile)
        shadow = Trial(m, "free", profile)
        latch = None
        gap, forces = [], []
        for t in range(0, 2200000, 5000):
            if t == 1000000:
                self.assertTrue(s.calibrate(t))
            if t <= 2000000 and t % 50000 == 0:
                row = pose(root=35) if t == 2000000 else pose()
                self.assertTrue(s.receive(packet(row), "test", t))
            self.assertTrue(s.advance(t))
            shadow.d.ctrl[:] = s.trial.d.ctrl
            for _ in range(5):
                mj.mj_step(m, shadow.d)
                if t >= 2000000:
                    mm, newtons = measure(m, shadow.d, tips)
                    gap.append(mm)
                    forces.append(newtons)
            np.testing.assert_array_equal(shadow.d.qpos, s.trial.d.qpos)
            if latch is None and s.trial.pinch.closed:
                latch = (t-2000000)//1000
        self.assertFalse(s.advance(2200000))
        return latch, int((np.asarray(forces) > .01).sum()), round(float(max(forces)), 5)

    def test_single_packet_cannot_create_simulated_load(self):
        model = model_for("free")
        for original in (Session, GuardedSession):
            at, loaded, peak = self.silence(original, self.profile, model)
            self.assertEqual(at, 110)
            self.assertGreater(loaded, 0)
            self.assertGreater(peak, .01)
        self.assertEqual(self.silence(SampledSession, self.profile, model), (None, 0, 0.))

    def test_no_entry_on_one_packet(self):
        for old in (TransitionPinch, GuardedTransitionPinch):
            self.assertEqual(single_packet(old(self.profile.axis)), 110)
        self.assertIsNone(single_packet(self.c))

    def test_independent_arrivals_must_span_entry(self):
        for t in range(0, 100, 5):
            self.step(pose(root=20), t, t//30*30)
        self.assertFalse(self.c.closed)
        self.step(pose(root=20), 100)
        self.assertTrue(self.c.closed)

    def test_held_observation_cannot_finish_return(self):
        self.step(pose(6, 7, 34, 26), 0)
        self.assertTrue(self.c.checking)
        for t in range(5, 75, 5):
            self.step(pose(15, 18, 35, 27), t, 5)
            self.assertTrue(self.c.checking)
        self.step(pose(15, 18, 35, 27), 75)
        self.assertFalse(self.c.checking)
        self.assertFalse(self.c.closed)

    def test_raw_return_still_requires_filtered_proof(self):
        low = pose(6, 7, 34, 26)
        self.step(low, 0)
        for t in range(5, 80, 5):
            self.c.observe(t*1000, t*1000, pose(15, 18, 35, 27))
            self.c.command(low)
        self.assertTrue(self.c.checking)

    def test_dip_budget_and_fist_unchanged(self):
        for t in range(0, 400, 5):
            self.assertEqual(self.step(pose(6, 7, 34, 26), t), self.c.HOVER)
        self.assertIsNone(self.step(pose(6, 7, 34, 26), 400))
        self.c.calibrate("H", [pose()]*16)
        self.step(pose(6, 7, 34, 26), 405)
        fist = pose(6, 22, 34, 26)
        fist[13] = -60
        self.assertIsNone(self.step(fist, 410))

    def test_different_h_zero_does_not_spend_budget_on_relative_drop(self):
        for flex in (30, 36):
            self.c.calibrate("H", [pose(flex)]*16)
            baseline = GuardedTransitionPinch(self.profile.axis)
            baseline.calibrate("H", [pose(flex)]*16)
            for t in range(0, 550, 5):
                row = (pose(11, 8, 36, 27) if t < 100 else
                       pose(6, 20, 36, 27) if t < 340 else pose(9, 20, 36, 27))
                self.step(row, t, t//10*10)
                baseline.command(row)
                if t < 100:
                    self.assertFalse(self.c.pending)
            self.assertTrue(self.c.closed)
            self.assertEqual(baseline.closed, flex == 30)

    def test_unfiltered_retreat_cancels_stale_approach(self):
        for t in range(0, 100, 5):
            self.step(pose(root=20), t)
        # Even if the filter still reports opposition, a return packet
        # below the sustain threshold blocks the last closure increment.
        self.c.observe(100000, 100000, pose())
        self.c.command(pose(root=20))
        self.assertFalse(self.c.closed)

    def test_saturated_and_noisy_h(self):
        history = [(i*50000, pose(prox=99, distal=78)) for i in range(20)]
        self.assertTrue(hint(self.profile, history, 1000000).startswith("LIMIT"))
        self.assertFalse(self.c.calibrate("H", [pose(root=20), pose(root=-20)]*9))
        self.assertIsNone(self.c.reference)

    def test_reentry_veto_and_single_channel_reversal(self):
        for prox, distal, veto in ((39, 34, True), (47, 34, False), (39, 43, False)):
            c = GuardedTransitionPinch(self.profile.axis)
            c.calibrate("H", [pose(40, 0, 60, 50)]*15)
            c.command(pose(5, 20, 40, 35))
            for _ in range(6):
                c.command(pose(40, 20, prox, distal))
            self.assertEqual(c.reference is None, veto)

    def test_both_index_channels_withdraw_before_reset(self):
        for t in range(0, 110, 5):
            self.step(pose(root=20), t)
        self.assertTrue(self.c.closed)
        for t in range(110, 175, 5):
            self.step(pose(30, 20, 10, 20), t)
        self.assertIsNotNone(self.c.reference)
        for t in range(175, 210, 5):
            self.step(pose(30, 20, 10, 8), t)
        self.assertEqual(self.c.withdrawals, 1)
        self.assertIsNone(self.c.reference)

    def test_weak_dwell_needs_real_arrivals_and_motion(self):
        weak = pose(46, 1, 46, 36)
        for t in range(0, 300, 5):
            self.step(weak, t, t//50*50)
        self.assertFalse(self.c.joint_closed)
        self.step(weak, 300)
        self.assertTrue(self.c.joint_closed)
        self.c.calibrate("H", [pose()]*16)
        for t in range(0, 400, 5):
            self.step(pose(30, 1, 46, 36), t)
        self.assertFalse(self.c.joint_closed or self.c.closed)

    def test_missed_packet_expires_evidence_not_reference(self):
        for t in range(0, 125, 5):
            self.step(pose(root=20), t, 0)
        self.assertEqual(self.c.expired, 1)
        self.assertIsNotNone(self.c.reference)
        for t in range(125, 225, 5):
            self.step(pose(root=20), t, 125)
        self.assertFalse(self.c.closed)
        self.step(pose(root=20), 225)
        self.assertTrue(self.c.closed)

    def test_recalibration_and_time_order(self):
        self.step(pose(root=20), 5)
        with self.assertRaises(ValueError):
            self.c.observe(5000, 6000, pose())
        with self.assertRaises(ValueError):
            self.c.observe(6000, 1000, pose())
        self.assertFalse(self.c.calibrate("H", [pose()]*11))
        self.assertEqual(self.c.proof, {})
        self.assertIsNone(self.c.reference)

    def test_late_or_partial_packet_cannot_authorize_contact(self):
        s = SampledSession(model_for("free"), self.profile)
        for i in range(20):
            self.assertTrue(s.receive(packet(pose()), "a", i*50000))
        self.assertTrue(s.calibrate(1000000))
        self.assertTrue(s.receive(packet(pose(root=35)), "a", 1000000))
        self.assertFalse(s.receive(packet(pose(root=35)), "b", 1050000))
        self.assertFalse(s.receive(packet(pose()[:-1]), "a", 1110000))
        self.assertTrue(s.advance(1199999))
        self.assertFalse(s.trial.pinch.closed)
        self.assertFalse(s.advance(1200000))
        self.assertIsNone(s.trial.pinch.reference)
        self.assertTrue(s.receive(packet(pose(root=35)), "b", 1300000))
        self.assertFalse(s.calibrate(1310000))
        self.assertFalse(s.trial.pinch.closed)

    def test_simultaneous_arrivals_and_h_boundary(self):
        s = SampledSession(model_for("free"), self.profile)
        for i in range(30):
            s.receive(packet(pose()), "a", i*50000)
        for i in range(14):
            s.receive(packet(pose(root=i)), "a", 1500000)
        self.assertEqual(len(s.history), 31)
        self.assertEqual(s.history[-1][1][2], -13)
        self.assertTrue(s.calibrate(1500000))
        self.assertEqual(s.trial.pinch.reference[1], 0)

    def test_hint_is_only_advisory(self):
        history = [(i*50000, pose()) for i in range(15)]
        self.assertFalse(hint(self.profile, history, 750000).startswith("STEADY"))
        history.extend((i*50000, pose()) for i in range(15, 20))
        self.assertTrue(hint(self.profile, history, 1000000).startswith("STEADY"))

    def test_physics_parity_and_hover_negative(self):
        rec, m = sample(), model_for("free")
        for mode in ("l", "m"):
            self.assertGreater(parity(rec, self.profile, m, mode=mode), 0)
            row = score(rec, self.profile, m, mode)
            self.assertTrue(row["hit"])
            self.assertEqual(row["fp_ms"], 0)
        rec.raw[:] = pose()
        row = score(rec, self.profile, m, "m")
        self.assertEqual(row["load_ms"]+row["release_load_ms"], 0)

    def test_phase_and_offset_probes_never_mutate_recording(self):
        rec = sample()
        before = rec.raw.copy()
        for variant in ("drop", "batch"):
            other = perturb(rec, variant)
            self.assertTrue(np.all(np.diff(other.t) > 0))
            self.assertEqual(other.t[-1], rec.t[-1])
        shifted(rec, 5, -5, True)
        np.testing.assert_array_equal(before, rec.raw)
        bad = replace(rec, t=rec.t.copy())
        bad.t[-1] += 150000
        with self.assertRaisesRegex(ValueError, "disconnect"):
            ReplayClock(bad, self.c)

    def test_opt_in_only(self):
        with patch.object(menu, "run") as run:
            for key, name in (("L", "guarded_lab.py"), ("M", "sampled_lab.py")):
                menu.launch(key)
                run.assert_called_with(menu.LAB.with_name(name), "--live")

    def test_local_freeze_keeps_parent_and_rejects_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root/"mock.json"
            model.write_text("{}")
            parent = root/"parent.json"
            parent.write_text(json.dumps(dict(configuration=holdout.configuration(model),
                                               transition=holdout.settings(model),
                                               role="35", prior_inputs=[])))
            original = parent.read_bytes()
            target = root/"new.json"
            old = root/"old"
            old.mkdir()
            (old/"glove.csv").write_text("old")
            with (patch.object(holdout, "ROOT", root), patch.object(holdout, "PAIRED", root),
                  patch.object(holdout.GloveOnly, "load", return_value=self.profile)):
                holdout.freeze(parent, model, target)
                self.assertEqual(parent.read_bytes(), original)
                with self.assertRaises(FileExistsError):
                    holdout.freeze(parent, model, target)
                with self.assertRaisesRegex(ValueError, "Prior recording"):
                    holdout.verify(target, old, model)
                with self.assertRaisesRegex(ValueError, "sampled comparison"):
                    holdout.verify(parent, old, model)
                with (patch.object(holdout, "verify_k", return_value=("synthetic", {})),
                      patch.object(holdout, "read_cases", return_value=[sample()])):
                    holdout.compare(target, old, model)
                    with self.assertRaises(FileExistsError):
                        holdout.compare(target, old, model)
                    report = json.loads((root/"sampled-score-synthetic.json").read_text())
                    self.assertEqual(len(report["results"]), 6)


if __name__ == "__main__":
    unittest.main()
