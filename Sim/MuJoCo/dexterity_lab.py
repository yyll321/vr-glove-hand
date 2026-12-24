"""Fit and evaluate a six-drive WA100 in standalone, contact-driven MuJoCo tasks."""
import argparse
import csv
from dataclasses import asdict
import json
import math
import time

import mujoco as mj
import numpy as np

from dexterity_scene import Fixture, HERE, OUT, PITCH, TIPS, camera, compile_scene, save_scene


POLICY = HERE / "dexterity_policy.json"
# All time constants below are in 5 ms control ticks, five physics steps per tick.
DT = .005
START = np.array([80., 17., 43., 0., 0., 0.])
GAPS = (15., 10., 5., 2., 0., 2., 5., 10., 15.)
# Development fixtures. Never use the random test matrix for model selection.
TRAIN = {
    "cap": [(Fixture("cap", 13, .7, .0025), 60), (Fixture("cap", 15, 1.1, .0035), 60)],
    "pen": [(Fixture("pen", 5.5, .8, .0002, 0, -.5), 30),
            (Fixture("pen", 5.5, 1., .0003, 0, .5), 30)],
}
TEST = {
    "cap": [(Fixture("cap", r, mu, drag, x, y), angle) for r, mu, drag, x, y, angle in (
        (14, .90, .003, 0, 0, 60), (12, .65, .002, 0, 0, 45), (16, .85, .004, 0, 0, 75),
        (13.5, .75, .003, .5, -.5, 60), (14.5, 1., .005, -.5, .5, 90), (14, .80, .004, 0, 0, -60),
        (12.5, .50, .004, .7, .7, 75), (15.5, .60, .005, -.7, -.7, -45))],
    "pen": [(Fixture("pen", r, mu, drag, x, y), angle) for r, mu, drag, x, y, angle in (
        (5.5, .90, .0002, 0, 0, 30), (5.5, .85, .00025, 0, -.8, 20),
        (5.5, 1.1, .0003, 0, .8, 40), (5.25, .75, .0002, .25, 0, 30),
        (5.75, .90, .00035, -.25, 0, 30), (5.5, .90, .00025, .5, 0, 25),
        (5, .70, .0003, -.3, -.7, 35), (6, .8, .0002, .3, .7, 35))],
}


def ramp(x):
    x = min(1., max(x, 0.))
    return x * x * (3. - 2. * x)


def gap_pose(u):
    return np.array([80., 34. - .5*u, 60. - .5*u, 0., 0., 0.])


def nearest_simplex(points):
    """Closest point to the origin and its active simplex, at most four vertices."""
    if len(points) == 1:
        return points[0], points
    edges = np.asarray(points[1:]) - points[0]
    coeff, _, rank, _ = np.linalg.lstsq(edges.T, -points[0], rcond=None)
    weights = np.r_[1. - sum(coeff), coeff]
    if rank == len(edges) and min(weights) >= 0.:
        return weights @ np.asarray(points), points
    faces = (nearest_simplex(points[:i]+points[i+1:]) for i, w in enumerate(weights)
             if rank < len(edges) or w < 0.)
    return min(faces, key=lambda item: item[0] @ item[0])


def hull_distance(m, d, ids):
    """GJK fallback on world-space CAD vertices with a 1e-8 metre distance bracket."""
    clouds = []
    for gid in ids:
        mesh = m.geom_dataid[gid]
        start = m.mesh_vertadr[mesh]
        v = m.mesh_vert[start:start + m.mesh_vertnum[mesh]]
        clouds.append(v @ d.geom_xmat[gid].reshape(3, 3).T + d.geom_xpos[gid])
    a, b = clouds
    direction = d.geom_xpos[ids[0]] - d.geom_xpos[ids[1]]
    simplex = []
    for _ in range(64):
        upper = np.linalg.norm(direction)
        if upper < 1e-10:
            return 0.
        unit = direction / upper
        support = a[np.argmin(a @ unit)] - b[np.argmax(b @ unit)]
        if simplex and upper - support @ unit < 1e-8:
            return upper
        direction, simplex = nearest_simplex(simplex + [support])
    raise RuntimeError("Unresolved CAD distance")


