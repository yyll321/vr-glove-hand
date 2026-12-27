"""Offline regression checks. Run after downloading the two pinned meshes. No camera or UDP required."""
import json
import unittest
from unittest.mock import patch
from contextlib import contextmanager
from pathlib import Path
import tempfile

import mujoco as mj
import numpy as np

from wearable_lab import Trial, model_for, live, trial
from wa100_glove_only import GloveOnly, COLUMNS, Pinch, learn_pinch
from wa100_usb_capture import angles, bounds
from wa100_usb_vision import contour_gap
from wa100_usb_train import train


def example(name, n, angle):
    row = np.zeros(24)
    row[2] = angle
    if name=="fist":
        row[:20] = -60
    return dict(session="mock",step=n,pose=name,angles=row.tolist(),
                gap_px={"hover":15.,"touch":0.}.get(name))


def glove():
    poses = [example(name,i,angle) for i,(name,angle) in enumerate([
        ("open",10),("fist",-60),("hover",0),("touch",-20),("hover",5),("touch",-15)])]
    return GloveOnly(dict(version=1,role="35",columns=COLUMNS,poses=poses))


def packet(n=24):
    return json.dumps({"35":{"Parameter":[dict(Name=f"r{i}",Value=0.) for i in range(n)]}}).encode()


class Checks(unittest.TestCase):
    def test_packets_and_image_bounds(self):
        self.assertIsNone(angles(packet(23),"35"))
        self.assertIsNone(angles(packet(),"33"))
        self.assertEqual(len(angles(packet(),"35")),24)
        frame=np.zeros((480,640,3),np.uint8)
        self.assertEqual(bounds(frame,True),(128,48,537,451))
        self.assertEqual(bounds(frame,False),(0,0,640,480))

    def test_side_silhouette(self):
        im = np.full((100,100,3),240,np.uint8)
        self.assertIsNone(contour_gap(im,(0,0,100,100),True))
        im[60:85,:78] = (100,40,31)
        im[:40,48:78] = (100,40,31)
        self.assertAlmostEqual(contour_gap(im,(0,0,100,100),True),20)
        im[40:60,48:78] = (100,40,31)
        self.assertEqual(contour_gap(im,(0,0,100,100),True),0.)

    def test_test_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/"a"
            a.mkdir()
            with patch("wa100_usb_train.load",return_value=({"group":"A","role":"35"},)):
                with self.assertRaises(ValueError):
                    train(a,a)

    def test_pinch_calibration(self):
        p=glove()
        self.assertEqual(p.axis["channel"],2)
        self.assertEqual(p.axis["delta_deg"],-20.)
        self.assertIsNone(learn_pinch([example("hover",1,0),example("touch",2,-20)]))
        h=np.zeros((24,24))
        t=h.copy()
        t[:,2]=-20.
        a=Pinch(p.axis)
        self.assertFalse(a.calibrate("T",t))
        self.assertTrue(a.calibrate("H",h))
        self.assertAlmostEqual(a.command(t[0])[1],34.75)
        self.assertIsNone(a.command(p.fist))
        self.assertFalse(a.calibrate("T",h))
        self.assertTrue(a.calibrate("T",t))
        self.assertAlmostEqual(a.command(t[0]*.5)[1],(30.56+34.75)*.5)

    def test_physical_close_and_return(self):
        m=model_for("pinch")
        state=Trial(m,"pinch",glove())
        raw=np.zeros(24)
        state.pinch.calibrate("H",[raw]*20)
        for value in (0,-20,0):
            raw[2]=value
            for _ in range(300):
                state.step(raw)
            d=state.d
            if value==0:
                distance=mj.mj_geomDistance(m,d,m.geom("Thumb_L3_mesh").id,
                                            m.geom("Index_Finger_L2_mesh").id,.5,None)
                self.assertAlmostEqual(distance,.01,delta=.0005)
                self.assertEqual(d.ncon,0)
            else:
                f=np.empty(6)
                self.assertGreater(d.ncon,0)
                mj.mj_contactForce(m,d,0,f)
                self.assertGreater(f[0],.01)

    def test_armed_pinch_releases(self):
        p=glove()
        s=Trial(model_for("relative"),"relative",p)
        x=np.zeros(24)
        for _ in range(180):
            s.step(x)
        self.assertIsNotNone(s.assist.reference)
        x[2]=-20
        for _ in range(220):
            s.step(x)
        self.assertGreater(s.d.ncon,0)
        for _ in range(210):
            s.step(p.fist)
        self.assertIsNone(s.assist.reference)
        for _ in range(240):
            s.step(p.open)
        self.assertEqual(s.d.ncon,0)

    def test_cap_and_lock(self):
        m=model_for("cap")
        self.assertEqual(m.nu,7)
        p=glove()
        for locked in (True,False):
            state=Trial(m,"cap",p,locked)
            self.assertEqual(state.d.ncon,0)
            for _ in range(100):
                state.step(p.open)
            self.assertLess(abs(state.angle),.1)
            for _ in range(440):
                state.step(p.fist)
            self.assertGreater(state.bilateral,0)
            if locked:
                self.assertLess(abs(state.angle),1.)
            else:
                self.assertGreater(state.angle,20.)
            self.assertAlmostEqual(state.d.joint("rise").qpos[0],state.angle/360*.003,delta=.0001)
            self.assertLess(state.max_pitch_error,.1)
            self.assertLess(state.max_penetration,.5)

    def test_pen_can_fall(self):
        m=model_for("pen")
        self.assertEqual(m.joint("free_pen").type[0],mj.mjtJoint.mjJNT_FREE)
        p=glove()
        state=Trial(m,"pen",p)
        self.assertEqual(state.d.ncon,0)
        state.d.joint("free_pen").qpos[0]=.25
        for _ in range(80):
            state.step(p.open)
        self.assertIsNotNone(state.drop)
        self.assertFalse(state.result()["ordered_round_trip"])

    def test_reject_aborted(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            (d/"session.json").write_text('{"complete":false}')
            with self.assertRaises(ValueError):
                trial(d,"pen",1)

    def test_live(self):
        class Window:
            cam=mj.MjvCamera()
            loops=0
            def is_running(self):
                return self.loops<4
            def sync(self):
                self.loops+=1
            def set_texts(self,texts):
                self.text=texts[2]
            @contextmanager
            def lock(self):
                yield

        for task in ("free","pinch","relative","opposition","temporal","anchored","joint","h-45","pen","cap"):
            window=Window()
            with patch("wearable_lab.socket.socket") as s, patch("mujoco.viewer.launch_passive") as viewer:
                sock=s.return_value.__enter__.return_value
                sock.recvfrom.side_effect=[(packet(),("127.0.0.1",1)),*[BlockingIOError]*4]
                viewer.return_value.__enter__.return_value=window
                live(model_for(task),task,glove(),False)
            self.assertIn(task,window.text)
            self.assertNotIn("NO UDP",window.text)


if __name__=="__main__":
    unittest.main(verbosity=2)
