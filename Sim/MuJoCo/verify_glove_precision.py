"""Run from the project root. No hardware, sockets or recording files required.

With --recordings, additionally replay the local December right-glove sessions.
"""
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import mujoco as mj
import numpy as np

import object_bridge as bridge
from continuous_retarget import ContinuousRetarget, HoverReference, RIGHT_CHANNELS, WearingGuide
from handdriver_mujoco import load_profile


ROOT = Path(__file__).resolve().parents[2] / "Logs/MuJoCo/ObjectBridge"
LIVE = ROOT / "GloveAnchorsLive"
REPLAY = "--recordings" in sys.argv


def fixture():
    pose = {"position": dict(x=0, y=.6, z=0), "quaternion": dict(x=-.5, y=.5, z=-.5, w=.5)}
    return dict(protocol=bridge.PROTOCOL, session="precision", sequence=1, hand_control="mujoco-retarget",
                qpos=[0]*6, glove_role="test", glove_rx_us=1, unity_tx_us=1, glove_angles_deg=[0]*24,
                palm=pose, wrist=pose, hand_scale=2.592, floor_y_m=0, objects=[
                    dict(id="box", mass_kg=.08, size_m=dict(x=.04, y=.04, z=.04),
                         pose=dict(pose, position=dict(x=1, y=.02, z=0)), center_m=dict(x=0, y=0, z=0))])


def decode(fields):
    return bridge.decode(json.dumps(fields).encode())


def synthetic():
    return dict(role="test", channels=RIGHT_CHANNELS, free=dict(
        neutral=[0]*24, closedShift=[0]*24, axes=[dict(values=[0]*24) for _ in range(6)]))


def raw(row):
    return np.array([row["raw"][name] for name in RIGHT_CHANNELS])


def recordings(folder):
    groups = defaultdict(list)
    with (LIVE / folder / "capture.jsonl").open(encoding="utf-8-sig") as stream:
        for row in map(json.loads, stream):
            groups[row.get("segment", (row["take"], row["pose"]))].append(row)
    return groups


def scene(area):
    wire = json.loads((ROOT / area / "play_wire.json").read_text(encoding="utf-8-sig"))
    frame = json.loads(wire["frames"][0]["wire_json"])
    return decode(dict(frame, hand_control="mujoco-retarget", glove_rx_us=0, unity_tx_us=0))


def simulate(world, frames):
    # Preserve packet timing while stepping the production solver at 1 kHz.
    now = 0
    samples = defaultdict(list)
    with patch.object(bridge.time, "time_ns", lambda: now * 1000):
        for phase, frame in frames:
            while now and now + 1000 <= frame.glove_rx_us:
                now += 1000
                world.step()
            now = frame.glove_rx_us
            world.set_hand(frame)
            mj.mj_forward(world.model, world.data)
            state = world.hand_state()
            samples[phase].append((state["pinch_progress"], state["distal_gap_m"] * 1000,
                                   state["pad_gap_m"] * 1000, *np.rad2deg(world.data.qpos[world.active]),
                                   state["tip_contact"]))
    return {k: np.array(v) for k, v in samples.items()}