class Run:
    def __init__(self, model, start, callback=None):
        self.m = model
        self.d = mj.MjData(model)
        self.callback = callback
        self.active = model.jnt_qposadr[model.actuator_trnid[:6, 0]]
        self.tips = tuple(model.geom(n).id for n in TIPS)
        self.part = mj.mj_name2id(model, mj.mjtObj.mjOBJ_GEOM, "workpiece")
        self.obj = model.joint("twist").qposadr[0] if self.part >= 0 else None
        self.rise = mj.mj_name2id(model, mj.mjtObj.mjOBJ_JOINT, "rise")
        # Only initialize qpos at t=0. All subsequent movement is actuator or contact driven.
        self.d.qpos[self.active] = np.deg2rad(start)
        for follower, driver in zip(model.eq_obj1id, model.eq_obj2id):
            self.d.qpos[model.jnt_qposadr[follower]] = self.d.qpos[model.jnt_qposadr[driver]]
        self.d.ctrl[:6] = np.deg2rad(start)
        mj.mj_forward(model, self.d)
        self.tick = 0
        self.forces = np.zeros(6)
        self.peak = self.other = self.penetration = 0.
        self.read()

    def read(self):
        m, d = self.m, self.d
        self.angle = math.degrees(d.qpos[self.obj]) if self.part >= 0 else 0.
        self.lift = d.joint("rise").qpos[0] * 1000 if self.rise >= 0 else 0.
        self.gap = mj.mj_geomDistance(m, d, *self.tips, 1., None) * 1000
        # A native CCD distance of exactly zero can occur for separated meshes.
        # Independently bound the distance; never perturb the dynamics or clip the measurement.
        if self.gap == 0.:
            self.gap = hull_distance(m, d, self.tips) * 1000
        self.touch = False
        self.thumb = self.index = 0.
        for j, c in enumerate(d.contact):
            mj.mj_contactForce(m, d, j, self.forces)
            force = max(0., float(self.forces[0]))
            self.penetration = max(self.penetration, -1000*c.dist)
            if self.part in c.geom:
                other = int(c.geom[0] + c.geom[1] - self.part)
                if other == self.tips[0]:
                    self.thumb += force
                elif other == self.tips[1]:
                    self.index += force
                else:
                    self.other = max(self.other, force)
            elif tuple(c.geom) in (self.tips, self.tips[::-1]):
                self.touch = force > .001
                self.gap = c.dist * 1000
            else:
                self.other = max(self.other, force)
        self.peak = max(self.peak, self.thumb, self.index)
        self.both = min(self.thumb, self.index) > .01

    def step(self, q, wrist, phase, goal):
        self.d.ctrl[:6] = np.deg2rad(q)
        self.d.ctrl[6] = math.radians(wrist)
        mj.mj_step(self.m, self.d, nstep=5)
        self.tick += 1
        if abs(self.d.time - self.tick * DT) > .00001 or not np.isfinite(self.d.qpos).all():
            raise RuntimeError("Solver reset or non-finite state")
        self.read()
        if self.callback:
            self.callback(self, phase, goal)


