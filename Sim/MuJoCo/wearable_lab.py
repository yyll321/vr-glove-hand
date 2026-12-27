"""Glove-only WA100 live control and timestamped wearable trial replay. No camera input."""
import argparse
from collections import deque
import csv
import json
from pathlib import Path
import socket
import sys
import time

import mujoco as mj
import numpy as np

from wearable_scene import DIR, build, framing, fetch_models
from dexterity_lab import nominal
from dexterity_scene import camera
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"Tools"))
from wa100_glove_only import GloveOnly, ROOT, Pinch, RelativeAssist
from wa100_temporal import AnchoredPinch, OppositionMemory, TemporalAssist
from handdriver_packet import parse_packet


def read_rows(path):
    with path.open(encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def trial(folder, task, repeat):
    meta = json.loads((folder/"session.json").read_text())
    tag = "passpen" if task == "pen" else "cap"
    if not meta["complete"] or meta["group"] != "C":
        raise ValueError("Use a complete C recording")
    e = [e for e in read_rows(folder/"events.csv") if e["label"]==tag][repeat-1]
    rows = [r for r in read_rows(folder/"glove.csv") if int(e["start"])<=int(r["us"])<int(e["end"])]
    if len(rows)<2 or any(r["role"]!=meta["role"] for r in rows):
        raise ValueError("Missing or mixed right-hand packets")
    t = (np.array([int(r["us"]) for r in rows])-int(e["start"]))*1e-6
    if t[0]>.2 or np.max(np.diff(t))>.2 or min(np.diff(t))<=0 or t[-1]<11.8:
        raise ValueError("Packet timing unsuitable for continuous replay")
    raw = np.array([[float(r[f"r{i}"]) for i in range(24)] for r in rows])
    return meta["role"],t,raw


H_MODES = {"anchored": {}, "h-45": dict(entry_fraction=.45), "joint": dict(joint_level=.5)}
HAND_ONLY = ("free","pinch","relative","temporal","opposition",*H_MODES)


def model_for(task):
    return nominal("gap") if task in HAND_ONLY else build(task)


class Trial:
    def __init__(self,m,task,profile,lock=False):
        self.m = m
        self.d = mj.MjData(m)
        self.substeps = round(.005/m.opt.timestep)
        if not np.isclose(self.substeps*m.opt.timestep,.005):
            raise ValueError("The simulation step must divide a 5 ms control interval")
        self.max_pitch_error = 0.
        self.max_penetration = 0.
        self.task = task
        self.profile = profile
        self.lock = lock
        self.cmd = np.zeros(7)
        if task=="cap":
            self.cmd[:3] = [80.,17.,43.]
        self.d.ctrl[:] = np.deg2rad(self.cmd)
        self.d.qpos[m.jnt_qposadr[m.actuator_trnid[:,0]]] = self.d.ctrl
        for a,b in zip(m.eq_obj1id,m.eq_obj2id):
            self.d.qpos[m.jnt_qposadr[a]] = self.d.qpos[m.jnt_qposadr[b]]
        mj.mj_forward(m,self.d)
        self.hits = np.zeros(5)
        self.contacts = np.zeros(5)
        self.bilateral = 0
        self.drop = None
        self.steps = 0
        self.peak = 0.
        self.angle = 0.
        self.obj = -1 if task in HAND_ONLY else m.geom("workpiece").id
        self.pinch = AnchoredPinch(profile.axis, **H_MODES[task]) if task in H_MODES else Pinch(profile.axis)
        self.assist = RelativeAssist(profile.axis)
        self.temporal = TemporalAssist(profile) if task == "temporal" else None
        self.opposition = OppositionMemory(profile) if task == "opposition" else None
        self.grip = 0.
        self.tip_mask = 0
        self.directions = []
        self.transfer = (3,6,12,24,12,6,3)  # adjacent pairs from thumb/index out and back
        self.passed = self.streak = 0
        self.pose = "waiting"
        self.last = None

    def step(self,raw):
        # A 5 ms simulation tick. The six hand commands depend only on the hand packet.
        p = self.profile
        if self.last is None:
            self.last = raw.copy()
        self.last += .12*(raw-self.last)
        x = self.last
        q = np.zeros(7)
        prediction = p.predict(x)
        self.pose = prediction[0]
        if self.task in ("free","relative","temporal","opposition"):
            q[:6] = p.command(x,prediction,static_pinch=self.temporal is None)
            if self.opposition is not None:
                self.opposition.update(x,q)
                self.pose += "   "+self.opposition.status
            if self.temporal is not None:
                self.temporal.update(x,q)
                self.pose = self.temporal.status
            if self.task=="relative":
                target = self.assist.update(x,prediction)
                if target is not None:
                    q[:3] = target
                self.pose += "   "+self.assist.status
        elif self.task == "pinch" or self.task in H_MODES:
            target = self.pinch.command(x)
            if target is not None:
                q[:3] = target
            q[3:6] = p.curls(x)[1:]*65.
            self.pose = self.pinch.status
        else:
            curls = p.curls(x)
            opp = np.clip((p.open[2]-x[2])/60.,0.,1.)
            bend = np.clip((p.open[0]-x[0])/55.,0.,1.)
            if self.task=="cap":
                # Task-specific grip synergy and a substitute for the missing wrist channel.
                # Bending the little finger while gripping advances the external rotary stage.
                self.grip = np.clip((.65*opp + .55*curls[0] + .25*curls[1] - .15)/.66,0.,1.)
                q[:3] = [80.,17.+11.*self.grip,43.+10.*self.grip]
                q[3:6] = 28.*curls[1:]
                if not self.lock:
                    if self.grip>.6:
                        rate = 85.*np.clip((curls[3]-.13)/.5,0.,1.)
                        q[6] = min(105.,self.cmd[6]+rate*.005)
                    elif self.grip>.18:
                        q[6] = self.cmd[6]
            else:
                q[:2] = [80.*opp,65.*bend]
                q[2:6] = curls*64.
        self.cmd += np.clip(q-self.cmd,-.7,.7)
        self.d.ctrl[:] = np.deg2rad(self.cmd)
        mj.mj_step(self.m,self.d,nstep=self.substeps)
        self.steps+=1
        if not np.isfinite(self.d.qpos).all() or abs(self.d.time-.005*self.steps)>1e-6:
            raise RuntimeError("Unstable physics")
        if self.task in HAND_ONLY:
            return
        self.contacts.fill(0.)
        for j,c in enumerate(self.d.contact):
            self.max_penetration = max(self.max_penetration,-c.dist*1000)
            if self.obj not in c.geom:
                continue
            name=self.m.geom(int(sum(c.geom)-self.obj)).name
            if self.task=="pen" and name in ("bench","plinth") and self.drop is None:
                self.drop=round(self.d.time,3)
            if self.drop is not None:
                continue
            for i,finger in enumerate(("Thumb","Index","Middle","Ring","Little")):
                if name.startswith(finger):
                    force=np.empty(6)
                    mj.mj_contactForce(self.m,self.d,j,force)
                    self.contacts[i]+=max(0.,force[0])
        self.hits += (self.contacts>.01)*.005
        self.tip_mask = sum(1<<i for i,v in enumerate(self.contacts) if v>.01)
        if self.tip_mask & 3 == 3:
            self.bilateral+=1
        if self.task=="cap":
            self.angle=float(np.rad2deg(self.d.joint("twist").qpos[0]))
            residual=self.d.joint("rise").qpos[0]*1000-self.angle*3./360.
            self.max_pitch_error = max(self.max_pitch_error,abs(residual))
            self.peak=max(self.peak,abs(self.angle))
        elif self.drop is None:
            self.directions.append(self.d.body("part").xmat.reshape(3,3)[:,0].copy())
            if self.passed < len(self.transfer):
                # Require 50 ms of support by each next adjacent pair.
                current = self.transfer[self.passed]
                others = self.tip_mask & ~current
                self.streak = self.streak+1 if (self.tip_mask & current)==current and not others else 0
                if self.streak >= 10:
                    self.passed += 1
                    self.streak = 0

    def result(self):
        data=dict(finger_contact_seconds=np.round(self.hits,3).tolist(),
                  max_penetration_mm=round(float(self.max_penetration),4),
                  bilateral_seconds=round(self.bilateral*.005,3))
        if self.task=="cap":
            data.update(wrist="locked" if self.lock else "little-finger proxy",
                        max_pitch_error_mm=round(float(self.max_pitch_error),4),
                        final_deg=round(self.angle,3),peak_deg=round(self.peak,3),
                        rise_mm=round(float(self.d.joint("rise").qpos[0]*1000),3))
        else:
            deviation = 0. if not self.directions else np.rad2deg(np.arccos(
                np.clip(np.asarray(self.directions)@self.directions[0],-1.,1.))).max()
            data.update(drop_s=self.drop,max_axis_deviation_deg=round(float(deviation),2),
                        contacted_all_five=bool(min(self.hits)>=.05),
                        ordered_pairs=self.passed, ordered_round_trip=self.passed==len(self.transfer))
        return data


def set_camera(cam,task):
    if task in HAND_ONLY:
        camera(cam,"gap",close=True)
    else:
        framing(cam,task)


def check_holds(folder, profile, task):
    """Score the simulated contact after replaying a continuous B without step resets."""
    meta=json.loads((folder/"session.json").read_text())
    if not meta["complete"] or meta["group"]!="B" or meta["role"]!=profile.role:
        raise ValueError("Expected complete test B from this glove")
    rows=read_rows(folder/"glove.csv")
    t=np.array([int(r["us"]) for r in rows])
    if len(t)<2 or min(np.diff(t))<=0 or max(np.diff(t))>200000 or any(r["role"]!=profile.role for r in rows):
        raise ValueError("Mixed roles or invalid timing in test")
    x=np.array([[float(r[f"r{j}"]) for j in range(24)] for r in rows])
    events=read_rows(folder/"events.csv")
    m=model_for(task)
    s=Trial(m,task,profile)
    tips=[m.geom(name).id for name in ("Thumb_L3_mesh","Index_Finger_L2_mesh")]
    results=[]
    tick=int(t[0])
    for ev in events:
        samples=[]
        while tick<min(int(ev["end"]),t[-1]):
            j=int(np.searchsorted(t,tick,side="right"))-1
            s.step(x[j])
            if 250000<int(ev["end"])-tick<1750000:
                gap=mj.mj_geomDistance(m,s.d,*tips,.5,None)
                force=0.
                for k,c in enumerate(s.d.contact):
                    if set(c.geom)==set(tips):
                        f=np.empty(6)
                        mj.mj_contactForce(m,s.d,k,f)
                        force+=max(0.,f[0])
                samples.append([1000*gap,force>.01,*s.cmd[:3]])
            tick+=5000
        if len(samples)<290:
            raise ValueError("Incomplete test interval")
        a=np.asarray(samples)
        row=dict(step=ev["step"],prompt=ev["label"],med_gap_mm=round(float(np.median(a[:,0])),3),
                 contact_fraction=round(float(np.mean(a[:,1])),3),med_commands=np.round(np.median(a[:,2:],axis=0),2).tolist())
        results.append(row)
    (folder/(task+"-control.json")).write_text(json.dumps(results,indent=2))
    return results


def replay(m,task,profile,folder,repeat,lock=False,preview=False):
    from contextlib import nullcontext
    from PIL import Image
    role,t,x = trial(folder,task,repeat)
    if role!=profile.role:
        raise ValueError("Wrong glove role")
    s=Trial(m,task,profile,lock)
    stem=task+str(repeat)+("_locked" if lock else "")
    out=DIR/folder.name
    out.mkdir(exist_ok=True)
    frames=[]
    cam=mj.MjvCamera()
    mj.mjv_defaultCamera(cam)
    set_camera(cam,task)
    with (out/(stem+".csv")).open("w",newline="") as file, (
        mj.Renderer(m,height=336,width=480) if preview else nullcontext()) as renderer:
        writer=csv.writer(file)
        writer.writerow(["s","input_s","pose","grip","contacts_mask","cap_deg"]+
                        [m.actuator(i).name+"_deg" for i in range(7)]+[f"qpos_{i}" for i in range(m.nq)])
        for k in range(int(t[-1]/.005)):
            i=max(0,int(np.searchsorted(t,k*.005,side="right"))-1)
            s.step(x[i])
            if k%4==0:
                writer.writerow([round(s.d.time,3),round(t[i],6),s.pose,round(float(s.grip),3),s.tip_mask,
                                 round(s.angle,3),*s.cmd.round(3),*s.d.qpos.round(6)])
            if renderer and k%20==0:
                renderer.update_scene(s.d,camera=cam)
                frames.append(Image.fromarray(renderer.render()).quantize(colors=96))
        if frames:
            frames[0].save(out/(stem+".gif"), save_all=True,append_images=frames[1:],duration=100,loop=0)
    return s.result()


def live(m,task,profile,lock):
    import mujoco.viewer
    from wa100_monitor import CurrentPanel
    keys=deque()
    history=deque(maxlen=256)
    def key(k):
        if k in (82,72,84):
            keys.append(chr(k))
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1",5555))
        sock.setblocking(False)
        display=mj.MjData(m)
        state=Trial(m,task,profile,lock)
        sender=None
        last=-1.
        tick=time.monotonic()
        panel=CurrentPanel(m,forward=key)
        with mujoco.viewer.launch_passive(m,display,key_callback=panel.key,show_left_ui=False,show_right_ui=False) as win, panel:
            set_camera(win.cam,task)
            while win.is_running():
                while keys:
                    button=keys.popleft()
                    if button=="R":
                        state=Trial(m,task,profile,lock)
                        history.clear()
                        sender=None
                        last=-1.
                    elif task == "pinch" or task in H_MODES:
                        now=time.monotonic()
                        lookback = .75 if task in H_MODES else .55
                        recent=[(t,row) for t,row in history if now-t<lookback]
                        samples=[row for t,row in recent]
                        if not recent or now-last>.1 or last-recent[0][0]<.40:
                            samples=[]
                        state.pinch.calibrate(button,samples)
                for _ in range(128):
                    try:
                        packet,addr=sock.recvfrom(65535)
                    except BlockingIOError:
                        break
                    if sender and addr!=sender:
                        continue
                    for role,data in parse_packet(packet):
                        if role!=profile.role or not all(f"r{k}" in data for k in range(24)):
                            continue
                        candidate=np.array([data[f"r{k}"] for k in range(24)])
                        if np.isfinite(candidate).all() and np.max(abs(candidate))<=360:
                            x=candidate
                            last=time.monotonic()
                            history.append((last,x))
                            sender=addr
                now=time.monotonic()
                online=now-last<.20
                if online:
                    tick=max(tick,now-.05)
                    while tick+.005<=now:
                        state.step(x)
                        tick+=.005
                else:
                    if history:
                        state.assist=RelativeAssist(profile.axis)
                        if state.temporal is not None:
                            state.temporal.reset()
                        if state.opposition is not None:
                            state.opposition.reset()
                        if task in H_MODES:
                            state.pinch.reset()
                        state.last=None
                    history.clear()
                    tick=now
                with win.lock():
                    display.qpos[:]=state.d.qpos
                    display.qvel[:]=state.d.qvel
                    display.ctrl[:]=state.d.ctrl
                    display.time=state.d.time
                    mj.mj_forward(m,display)
                status=state.pose if online else "NO UDP / frozen"
                detail = "R to reset"
                if task=="cap":
                    detail = ("locked" if lock else "little finger -> wrist")+f"   cap {state.angle:.1f} deg"
                elif task=="pen":
                    detail = f"Pairs {state.passed}/7" + ("   DROPPED / R to reset" if state.drop else "")
                text=f"WA100 / {task} / {status}\n{detail}"
                if task not in HAND_ONLY:
                    text+=f"\nContacts L R M I T   {state.tip_mask:05b}"
                win.set_texts((None,None,text,None))
                panel.update(win,state.d,available=online,status="手套跟随" if online else "等待手套")
                win.sync()
                time.sleep(.008)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live",choices=[*HAND_ONLY,"cap","pen"])
    mode.add_argument("--replay",type=Path)
    mode.add_argument("--check-holds",type=Path,help="Replay B in free and relative modes without images")
    mode.add_argument("--download",action="store_true")
    cli.add_argument("--preview",action="store_true")
    cli.add_argument("--lock",action="store_true")
    cli.add_argument("--profile",type=Path,default=ROOT/"glove-only.json")
    args=cli.parse_args()
    if args.download:
        fetch_models()
    else:
        predictor=GloveOnly.load(args.profile)
        if args.live:
            live(model_for(args.live),args.live,predictor,args.lock)
        elif args.check_holds:
            for task in ("free","relative"):
                for row in check_holds(args.check_holds,predictor,task):
                    if row["prompt"] in ("hover","touch"):
                        print(task,row)
        else:
            result={}
            for task in ("cap","pen"):
                m=build(task)
                for repeat in (1,2):
                    for lock in ([False,True] if task=="cap" else [False]):
                        row=replay(m,task,predictor,args.replay,repeat,lock,args.preview and not lock)
                        result[f"{task}{repeat}"+("_locked" if lock else "")]=row
                        print(task,repeat,row)
            (DIR/args.replay.name/"report.json").write_text(json.dumps(result,indent=2))