class Precision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = bridge.build_scene().xml
        cls.assets = bridge.read_mesh_assets(bridge.ET.parse(bridge.MODEL).getroot())[1]
        if REPLAY:
            cls.profile = load_profile(LIVE / "20261210-thumb-mount-retarget/profile-opposition-range.json")

    def test_wire(self):
        self.assertIsNone(decode(fixture()).pinch_signal)
        frame = dict(fixture(), use_pinch_signal=True, pinch_signal=0, thumb_opposition=.6,
                     thumb_flexion=.4, thumb_confidence=1.)
        self.assertEqual(decode(frame).thumb_signal, (.6, .4, 1.))
        self.assertTrue(decode(dict(frame, free_thumb=True)).free_thumb)
        self.assertTrue(decode(dict(frame, wearing_guide=True)).wearing)
        with self.assertRaises(ValueError):
            decode(dict(frame, free_thumb=True, wearing_guide=True))
        for override in (dict(free_thumb="true"), dict(free_thumb=True, pinch_signal=.8)):
            with self.assertRaises(ValueError):
                decode(dict(frame, **override))
        for field, value in (("pinch_signal", -1), ("thumb_opposition", 1.1),
                             ("thumb_confidence", True), ("thumb_flexion", float("nan"))):
            with self.assertRaises(ValueError):
                decode(dict(frame, **{field: value}))

    def test_wearing_guide_requires_local_evidence(self):
        def pose(value):
            return [[value] * len(WearingGuide.columns)] * 2
        profile = dict(version=1, role="test", hover=pose(-15), touch=pose(-25), other=pose(0))
        guide = WearingGuide(profile, "test")
        for raw_value, weight in [(0, 0.), (-15, .86), (-25, 1.), (-90, 0.)]:
            prediction, confidence = guide.estimate(np.full(24, raw_value))
            self.assertAlmostEqual(prediction, weight)
            self.assertEqual(confidence, 0. if raw_value == -90 else 1.)
        with self.assertRaises(ValueError):
            WearingGuide(profile, "other")
        with self.assertRaises(ValueError):
            WearingGuide(dict(profile, touch=pose(float("nan"))), "test")
        frame = decode(fixture())
        world = bridge.ObjectWorld(self.template, self.assets, frame, dict(synthetic(), wearingGuide=guide))
        re = world.retarget
        for i in range(30):
            re.offer("test", np.full(24, -25.), 1000000+i*20000, np.zeros(6), pinch_signal=0., wearing=True)
        self.assertGreater(re.progress, .99)
        re.offer("test", np.full(24, -25.), 1600000, np.zeros(6), pinch_signal=0., free_thumb=True)
        self.assertEqual(re.progress, 0.)

    def test_relative_hover_requires_a_stable_reference(self):
        ref = HoverReference()
        raw = np.zeros(24)
        for t in range(0, 500000, 20000):
            self.assertEqual(ref.update(raw, t, .9), 0.)
        raw[2] = -4
        self.assertEqual(ref.update(raw, 500000, 1.), 1.)
        self.assertEqual(ref.update(raw, 520000, 0.), 0.)
        self.assertEqual(ref.update(raw, 800000, 1.), 0.)

    def test_free_root_release_and_timeout(self):
        world = bridge.ObjectWorld(self.template, self.assets, decode(fixture()), synthetic())
        re = world.retarget
        def move(t, root, u, v, free=True):
            raw = np.zeros(24)
            raw[2], raw[20] = -60 * root, 40 * root
            return np.rad2deg(re.offer("test", raw, t, np.zeros(6), pinch_signal=0.,
                                       thumb_signal=(u, v, 1.), free_thumb=free))
        self.assertLess(move(1000000, 1., .2, .8)[0], 20.)
        self.assertGreater(move(1020000, 1., 1., 0.)[0], 89.)
        curled = move(1040000, .85, .45, .6)
        self.assertGreater(curled[0], 89.)
        self.assertGreater(curled[1], 30.)
        self.assertEqual(curled[2], 0.)
        self.assertLess(move(1060000, .1, .1, .6)[0], 10.)
        move(1080000, 1., 1., 0.)
        self.assertLess(move(1400000, 1., .2, .6)[0], 20.)
        move(1420000, 1., 1., 0.)
        self.assertLess(move(1440000, 1., .2, .6, free=False)[0], 20.)

    def test_free_touch_hover_release(self):
        frame = decode(fixture())
        world = bridge.ObjectWorld(self.template, self.assets, frame, synthetic())
        self.assertTrue(world.retarget.fingertip)
        def frames():
            now = 1000000
            for phase, value in [("free", 0.), ("touch", 1.), ("hover", .86), ("open", 0.)]:
                for i in range(85):
                    now += 20000
                    yield phase, replace(frame, glove_rx_us=now, pinch_signal=value,
                                         thumb_signal=(.6, .4, 1.) if phase == "free" else None)
        output = simulate(world, frames())
        np.testing.assert_allclose(output["free"][-1, 3:5], [54., 22.], atol=2.)
        self.assertTrue(np.all((output["touch"][-25:, 1] > 0) & (output["touch"][-25:, 1] < 1.5)))
        self.assertTrue(output["touch"][-25:, -1].all())
        self.assertGreater(np.median(output["hover"][-25:, 1]), 10)
        self.assertGreater(output["open"][-1, 1], 200)
        self.assertFalse(world.data.warning.number.any())
        # The old guide must not survive a dropout and a newly opened hand.
        re = world.retarget
        zeros = np.zeros(6)
        stamp = re.stamp_us
        self.assertIsNone(re.offer("other", np.zeros(24), stamp + 1000, zeros))
        self.assertIsNone(re.offer("test", None, stamp + 2000, zeros))
        self.assertIsNone(re.offer("test", np.zeros(24), stamp - 1, zeros))
        re.offer("test", np.zeros(24), stamp + 30000, zeros, pinch_signal=1.)
        self.assertGreater(re.progress, .25)
        re.offer("test", np.zeros(24), stamp + 400000, zeros)
        self.assertEqual(re.progress, 0)

    @unittest.skipUnless(REPLAY, "requires local glove recordings")
    def test_bending_sweep_from_recorded_opposition(self):
        world = bridge.ObjectWorld(self.template, self.assets, scene("Flange626"), self.profile)
        groups = recordings("20261209-193542-opposition-range")
        for (take, action), rows in groups.items():
            if action != "opposition":
                continue
            re = ContinuousRetarget(world.model, world.active, world.couplings, self.profile, fingertip=True)
            re.glove.neutral = np.median([raw(r) for r in groups[take, "open"][-60:]], axis=0)
            frame = np.median([raw(r) for r in rows[-40:]], axis=0)
            goal = np.zeros(6)
            for i in range(7):
                # Controlled perturbation of r0. This is not a new wearing trial.
                sample = frame.copy()
                sample[0] -= i * 9.
                goal = re.offer(self.profile["role"], sample, 1000000 + i*20000, goal,
                                pinch_signal=0., free_thumb=True)
                self.assertGreater(np.rad2deg(goal[0]), 85.)
                self.assertLess(np.rad2deg(goal[2]), 5.)
            self.assertGreater(np.rad2deg(goal[1]), 30.)

    @unittest.skipUnless(REPLAY, "requires local glove recordings")
    def test_thumb_examples(self):
        world = bridge.ObjectWorld(self.template, self.assets, scene("Flange626"), self.profile)
        for folder, pose in [("20261208-104317-focused", "thumb_both"),
                             ("20261209-194951-isolated-flex", "thumb_flex"),
                             ("20261209-193542-opposition-range", "opposition")]:
            groups = recordings(folder)
            for (take, action), rows in groups.items():
                if action != pose:
                    continue
                re = ContinuousRetarget(world.model, world.active, world.couplings, self.profile, fingertip=True)
                re.glove.neutral = np.median([raw(r) for r in groups[take, "open"][-60:]], axis=0)
                goal = np.zeros(6)
                hold = []
                for row in rows:
                    goal = re.offer(row["role"], raw(row), round(row["t_s"] * 1e6), goal)
                    hold.append([*np.rad2deg(goal[:3]), re.progress])
                median = np.median(hold[-40:], axis=0)
                print(pose, take, "last 40 median [yaw, flex, index, guide]", median.round(2))
                self.assertLess(median[3], .1)
                if pose == "thumb_both":
                    self.assertTrue(min(median[:2]) > 35 and median[2] < 5)
                elif pose == "thumb_flex":
                    self.assertTrue(median[0] < 2 and median[1] > 20)
                else:
                    self.assertGreater(median[0], 80)

    @unittest.skipUnless(REPLAY, "requires local glove recordings")
    def test_paired_replay(self):
        groups = recordings("20261209-131856-paired-fixed-wrist")
        for area in ("Flange626", "Flange626Seabed"):
            base = scene(area)
            for segment, rows in groups.items():
                if area == "Flange626Seabed" and segment != 5:
                    continue
                world = bridge.ObjectWorld(self.template, self.assets, base, self.profile)
                frames = ((r["phase"], replace(base, glove_rx_us=round(r["t_s"]*1e6),
                                               glove_role=r["role"], glove_angles=raw(r))) for r in rows)
                output = simulate(world, frames)
                terminal = output["terminal"]
                median = np.median(terminal, axis=0)
                print(area, segment, rows[0]["pose"], "guide, hull mm, pad mm", median[:3].round(3),
                      "fraction below 1.5 mm", round(np.mean(terminal[:, 1] < 1.5), 3),
                      "contact fraction", round(np.mean(terminal[:, -1]), 3),
                      "earlier reference contact fraction", round(np.mean(output["reference"][:, -1]), 3),
                      flush=True)
                self.assertFalse(world.data.warning.number.any())
                self.assertLess(output["release"][-1, 0], .1)
                if rows[0]["pose"] == "index_pinch":
                    self.assertTrue(0 < median[1] < 1.5 and median[-1] == 1)
                else:
                    self.assertTrue(median[1] > 10 and median[-1] == 0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