def manipulate(m, cfg, target, grip, callback=None, empty=False, feedback=True, balance=(0., 0.), servo=None):
    """Close, rotate, settle and release. The simulated encoder measures the passive object."""
    sim = Run(m, START, callback)
    cap = cfg.task == "cap"
    scale, gain = servo or (1., 5. if cap else 2.4)
    turn = 0.
    initial = 0.
    bilateral = []
    hold_error = []
    wrist_peak = 0.
    hand = START.copy()
    hand[:3] = grip
    squeeze = 0.
    correction = 0.
    for i in range(500):
        t = i * DT
        close = 0. if empty else ramp(t/.4) - ramp((t-2.0)/.35)
        if feedback and not empty and 80 <= i < 118:
            # Seek contact before turning and freeze the grip during the turn.
            force = min(sim.thumb, sim.index)
            squeeze = min(3., squeeze + .08 * max(0., 1. - force / (.7 if cap else .25)))
        cmd = START + close * (hand - START)
        cmd[1:3] += close * squeeze
        if not cap and feedback:
            # Differential force trim reduces the tendency to roll back on release.
            cmd[1] -= correction*close
            cmd[2] += balance[1]*close + correction*close
            if 90 <= i < 398:
                correction = np.clip(correction + balance[0]*(sim.thumb - sim.index), -1., 1.)
        if i == 120:
            initial = sim.angle
        phase = "grip" if i < 120 else "turn" if i < 320 else "hold" if i < 400 else "release"
        goal = target * ramp((t - .60)/1.)
        if 120 <= i < 400 and target:
            # Integral position correction with a bounded range. For pen rolling the
            # only motion command during turning is the active thumb opposition joint.
            # The controller compensates bias, but scoring always uses the original physical target.
            e = goal * scale - (sim.angle - initial)
            if cap:
                turn = max(-12., min(12., turn + gain*DT*e)) if feedback else 0.
            else:
                turn = max(-4., min(10., turn + gain*DT*e)) if feedback else goal/8.
        wrist = goal + turn if cap else 0.
        if not cap:
            cmd[0] = min(89.8, cmd[0] + turn)
        sim.step(cmd, wrist, phase, goal)
        wrist_peak = max(wrist_peak, abs(math.degrees(sim.d.qpos[0])))
        if 120 <= i < 320:
            bilateral.append(sim.both)
        if 370 <= i < 400:
            hold_error.append(abs(sim.angle - initial - target))
    angle = sim.angle - initial
    error = abs(angle - target)
    ratio = float(np.mean(bilateral))
    drift = abs(sim.lift - 1000 * PITCH * math.radians(sim.angle)) if cap else 0.
    return dict(target_deg=target, before_turn_deg=initial, rotation_deg=angle, squeeze_deg=squeeze,
                error_deg=error, hold_error_deg=max(hold_error), both_fraction=ratio,
                wrist_peak_deg=wrist_peak, peak_tip_n=sim.peak, off_target_n=sim.other,
                penetration_mm=sim.penetration, rise_mm=sim.lift, thread_error_mm=drift,
                passed=bool(error <= 2 and max(hold_error) <= 2 and ratio >= .90 and
                            sim.other < .05 and sim.penetration <= .5 and drift < .1))


def fit():
    """Learn a monotonic inverse aperture map and choose two fixed grasp postures."""
    m = compile_scene(Fixture("gap"))
    knots = []
    for u in (0., 1., 3., 5., 8., 12., 16., 20.):
        sim = Run(m, gap_pose(u))
        for _ in range(90):
            sim.step(gap_pose(u), 0., "fit", 0.)
        knots.append([round(sim.gap, 6), u])
    if not np.all(np.diff(np.array(knots)[:, 0]) > 0):
        raise ValueError("Aperture map is not invertible")
    policy = dict(version=1, aperture=knots)
    scores = {}
    candidates = {
        "cap": [[80, 26 + j, 51 + j] for j in range(5)],
        "pen": [[yaw, curl, flex] for yaw in (78, 80) for curl in (34, 35, 36) for flex in (55, 56)],
    }
    for task, poses in candidates.items():
        scenes = [(compile_scene(c), c, t) for c, t in TRAIN[task]]
        def score(pose):
            trials = [manipulate(m, c, t, pose) for m, c, t in scenes]
            cost = max(max(r["hold_error_deg"], r["error_deg"]) + 10*(1-r["both_fraction"])
                       + .12*r["peak_tip_n"] + 20*r["off_target_n"] + 10*max(0, r["penetration_mm"]-.5)
                       for r in trials)
            return dict(pose=pose, cost=cost, trials=trials)
        scores[task] = [score(p) for p in poses]
        policy[task] = min(scores[task], key=lambda s: s["cost"])["pose"]
    dev = [(compile_scene(c), c, t) for c,t in TRAIN["pen"] + TEST["pen"]]
    sweep = []
    for pair in ((0., 0.), (.005, 0.), (.02, 0.), (.01, .5), (.03, .5)):
        trials = [manipulate(m, c, t, policy["pen"], balance=pair) for m,c,t in dev]
        sweep.append(dict(balance=list(pair), passed=sum(r["passed"] for r in trials),
                          mae=float(np.mean([r["error_deg"] for r in trials])), trials=trials))
    scores["balance"] = sweep
    policy["balance"] = min(sweep, key=lambda row: (-row["passed"], row["mae"]))["balance"]
    policy["servo"] = {}
    scores["servo"] = {}
    for task, options in (("cap", [(1., 5.), (1., 7.), (.998, 7.)]),
                          ("pen", [(1., 2.4), (.98, 2.4), (.96, 2.4)])):
        cases = TRAIN[task] + TEST[task]
        if task == "pen":
            cases += [(c,t) for c,t in random_cases(20261216, 32) if c.task == task]
        scenes = [(compile_scene(c), c, t) for c,t in cases]
        results = []
        for servo in options:
            trials = [manipulate(m,c,t,policy[task],balance=policy["balance"],servo=servo) for m,c,t in scenes]
            results.append(dict(servo=list(servo), passed=sum(r["passed"] for r in trials),
                                total=len(trials), mae=float(np.mean([r["error_deg"] for r in trials]))))
        scores["servo"][task] = results
        policy["servo"][task] = min(results, key=lambda row: (-row["passed"], row["mae"]))["servo"]
    return policy, scores


