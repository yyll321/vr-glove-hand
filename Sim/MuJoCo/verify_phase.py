"""Synthetic N regressions. No devices, network listeners, or user recordings."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audit_sampled_arrivals as arrivals
import phase_holdout as holdout
from phase_lab import PhasePinch, PhaseSession
from phase_limit import LimitedPinch, LimitedSession
from verify_transition import glove, model_for, packet, pose, sample
import verify_sampled
import wa100_wearable_menu as menu


def plateau():
    x = pose(40, 9, 30, 24)
    x[1] = -14
    return x


class PhaseTests(unittest.TestCase):
    def setUp(self):
        self.profile = glove()
        self.c = PhasePinch(self.profile.axis)
        self.assertTrue(self.c.calibrate("H", [pose()]*16))

    def tick(self, row, ms, arrived=None):
        self.c.observe(ms*1000, (ms if arrived is None else arrived)*1000, row)
        return self.c.command(row)

    def move(self, row, start, end):
        for t in range(start, end, 5):
            self.tick(row, t, t-(t-start) % 50)

    def arm(self):
        self.move(pose(30, 0, 23, 19), 0, 100)
        self.move(plateau(), 100, 450)
        self.assertFalse(self.c.closed)
        self.tick(plateau(), 450)
        self.assertEqual(self.c.assisting, "settled")
        self.assertFalse(self.c.base.closed or self.c.base.joint_closed)
        self.assertEqual(self.c.entries, [(450000, "settled")])

    def test_quiet_plateau_alone_cannot_trigger(self):
        self.move(plateau(), 0, 1250)
        self.assertFalse(self.c.entries)

    def test_one_auxiliary_or_one_index_channel_not_enough(self):
        for old in (pose(30, 0, 23, 24), pose(30, 0, 30, 19), pose(30, 0, 23, 19)):
            self.c.calibrate("H", [pose()]*16)
            self.move(old, 0, 100)
            x = plateau()
            if old[5] == -23 and old[6] == -19:
                x[0] = -30
            self.move(x, 100, 650)
            self.assertFalse(self.c.closed or self.c.entries)

    def test_same_value_new_packets_and_directional_exit(self):
        self.arm()
        self.move(plateau(), 455, 1450)
        opening = plateau()
        opening[5:7] += [5, 4]
        self.assertNotEqual(self.tick(opening, 1450), self.c.TOUCH)
        self.assertFalse(self.c.closed)
        self.move(plateau(), 1455, 2055)
        self.assertFalse(self.c.closed)
        self.assertEqual(len(self.c.entries), 1)

    def test_expired_plateau_and_reacquisition(self):
        self.move(pose(30, 0, 23, 19), 0, 100)
        self.move(plateau(), 100, 260)
        for t in range(260, 420, 5):
            self.tick(plateau(), t, 250)
        self.assertFalse(self.c.entries)
        self.move(plateau(), 420, 1100)
        self.assertFalse(self.c.entries)
        self.assertGreaterEqual(self.c.expired, 1)

    def test_missing_packets_and_new_calibration_cancel_support(self):
        self.arm()
        self.tick(plateau(), 550, 450)
        self.assertTrue(self.c.closed)
        self.tick(plateau(), 555, 450)
        self.assertFalse(self.c.closed)
        self.assertIsNone(self.tick(plateau(), 650, 450))
        self.assertIsNone(self.c.reference)
        self.assertTrue(self.c.calibrate("H", [pose()]*16))
        self.assertFalse(self.c.history or self.c.ended)
        self.assertFalse(self.c.calibrate("H", [pose()]))
        self.assertIsNone(self.c.reference)

    def test_fist_thumb_floor_and_travel_veto(self):
        for channel, value in ((9, -51), (0, -2), (2, -56)):
            self.c = PhasePinch(self.profile.axis)
            self.c.calibrate("H", [pose()]*16)
            self.arm()
            x = plateau()
            x[channel] = value
            self.assertNotEqual(self.tick(x, 455), self.c.TOUCH)
            self.assertFalse(self.c.assisting)

    def test_exchange_needs_prior_closure_and_two_digit_support(self):
        # Raw hand changes before low-pass output falls. Simulate that lag.
        self.move(pose(root=20), 0, 400)
        self.assertTrue(self.c.base.closed)
        x = pose(30, 4, 36, 28)
        x[1] = -15
        for ms in range(400, 505, 5):
            self.c.observe(ms*1000, (ms-ms % 50)*1000, x)
            self.c.command(pose(root=20))
        self.assertEqual(self.c.assisting, "exchange")
        self.move(x, 505, 665)
        self.assertTrue(self.c.closed)
        self.assertFalse(self.c.base.closed)
        x = x.copy()
        x[6] = -24
        self.tick(x, 665)
        self.assertFalse(self.c.closed)

    def test_silence_no_physical_load(self):
        result = verify_sampled.PacketTests().silence(PhaseSession, self.profile, model_for("free"))
        self.assertEqual(result, (None, 0, 0.))

    def test_same_timestamp_and_disconnect(self):
        s = PhaseSession(model_for("free"), self.profile)
        for i in range(16):
            self.assertTrue(s.receive(packet(pose()), "sender", 10000))
        self.assertFalse(s.calibrate(10001))
        for t in range(50000, 1000000, 50000):
            s.receive(packet(pose()), "sender", t)
        self.assertTrue(s.calibrate(1000000))
        self.assertTrue(s.receive(packet(pose()), "new", 1150000))
        self.assertIsInstance(s.trial.pinch, PhasePinch)
        self.assertIsNone(s.trial.pinch.reference)

    def test_replay_matches_receiver_and_menu_is_opt_in(self):
        with (patch.object(arrivals, "SampledSession", PhaseSession),
              patch.object(arrivals, "SampledPinch", PhasePinch)):
            self.assertGreater(arrivals.parity(sample(), self.profile, model_for("free")), 0)
        with patch.object(menu, "run") as run:
            menu.launch("N")
            run.assert_called_once_with(menu.LAB.with_name("phase_lab.py"), "--live")
            menu.launch("NL")
            run.assert_called_with(menu.LAB.with_name("phase_limit.py"), "--live")

    def test_limit_requires_both_channels_and_discards_old_h(self):
        ctl = LimitedPinch(self.profile.axis)
        for p, d in ((95, 45), (60, 78), (89.2, 77), (93, 72.8)):
            self.assertTrue(ctl.calibrate("H", [pose(30, 0, p, d)]*16))
        pinned = pose(30, 0, 95, 77)
        self.assertTrue(self.c.calibrate("H", [pinned]*16))
        self.assertFalse(ctl.calibrate("H", [pinned]*16))
        self.assertIn("LIMIT", ctl.status)
        self.assertIsNone(ctl.reference)
        self.assertFalse(ctl.closed)
        s = LimitedSession(model_for("free"), self.profile)
        for t in range(0, 1000000, 50000):
            self.assertTrue(s.receive(packet(pinned), "sender", t))
        self.assertFalse(s.calibrate(1000000))
        self.assertIsNone(s.trial.pinch.reference)

    def test_local_holdout_is_additive_and_rejects_old_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model, parent, target = root/"model", root/"m", root/"n"
            model.write_text("{}")
            base = holdout.parent
            parent.write_text(json.dumps(dict(configuration=base.configuration(model),
                                              transition=base.settings(model),
                                              sampled=base.protocol(model),
                                              role="35", prior_inputs=[])))
            old = root/"old"
            old.mkdir()
            (old/"glove.csv").write_text("known")
            original = parent.read_bytes()
            with (patch.object(holdout, "ROOT", root), patch.object(base, "PAIRED", root),
                  patch.object(holdout.GloveOnly, "load", return_value=self.profile)):
                holdout.freeze(parent, model, target)
                self.assertEqual(original, parent.read_bytes())
                with self.assertRaises(FileExistsError):
                    holdout.freeze(parent, model, target)
                with self.assertRaisesRegex(ValueError, "Prior recording"):
                    holdout.verify(target, old, model)
                with self.assertRaisesRegex(ValueError, "phase comparison"):
                    holdout.verify(parent, old, model)
                with (patch.object(base, "verify", return_value=("synthetic", {})),
                      patch.object(holdout, "read_cases", return_value=[sample()])):
                    holdout.compare(target, old, model)
                    with self.assertRaises(FileExistsError):
                        holdout.compare(target, old, model)
                    report = json.loads((root/"phase-score-synthetic.json").read_text())
                    self.assertEqual([g["mode"] for g in report["results"]], ["m", "m", "n", "n"])


if __name__ == "__main__":
    unittest.main()
