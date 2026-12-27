"""Synthetic regression tests for time-dependent control and data splits."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from assess_wearable import (Recording, contact_interval, load_recording, load_thumb_check,
                             paired_trace, replay, stable_after, validate)
from export_wearable_u1 import select_recording
from assess_wearable_objects import longest_ms
from assess_wearable_transfer import episodes
from audit_wearable_gap import lower_bound_mm
from audit_wearable_substeps import score as substep_score
from compare_wearable_dates import feature
from summarize_wearable import grouped
from verify_wearable_lab import glove
from wa100_holdout import B_ORDER, D_ORDER, freeze, verify, verify_paired_order
from wa100_temporal import AnchoredPinch, OppositionMemory, TemporalAssist
import wa100_usb_capture as capture
from wearable_lab import Trial, model_for


def pose(flex=50, root=0, index=25, distal=20):
    x = np.zeros(24)
    x[[0, 2, 5, 6]] = -np.array([flex, root, index, distal])
    return x


def tick(control, raw, n):
    for _ in range(n):
        command = np.zeros(7)
        control.update(raw, command)
    return command


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.p = glove()
        self.s = TemporalAssist(self.p)

    def test_no_verified_axis(self):
        for axis in (None, dict(channel=2, delta_deg=12., pairs=2),
                     dict(channel=2, delta_deg=-12., pairs=1)):
            self.p.axis = axis
            with self.assertRaises(ValueError):
                TemporalAssist(self.p)
            with self.assertRaises(ValueError):
                AnchoredPinch(axis)

    def test_keep_opposition_until_thumb_is_relaxed(self):
        tick(self.s, pose(5, 55, 0, 0), 80)
        q = tick(self.s, pose(60, 0, 0, 0), 100)
        self.assertEqual(tuple(q[:2]), (80, 35))
        self.assertFalse(tick(self.s, pose(0, 0, 0, 0), 20).any())
        self.assertEqual(tick(self.s, pose(60, 0, 0, 0), 100)[0], 0)

    def test_free_opposition_only_changes_first_axis_and_fades_before_contact(self):
        state = OppositionMemory(self.p)
        tick(state, pose(5, 55, 0, 0), 20)
        for index, expected in [(35, 80.), (42, 45.), (48, 10.), (61, 10.)]:
            cmd = np.array([10., 31., index, 10., 20., 30.])
            state.update(pose(60, 0), cmd)
            np.testing.assert_array_equal(cmd, [expected, 31, index, 10, 20, 30])
        tick(state, self.p.fist, 1)
        self.assertFalse(state.opposed)

    def test_isolated_flex_needs_visible_rest_and_a_flex_lead(self):
        state = OppositionMemory(self.p)
        tick(state, pose(60, 0, 0, 0), 50)
        self.assertFalse(state.bent)  # no preceding history
        tick(state, np.zeros(24), 25)
        tick(state, pose(60, 0, 0, 0), 19)
        self.assertFalse(state.bent)
        tick(state, pose(60, 0, 0, 0), 1)
        self.assertTrue(state.bent)
        initial = np.array([73., 34., 10., 15., 21., 0.])
        cmd = initial.copy()
        state.update(pose(60, 60, 10, 10), cmd)
        self.assertEqual(cmd[0], 0)
        np.testing.assert_array_equal(cmd[1:], initial[1:])
        state.update(pose(60, 60, 50, 35), cmd)
        self.assertFalse(state.bent)
        state.reset()
        tick(state, np.zeros(24), 30)
        tick(state, pose(5, 55, 0, 0), 30)
        tick(state, pose(60, 0, 0, 0), 30)
        self.assertTrue(state.opposed)
        self.assertFalse(state.bent)

    def test_r2_alone_with_nearly_straight_index_or_relaxed_reference(self):
        for flex, index, distal in ((55, 13, 10), (16, 25, 20)):
            guarded, legacy = TemporalAssist(self.p), TemporalAssist(self.p, confirm=False)
            for control in (guarded, legacy):
                tick(control, pose(flex, 0, index, distal), 400)
                tick(control, pose(flex, 20, index, distal), 100)
            self.assertTrue(legacy.closed)
            self.assertFalse(guarded.closed)
            tick(guarded, pose(55, 20, 50, 40), 30)
            self.assertTrue(guarded.closed)

    def test_contact_dwell_and_hysteresis(self):
        tick(self.s, pose(), 400)
        self.assertIsNotNone(self.s.reference)
        tick(self.s, pose(root=20), 19)
        self.assertFalse(self.s.closed)
        self.assertEqual(tick(self.s, pose(root=20), 1)[1], 34.75)
        tick(self.s, pose(root=7), 80)
        self.assertTrue(self.s.closed)
        tick(self.s, pose(), 25)
        self.assertFalse(self.s.closed)
        tick(self.s, np.zeros(24), 40)
        self.assertIsNone(self.s.reference)

    def test_correlated_index_is_one_digit(self):
        tick(self.s, pose(flex=60), 400)
        tick(self.s, pose(60, 0, 60, 20), 100)
        self.assertFalse(self.s.closed)
        tick(self.s, pose(60, 0, 60, 50), 40)
        self.assertTrue(self.s.closed)
        self.s.reset()
        self.assertFalse(self.s.closed)
        self.assertIsNone(self.s.reference)

    def test_fist_alone_cannot_trigger_direct_contact(self):
        tick(self.s, self.p.fist, 140)
        tick(self.s, pose(root=-10), 30)
        self.assertFalse(self.s.closed)
        tick(self.s, pose(root=14), 35)
        self.assertTrue(self.s.direct and self.s.closed)
        tick(self.s, pose(root=-10), 9)
        self.assertFalse(self.s.closed)
        tick(self.s, self.p.fist, 140)
        tick(self.s, np.zeros(24), 80)
        tick(self.s, pose(root=15), 50)
        self.assertFalse(self.s.direct or self.s.closed)

    def test_no_arm_during_an_unstable_hold(self):
        for i in range(50):
            tick(self.s, pose(root=20*(i % 2)), 10)
        self.assertIsNone(self.s.reference)

    def test_explicit_anchor_refuses_noise_and_forgets_bad_recalibration(self):
        control = AnchoredPinch(self.p.axis)
        self.assertIsNone(control.command(pose()))
        self.assertFalse(control.calibrate("H", [pose()]*10))
        self.assertTrue(control.calibrate("H", [pose()]*20))
        self.assertEqual(control.command(pose())[1], 30.56)
        for _ in range(30):
            control.command(pose(root=20))
        self.assertTrue(control.closed)
        self.assertFalse(control.calibrate("H", [pose(), pose(root=30)]*10))
        self.assertIsNone(control.command(pose()))
        self.assertTrue(control.calibrate("H", [pose()]*20))
        for _ in range(16):
            control.command(pose(15, -20, 55, 35))
        self.assertIsNone(control.reference)

    def test_false_labels_cannot_change_control(self):
        t = np.arange(0, 4000001, 10000)
        raw = np.asarray([pose(root=0 if v < 2200000 else 20) for v in t])
        m = model_for("free")
        results = []
        for label in ("touch", "hover"):
            rec = Recording("mock", "Live", t, raw, [(label, 0, 4000000)])
            results.append(replay(rec, self.p, "temporal", m)["holds"][0])
        self.assertTrue(results[0]["hit"])
        for key in ("force_fraction", "mm", "deg", "thumb_deg"):
            self.assertEqual(results[0][key], results[1][key])
        with self.assertRaises(ValueError):
            replay(rec, self.p, "anchored", m)

    def test_force_interval_ignores_command_and_subthreshold_force(self):
        t = np.arange(0, 40000, 5000)
        mm = np.array([0., 0., .3, .3, .3, .3, 0., .2])
        force = np.array([.3, .01, .31, .04, 0., .1, 0., .9])
        stats = contact_interval(t, mm, force, 5000, 35000)
        self.assertEqual(stats["min_mm"], 0.)
        self.assertEqual(stats["peak_n"], .31)
        self.assertEqual((stats["contact_ms"], stats["longest_ms"], stats["runs"]), (15, 10, 2))
        self.assertEqual(stats["first_ms"], 5)
        with self.assertRaises(ValueError):
            contact_interval(t, mm, force, 0, 0)

    def test_phase_boundary_and_recontact(self):
        t = np.arange(0, 6000000, 5000)
        rec = Recording("mock", "paired", t, np.zeros((len(t), 24)),
                        [("touch", 4000000, 5000000), ("release", 5000000, 6000000)],
                        reference_us=3000000, reference_start_us=2000000, approach_start_us=1000000)
        force = np.zeros(len(t))
        force[(t >= 3980000) & (t < 5100000)] = .12
        force[(t >= 5600000) & (t < 5700000)] = .02
        phases = paired_trace(rec, t, np.full((len(t), 2), 10.), force)
        self.assertEqual(phases["finish_approach"]["contact_ms"], 20)
        self.assertEqual(phases["terminal"]["contact_ms"], 1000)
        self.assertEqual(phases["post_reference"]["longest_ms"], 1020)
        self.assertEqual(phases["release"]["recontact_ms"], 100)

    def test_anchored_entry_and_release_thresholds_are_independent(self):
        for entry in (.45, .60, .65, .70, .75):
            ctrl = AnchoredPinch(self.p.axis, entry_fraction=entry)
            self.assertTrue(ctrl.calibrate("H", [pose()]*15))
            for _ in range(25):
                ctrl.command(pose(root=10))
            self.assertEqual(ctrl.closed, entry == .45)
            for _ in range(25):
                ctrl.command(pose(root=18))
            self.assertTrue(ctrl.closed)
            for _ in range(12):
                ctrl.command(pose())
            self.assertFalse(ctrl.closed)

    def test_joint_needs_two_digits_and_continuous_evidence(self):
        ctrl = AnchoredPinch(self.p.axis, joint_level=.5)
        self.assertTrue(ctrl.calibrate("H", [pose()]*15))
        index = pose(root=1, index=36, distal=27)
        both = index.copy()
        both[3] = -15.
        for _ in range(100):
            ctrl.command(index)
        self.assertFalse(ctrl.joint_closed or ctrl.closed)
        for _ in range(59):
            ctrl.command(both)
        ctrl.command(index)
        for _ in range(59):
            ctrl.command(both)
        self.assertFalse(ctrl.joint_closed)
        self.assertEqual(ctrl.command(both)[1], 34.75)
        self.assertTrue(ctrl.joint_closed)
        for _ in range(12):
            ctrl.command(pose())
        self.assertFalse(ctrl.joint_closed)
        ctrl.reset()
        self.assertIsNone(ctrl.command(both))

    def test_joint_never_prolongs_release_from_strong_closure(self):
        ctrl = AnchoredPinch(self.p.axis, joint_level=.5)
        ctrl.calibrate("H", [pose()]*15)
        for _ in range(80):
            ctrl.command(pose(root=20))
        weak = pose(root=0, index=36, distal=27)
        weak[1] = -12
        for _ in range(90):
            ctrl.command(weak)
        self.assertFalse(ctrl.closed or ctrl.joint_closed)
        for _ in range(20):
            ctrl.command(pose())
        for _ in range(60):
            ctrl.command(weak)
        self.assertTrue(ctrl.joint_closed)

    def test_h_reference_cannot_use_terminal_samples(self):
        t = np.arange(0, 4000001, 50000)
        rec = Recording("mock", "paired", t, np.array([pose() for _ in t]), [("hover", 3000000, 4000000)],
                        reference_start_us=1000000, reference_us=2000000)
        for lead in (-1, 251):
            with self.assertRaisesRegex(ValueError, "wholly inside"):
                replay(rec, self.p, "joint", model_for("free"), h_lead_ms=lead)

    def test_paired_export_uses_original_segment_numbers(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            (root/"capture.jsonl").touch()
            item = Mock(name="valid")
            item.name = root.name+"#3"
            with patch("export_wearable_u1.load_paired", return_value=[item]):
                self.assertIs(select_recording(root, "35", 3), item)
                with self.assertRaisesRegex(ValueError, "excluded"):
                    select_recording(root, "35", 1)

    def test_other_three_fingers_and_slew_limit(self):
        m = model_for("free")
        old, new = [Trial(m, k, self.p) for k in ("free", "temporal")]
        x = pose()
        x[[9, 13, 17]] = [-22, -13, -19]
        for _ in range(430):
            prev = new.cmd.copy()
            old.step(x)
            new.step(x)
            self.assertLessEqual(abs(new.cmd-prev).max(), .700001)
            np.testing.assert_allclose(new.cmd[3:6], old.cmd[3:6])

    def test_integrity_and_release_definition(self):
        for times in ([0, 0], [0, 200001]):
            with self.assertRaises(ValueError):
                validate(np.array(times), np.zeros((2, 24)))
        with self.assertRaises(ValueError):
            validate(np.array([0, 1]), np.full((2, 24), np.nan))
        self.assertIsNone(stable_after(np.ones(19, bool)))
        self.assertEqual(stable_after(np.array([0, 1, 0]+[1]*20)), 3)
        self.assertEqual(longest_ms([3]*9+[7]+[3]*3, 3), 45)
        self.assertEqual(longest_ms([], 3), 0)

    def test_holdout_requires_both_wrists_and_prescribed_crossover(self):
        rows = []
        for wrist in ("level", "tilted"):
            for take, pose in [(1, "pinch"), (1, "hover"), (2, "hover"), (2, "pinch")]:
                rows.append(dict(segment=len(rows)+1, take=take, pose="index_"+pose, wrist=wrist))
        verify_paired_order([r for r in rows for _ in range(2)], 8)
        with self.assertRaisesRegex(ValueError, "Missing"):
            verify_paired_order(rows[:-1], 8)
        with self.assertRaisesRegex(ValueError, "order"):
            verify_paired_order(rows[:2]+rows[3:], 8)
        with self.assertRaisesRegex(ValueError, "wrist"):
            verify_paired_order([dict(r, wrist="level") for r in rows], 8)

    def test_frozen_protocol_rejects_renames_and_changes(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            fake = root/"profile.json"
            fake.write_text("{}", encoding="utf8")
            old = root/"old"
            old.mkdir()
            (old/"glove.csv").write_text("history")
            manifest = root/"freeze.json"
            with patch("wa100_holdout.ROOT", root), patch("wa100_holdout.PAIRED", root), patch(
                    "wa100_holdout.GloveOnly.load", return_value=self.p):
                freeze(fake, manifest)
                with self.assertRaises(FileExistsError):
                    freeze(fake, manifest)
            folder = root/datetime.now().strftime("%Y%m%d-%H%M%S-%f-B")
            folder.mkdir()
            (folder/"glove.csv").write_text("history")
            with self.assertRaisesRegex(ValueError, "Prior recording"):
                verify(manifest, folder, fake)
            (folder/"glove.csv").write_text("new")
            payload = json.loads(manifest.read_text())
            payload["frozen_at"] = (datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
            manifest.write_text(json.dumps(payload))
            rec = Recording("mock", "USB", np.arange(2), np.zeros((2, 24)),
                            [(p, 0, 7000000) for p in B_ORDER])
            with patch("wa100_holdout.load_recording", return_value=rec):
                modes, _ = verify(manifest, folder, fake)
                self.assertEqual(modes, ["free", "relative", "temporal", "opposition"])
                rec.events.pop()
                with self.assertRaisesRegex(ValueError, "14 holds"):
                    verify(manifest, folder, fake)
            fake.write_text("changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                verify(manifest, folder, fake)

    def test_mixed_roles_rejected(self):
        with tempfile.TemporaryDirectory() as base:
            folder = Path(base)
            (folder/"glove.csv").write_text("us,role\n1,35\n2,33\n")
            with self.assertRaisesRegex(ValueError, "mixed"):
                load_recording(folder, "35")

    def test_d_capture_has_no_camera_or_training_and_scores_frozen_sequence(self):
        # Exercise real packet parsing, file writers and cue timing on a fake clock.
        with (tempfile.TemporaryDirectory() as base, patch.object(capture, "tk") as ui,
              patch.object(capture.socket, "socket"), patch.object(capture, "us") as clock,
              patch.object(capture.threading, "Thread") as worker,
              patch.object(capture, "OUT", Path(base))):
            root = Path(base)
            fake, manifest = root/"model.json", root/"freeze.json"
            fake.write_text("{}", encoding="utf8")
            with patch("wa100_holdout.ROOT", root), patch("wa100_holdout.PAIRED", root), patch(
                    "wa100_holdout.GloveOnly.load", return_value=self.p):
                freeze(fake, manifest)
            clock.return_value = 1000000
            ui.StringVar.return_value.get.return_value = "D"
            ui.BooleanVar.return_value.get.return_value = False
            rec = capture.Recorder(Mock(), SimpleNamespace(role=self.p.role, plan="D"))
            worker.assert_called_once_with(target=rec.listen, daemon=True)
            rec.action()
            folder = rec.path
            self.assertEqual(rec.sequence, D_ORDER)
            self.assertEqual([D_ORDER[i+1] for i, l in enumerate(D_ORDER) if l == "fist"], ["touch", "hover"])
            packet = json.dumps({self.p.role: {"Parameter": [
                {"Name": f"r{k}", "Value": 0} for k in range(24)]}}).encode()

            def receive(_size):
                if clock.return_value >= rec.start+151000000:
                    raise OSError("end of synthetic packets")
                clock.return_value += 100000
                return packet, ("127.0.0.1", 12345)

            rec.socket.recvfrom.side_effect = receive
            rec.listen()
            clock.return_value = rec.start
            for label in D_ORDER:
                clock.return_value += 4000000 if label == "ready" else 7000000
                rec.update()
            rec.close()
            self.assertEqual({p.name for p in folder.iterdir()}, {"session.json", "glove.csv", "events.csv"})
            self.assertEqual(load_recording(folder, self.p.role).source, "Angles")
            modes, _ = verify(manifest, folder, fake)
            self.assertEqual(modes, ["free", "relative", "temporal", "opposition"])
            (folder/"camera.csv").touch()
            with self.assertRaisesRegex(ValueError, "glove-only"):
                verify(manifest, folder, fake)

    def test_video_plans_keep_separate_camera_worker(self):
        with (tempfile.TemporaryDirectory() as base, patch.object(capture, "tk") as ui,
              patch.object(capture.socket, "socket"), patch.object(capture.threading, "Thread") as worker,
              patch.object(capture, "OUT", Path(base))):
            rec = capture.Recorder(Mock(), SimpleNamespace(role="35", plan="B", camera=1))
            self.assertEqual([call.kwargs["target"] for call in worker.call_args_list], [rec.listen, rec.camera])
            self.assertEqual([c.kwargs["value"] for c in ui.Radiobutton.call_args_list], ["A", "B", "C"])
            rec.close()

    def test_thumb_check_only_splits_at_a_cue_boundary(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            meta = dict(state="complete", side="r", protocol="isolated_flex", role="35",
                        completed_segments=2, segments=2, samples=280)
            (root/"status.json").write_text(json.dumps(meta))
            rows = [dict(t_s=i/20+(6 if i >= 140 else 0), side="r", role="35", take=1,
                         pose="open" if i < 140 else "thumb_flex", raw={f"r{k}": 0 for k in range(24)})
                    for i in range(280)]
            def save():
                (root/"capture.jsonl").write_text("\n".join(map(json.dumps, rows)))
            save()
            self.assertEqual(len(load_thumb_check(root, "35")), 2)
            rows[139]["t_s"] += 6
            save()
            with self.assertRaisesRegex(ValueError, "inside a thumb cue"):
                load_thumb_check(root, "35")

    def test_local_difference_ignores_calibration_offset_and_future_samples(self):
        t = np.arange(0, 5000000, 50000)
        raw = np.array([pose(root=0 if v < 2000000 else 20) for v in t])
        rec = Recording("mock", "paired", t, raw, [("touch", 2000000, 4000000)], reference_us=1500000)
        first, label = feature(rec)
        rec.raw += 15.
        rec.raw[rec.t >= 4000000] = 200.
        shifted, _ = feature(rec)
        self.assertEqual(label, 1)
        self.assertFalse(np.allclose(first[0], shifted[0]))
        np.testing.assert_allclose(first[1], shifted[1], atol=1e-12)
        rec.reference_us = 2200000
        with self.assertRaises(ValueError):
            feature(rec)

    def test_transfer_excludes_calibration_and_preserves_final_interval(self):
        t = np.arange(0, 15100000, 50000)
        events = [("hover", 0, 5000000), ("touch", 5000000, 10000000),
                  ("open", 10000000, 15000000)]
        rec = Recording("batch", "Live", t, np.zeros((len(t), 24)), events)
        episode, = episodes(rec)
        self.assertEqual(episode.reference_us, 2500000)
        self.assertEqual(episode.events[0], ("hover", episode.reference_us, 5000000))
        self.assertEqual(episode.t[-1], events[-1][2])
        rec.excluded = 1
        self.assertFalse(list(episodes(rec)))
        rec.excluded = 0
        events[1] = ("touch", 5200000, 10000000)
        with self.assertRaisesRegex(ValueError, "discontinuous"):
            list(episodes(rec))

    def test_substeps_capture_short_load_and_clearance_after_failed_touch(self):
        ticks = np.arange(1200)*1000
        gap = np.full(len(ticks), 10.)
        force = np.zeros(len(ticks))
        force[[1, 3, 999, 1000]] = .02
        args = (ticks, gap, force, 200000, 1000000)
        row = substep_score(*args, .01)
        self.assertFalse(row["hit"])
        self.assertEqual((row["total_ms"], row["early_ms"], row["release_load_ms"]), (4, 2, 1))
        self.assertEqual(row["clearance_ms"], 1)
        self.assertIsNone(substep_score(*args, .02)["clearance_ms"])
        force[100:1000] = .05
        gap[100:1000] = .3
        self.assertTrue(substep_score(*args, .01)["hit"])

    def test_gap_certificate_uses_both_current_mesh_poses(self):
        points = np.array([[-.001, 0., 0.], [.001, 0., 0.]])
        # Rotate the local x-axis of mesh B to the world y-axis.
        rotations = [np.eye(3), np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])]
        positions = np.array([[0., 0., 0.], [.004, 0., 0.]])
        def bound(axis):
            return lower_bound_mm([points, points], rotations, positions, np.array(axis))
        self.assertAlmostEqual(bound([-2., 0., 0.]), 3.)
        self.assertEqual(bound([0., 0., 0.]), 0.)
        self.assertEqual(bound([0., 1., 0.]), 0.)
        positions[1, 0] = .0005
        self.assertEqual(bound([1., 0., 0.]), 0.)

    def test_failure_load_counted_outside_successful_release_times(self):
        phases = {"post_reference": {"contact_ms": 295}, "release": {"contact_ms": 2630}}
        row = dict(session="segment", mode="joint", packets=40, step_us_p50_p95=[1., 2.],
                   h_ok=True, phases=phases, holds=[{"pose": "touch", "from": "",
                   "force_fraction": .3933, "hit": False, "mm": 10.}])
        stats = grouped({"reports": [row]})["joint"]
        self.assertEqual(stats["missed_release_load_ms"], 2630)
        self.assertEqual(stats["missed_release_loaded"], 1)
        self.assertEqual(stats["h_accepted"], 1)
        self.assertEqual(stats["release_ms"]["n"], 0)

    def test_aggregation_distinguishes_hold_from_transient_contact(self):
        row = dict(session="20261201-a", mode="free", packets=50, step_us_p50_p95=[2., 3.],
                   holds=[dict(pose="hover", mm=10., target=True, force_fraction=0.,
                               full_contact_fraction=.1, after_1s_contact_ms=5),
                          dict(pose="curl", thumb_deg=[1., 25.], force_fraction=0.)])
        stats = grouped({"reports": [row]})["free"]
        self.assertEqual(stats["hover_contact"], [0, 1])
        self.assertEqual(stats["hover_after_1s"], 1)
        self.assertEqual(stats["isolated_flex"], [1, 1])
        with self.assertRaises(ValueError):
            grouped({"reports": [row, row]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