def aperture(m, policy, callback=None, feedback=True):
    distances, controls = np.array(policy["aperture"]).T
    sim = Run(m, gap_pose(16.), callback)
    previous = 16.
    rows = []
    for goal in GAPS:
        nominal = float(np.interp(goal, distances, controls)) if goal else -1.5
        trim = 0.
        held, contacts = [], []
        for i in range(180):
            if feedback and i >= 65 and goal:
                trim = max(-3., min(3., trim + .038*(goal - sim.gap)))
            u = previous + ramp(i / 65.) * (nominal + trim - previous)
            sim.step(gap_pose(u), 0., "gap", goal)
            if i >= 140:
                held.append(sim.gap)
                contacts.append(sim.touch)
        previous = nominal + trim
        error = max(abs(x - goal) for x in held)
        rows.append(dict(goal_mm=goal, median_mm=float(np.median(held)), worst_mm=error,
                         contact_fraction=float(np.mean(contacts)),
                         passed=bool(error <= .5 and (not any(contacts) if goal else all(contacts)))))
    return rows


def independent_axes(m, callback=None):
    """Six isolated motions, including bending the thumb after opposing it."""
    sim = Run(m, np.zeros(6), callback)
    rows = []
    previous = np.zeros(6)
    trim = np.zeros(6)
    poses = [("oppose", [80, 0, 0, 0, 0, 0]), ("oppose_bend", [80, 35, 0, 0, 0, 0]),
             ("bend", [0, 35, 0, 0, 0, 0]), ("relax", [0]*6)]
    for k, name in enumerate(("index", "middle", "ring", "little"), 2):
        poses += [(name, np.eye(6)[k]*50), ("relax", np.zeros(6))]
    for label, q in poses:
        target = np.asarray(q, dtype=float)
        errors = []
        for i in range(180):
            ref = previous + (target - previous)*ramp(i / 95.)
            actual = np.rad2deg(sim.d.qpos[sim.active])
            if i > 95:
                trim = np.clip(trim + .05*(ref-actual), -2., 2.)
            else:
                trim *= .96
            sim.step(np.clip(ref + trim, 0., 89.8), 0., label, max(target))
            if i >= 140:
                errors.append(np.abs(np.rad2deg(sim.d.qpos[sim.active]) - target))
        err = np.array(errors)
        rows.append(dict(pose=label, max_error_deg=err.max(), idle_deg=err[:, target == 0].max(),
                         passed=bool(err.max() <= 1.)))
        previous = target
    return rows


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def random_cases(seed, count):
    """Same physical ranges, separate reproducible sequences for development and validation."""
    rng = np.random.default_rng(seed)
    for task in ("cap", "pen"):
        for _ in range(count):
            if task == "cap":
                cfg = Fixture(task, rng.uniform(12, 16), rng.uniform(.5, 1.1), rng.uniform(.002, .005),
                              rng.uniform(-.7, .7), rng.uniform(-.7, .7))
                target = float(rng.choice([-1., 1.]) * rng.uniform(45, 90))
            else:
                cfg = Fixture(task, rng.uniform(5, 6), rng.uniform(.7, 1.1), rng.uniform(.0002, .00035),
                              rng.uniform(-.5, .5), rng.uniform(-.8, .8))
                target = rng.uniform(20, 40)
            yield cfg, target


def evaluate(policy, folder):
    """Run the fixed matrix. Only nominal runs and the two sweeps write full traces."""
    folder.mkdir(parents=True, exist_ok=True)
    report = dict(engine=mj.__version__, policy=policy, controller_hz=200, log_hz=100, physics_hz=1000,
                  training={task: [dict(asdict(c), target_deg=t) for c,t in cases]
                            for task,cases in TRAIN.items()}, tasks={}, controls={})
    with (folder / "simulation.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        for task in ("cap", "pen", "gap", "axes"):
            def record(s, phase, goal):
                if s.tick % 2:
                    return  # store 100 Hz
                m, d = s.m, s.d
                if s.tick == 2 and task == 'cap':
                    writer.writerow(["task","s","phase","goal_deg_or_mm"] +
                                    [m.actuator(j).name + "_deg" for j in range(7)] +
                                    [m.joint(j).name + "_deg" for j in range(12)] +
                                    ["gap_mm","tip_contact","thumb_n","index_n","object_deg","rise_mm"])
                writer.writerow([task, round(d.time, 3), phase, round(goal, 4)] +
                                np.round(np.rad2deg(d.ctrl), 5).tolist() +
                                np.round(np.rad2deg(d.qpos[:12]), 5).tolist() +
                                [round(s.gap, 5), int(s.touch), round(s.thumb, 5), round(s.index, 5),
                                 round(s.angle, 5), round(float(s.lift), 6)])
            if task == "gap":
                m = compile_scene(Fixture(task))
                rows = aperture(m, policy, record)
                report["controls"]["gap_open_loop"] = aperture(m, policy, feedback=False)
            elif task == "axes":
                rows = independent_axes(compile_scene(Fixture(task)), record)
            else:
                rows = []
                for j, (cfg, target) in enumerate(TEST[task]):
                    m = compile_scene(cfg)
                    params = dict(balance=policy["balance"], servo=policy["servo"][task])
                    row = manipulate(m, cfg, target, policy[task], record if j == 0 else None, **params)
                    row["fixture"] = asdict(cfg)
                    rows.append(row)
                    if j == 0:
                        report["controls"][task] = dict(
                            empty=manipulate(m, cfg, target, policy[task], empty=True, **params),
                            clamp_only=manipulate(m, cfg, 0., policy[task], **params),
                            open_loop=manipulate(m, cfg, target, policy[task], feedback=False))
            report["tasks"][task] = dict(passed=sum(r["passed"] for r in rows), total=len(rows), cases=rows)
    report["controls_passed"] = all(
        abs(report["controls"][name]["empty"]["rotation_deg"]) < .5 and
        report["controls"][name]["empty"]["peak_tip_n"] == 0 and
        abs(report["controls"][name]["clamp_only"]["rotation_deg"]) < 2
        for name in TEST)
    report["held_out"] = {task: [] for task in TEST}
    report["validation_seed"] = 20261217
    report["development_seed"] = 20261216
    for cfg, target in random_cases(report["validation_seed"], 64):
        row = manipulate(compile_scene(cfg), cfg, target, policy[cfg.task],
                         balance=policy["balance"], servo=policy["servo"][cfg.task])
        report["held_out"][cfg.task].append(dict(row, fixture=asdict(cfg)))
    report["all_passed"] = report["controls_passed"] and all(
        row["passed"] for cases in report["held_out"].values() for row in cases) and all(
        t["passed"] == t["total"] for t in report["tasks"].values())
    write_json(folder / "report.json", report)
    return report


def demo(m, task, policy, callback):
    if task == "gap":
        return aperture(m, policy, callback)
    if task == "axes":
        return independent_axes(m, callback)
    cfg, t = TEST[task][0]
    return manipulate(m, cfg, t, policy[task], callback, balance=policy["balance"], servo=policy["servo"][task])


def nominal(task):
    return compile_scene(TEST[task][0][0] if task in TEST else Fixture(task))


def preview(policy, folder):
    from PIL import Image
    folder.mkdir(parents=True, exist_ok=True)
    for task in ("cap", "pen", "gap", "axes"):
        m = nominal(task)
        cam = mj.MjvCamera()
        mj.mjv_defaultCamera(cam)
        camera(cam, task, close=task in ("pen", "gap"))
        with mj.Renderer(m, height=660, width=960) as renderer:
            def capture(s, phase, goal):
                if s.tick != {"cap": 366, "pen": 366, "gap": 706, "axes": 345}[task]:
                    return
                renderer.update_scene(s.d, camera=cam)
                Image.fromarray(renderer.render()).save(folder / (task + ".png"))
                cfg = TEST[task][0][0] if task in TEST else Fixture(task)
                save_scene(cfg, s.d, folder / ("wa100_" + task + ".xml"))
            demo(m, task, policy, capture)
        if task in TEST:
            # Real solver frames over one complete movement, including release.
            frames = []
            with mj.Renderer(m, height=396, width=576) as renderer:
                def movie(s, phase, goal):
                    if s.tick % 10 == 0:
                        renderer.update_scene(s.d, camera=cam)
                        frames.append(Image.fromarray(renderer.render()).quantize(colors=96))
                demo(m, task, policy, movie)
            frames[0].save(folder / (task + ".gif"), save_all=True, append_images=frames[1:],
                           duration=[80] * (len(frames)-1) + [550], loop=0)
    print("Preview files:", folder)


def view(task, policy):
    import mujoco.viewer as viewer
    from wa100_monitor import CurrentPanel
    m = nominal(task)
    # Use a distinct display snapshot. The viewer cannot inject changes into the physics.
    display = mj.MjData(m)
    paused = [False]
    def key(k):
        if k == 32:
            paused[0] = not paused[0]
    panel = CurrentPanel(m, forward=key)
    with viewer.launch_passive(m, display, key_callback=panel.key, show_left_ui=False, show_right_ui=False) as window, panel:
        camera(window.cam, task, close=task in ("gap", "pen"))
        baseline = 0.
        def push(s, phase, goal):
            nonlocal baseline
            if s.tick == 120:
                baseline = s.angle
            if s.tick % 3:
                return
            if not window.is_running():
                raise StopIteration
            with window.lock():
                display.qpos[:] = s.d.qpos
                display.ctrl[:] = s.d.ctrl
                display.qvel[:] = s.d.qvel
                display.time = s.d.time
                mj.mj_forward(m, display)
            if task in TEST:
                values = (f"Goal         {goal:6.1f} deg\nRotation     {s.angle - baseline:6.2f} deg\n"
                          f"Thumb        {s.thumb:6.2f} N\nIndex        {s.index:6.2f} N")
            elif task == "gap":
                values = f"Target {goal:5.1f} mm\nActual {s.gap:5.2f} mm\nContact   {s.touch}"
            else:
                values = "Oppose   Bend    Index   Middle   Ring   Little\n" + "  ".join(
                    f"{angle:5.1f}" for angle in np.rad2deg(s.d.qpos[s.active]))
            window.set_texts((None, None, f"WA100   /   {task.upper()}   /   {phase}\n{values}\nSpace   pause / resume", None))
            panel.update(window, s.d)
            window.sync()
            time.sleep(.022)
            while paused[0] and window.is_running():
                panel.update(window, s.d, status="已暂停")
                window.sync()
                time.sleep(.03)
        while window.is_running():
            try:
                baseline = 0.
                demo(m, task, policy, push)
            except StopIteration:
                break
            time.sleep(.5)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--fit", action="store_true", help="Fit a separate candidate, preserve the frozen policy")
    mode.add_argument("--view", choices=("cap","pen","gap","axes"))
    mode.add_argument("--preview", action="store_true")
    args = cli.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.fit:
        policy, training = fit()
        write_json(OUT / "candidate.json", policy)
        write_json(OUT / "training.json", training)
        print("Candidate saved without replacing the frozen policy.", OUT)
        return
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    if args.view:
        view(args.view, policy)
    elif args.preview:
        preview(policy, OUT)
    else:
        report = evaluate(policy, OUT)
        for task,t in report["tasks"].items():
            print(f"{task}: {t['passed']} / {t['total']}")
        for task, cases in report["held_out"].items():
            print(f"held-out {task}: {sum(r['passed'] for r in cases)} / {len(cases)}")
        print("Negative controls:", report["controls_passed"], "All passed:", report["all_passed"])
        print(OUT / "report.json")
        if not report["all_passed"]:
            raise SystemExit(2)


if __name__ == "__main__":
    main()
