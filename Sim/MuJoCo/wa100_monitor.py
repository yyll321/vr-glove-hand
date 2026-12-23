"""WA100 Chinese workbench. Build a portable replay, or serve local MuJoCo pose trials."""
import argparse
import base64
from copy import copy
import csv
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import webbrowser

import mujoco as mj
import numpy as np

from dexterity_lab import POLICY, TEST, aperture, independent_axes, manipulate
from dexterity_scene import HERE, Fixture, assets, compile_scene
from poses import VENDOR_GRASP_DEG
from sim_current import DEFAULT_KT_N, LoadedHand, MotorReadout, TRIALS, RUN_SECONDS
from u1_stream import load_hand
from u2_bridge import Hand
from underwater import PADS

ROOT = HERE.parents[1]
UI = HERE / "monitor"
OUTPUT = ROOT / "Builds" / "Wa100Monitor" / "灵巧手工作台.html"
LOGS = ROOT / "Logs" / "MuJoCo"
STEP = 10  # display a frame every 10 ms, keep the original 1 ms physics step
NAMES = ("Thumb_J1", "Thumb_J2", "Index_Finger_J1", "Middle_Finger_J1", "Ring_Finger_J1", "Little_Finger_J1")
TRIAL_NAMES = ("中指空载", "中指负载 10 牛", "拇指对掌 5 牛", "中指 10 牛 · 增益 5", "中指 10 牛 · 增益 15")
PHASES = dict(grip="夹持", turn="旋转", hold="保持", release="松开", gap="调整间距",
              oppose="拇指对掌", oppose_bend="拇指屈曲", bend="拇指回转", relax="伸展",
              index="食指弯曲", middle="中指弯曲", ring="无名指弯曲", little="小指弯曲")


def pack(data):
    return base64.b64encode(data).decode("ascii")


def mesh_data(model):
    """Use the original local CAD coordinates. Omit the separate cable below the wrist."""
    parts = []
    for body in range(1, model.nbody):
        name = model.body(body).name
        stl = assets()[name + ".STL"]
        triangles = np.frombuffer(stl, offset=84, dtype=[("n", "<3f"), ("p", "<9f"), ("tag", "<u2")])
        vertices = triangles["p"].reshape(-1, 3, 3)
        if name == "base_link":
            vertices = vertices[vertices[:, :, 2].min(axis=1) > -.010]
        # Quantize to 0.01 mm before indexing. This also welds CAD seam vertices.
        points, faces = np.unique(np.rint(vertices.reshape(-1, 3) * 1e5).astype("<i2"),
                                  axis=0, return_inverse=True)
        if len(points) >= 65536:
            raise ValueError("Mesh exceeds the 16-bit index range")
        joint = int(model.body_jntadr[body])
        if joint >= 0 and (model.jnt_pos[joint].any() or abs(model.jnt_axis[joint, 2]) != 1):
            raise ValueError("Expected local Z hinge with its pivot at the link origin")
        rotation = np.empty(9)
        mj.mju_quat2Mat(rotation, model.body_quat[body])
        parts.append(dict(parent=int(model.body_parentid[body]) - 1, xyz=(model.body_pos[body]*1000).tolist(),
                          rotation=rotation.tolist(), joint=joint, axis=int(model.jnt_axis[joint, 2]) if joint >= 0 else 0,
                          points=pack(points.tobytes()), indices=pack(faces.astype("<u2").tobytes())))
    return parts


class Trace:
    """Frame columns are shared with the browser and the CSV export."""
    def __init__(self, model, title):
        self.model = model
        self.joints = model.actuator_trnid[:6, 0]
        if tuple(model.joint(int(i)).name for i in self.joints) != NAMES:
            raise ValueError("Unexpected order of WA100 drives")
        self.dofs = model.jnt_dofadr[self.joints]
        self.q = [model.joint(body.name.replace("_L", "_J")).qposadr[0]
                  for body in (model.body(i) for i in range(1, model.nbody)) if "_L" in body.name]
        if len(self.q) != 11:
            raise ValueError("Expected eleven finger joints")
        self.clip = dict(title=title, rows=[], phases=[])

    def add(self, data, phase, time, *, angles=None, current=None, wrist=0, rotation=0, rise=0,
            thumb=0, index=0, load=0, goal=0):
        if angles is None:
            angles = data.qpos[self.q]
        if current is None:
            current = np.abs(data.qfrc_actuator[self.dofs]) / DEFAULT_KT_N
        if not self.clip["phases"] or phase != self.clip["phases"][-1][1]:
            self.clip["phases"].append([len(self.clip["rows"]), phase])
        row = [time, *np.rad2deg(angles), *np.rad2deg(data.ctrl[:6]), *(np.asarray(current)*1000),
               wrist, rotation, rise, thumb, index, load, goal]
        self.clip["rows"].append(np.round(row, 5).tolist())


def load_trial(model, trial, title):
    """Replay archived A2 currents, paired only with matching MuJoCo state and time."""
    # The gain sweep modifies mjModel in-place. Keep the interactive hand at its nominal gain.
    sim = LoadedHand(copy(model))
    sim.reset(trial)
    trace = Trace(model, title)
    archived = LOGS / f"wa100-current-{trial.name}.csv"
    count = round(RUN_SECONDS / model.opt.timestep)
    rows = None
    if archived.exists():
        with archived.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if len(rows) != count:
            raise ValueError(f"{archived.name} 的记录长度与仿真不符")
    trace.clip.update(source="原始电流记录" if rows else "负载仿真", drive=sim.drive, gain=sim.trial_kp)
    for i in range(count):
        emit = i % STEP == 0 or i == count-1
        if emit:
            q = sim.data.qpos[trace.q].copy()
        sample = sim.step()
        if not emit:
            continue
        measured = sample.current_A
        if rows:
            row = rows[i]
            measured = np.array([float(row[f"I_sim_{name}_A"]) for name in NAMES])
            if (abs(float(row["time_s"]) - sample.time_s) > 1e-7 or
                    abs(float(row["actual_deg"]) - sample.actual_deg) > 1e-5 or
                    not np.allclose(measured, sample.current_A, atol=1e-6, rtol=1e-5)):
                raise ValueError(f"{archived.name} 的记录和当前模型在第 {i} 步不一致")
        phase = "施加载荷" if i < 600 and trial.force_N else "关节弯曲" if i < 3000 else "稳态保持"
        trace.add(sim.data, phase, sample.time_s, angles=q, current=measured, load=np.linalg.norm(sample.force_N))
    return trace.clip


def lab_trial(key, title):
    policy = json.loads(POLICY.read_text(encoding="utf8"))
    cfg, target = TEST[key][0] if key in ("cap", "pen") else (Fixture(key), 0)
    model = compile_scene(cfg)
    trace = Trace(model, title)

    def record(sim, phase, goal):
        if sim.tick % 2 == 0:
            trace.add(sim.d, PHASES[phase], sim.d.time, wrist=np.rad2deg(sim.d.qpos[0]), rotation=sim.angle,
                      rise=sim.lift, thumb=sim.thumb, index=sim.index, goal=goal)

    if key == "axes":
        independent_axes(model, record)
    elif key == "gap":
        aperture(model, policy, record)
    else:
        result = manipulate(model, cfg, target, policy[key], record, balance=policy["balance"],
                            servo=policy["servo"][key])
        trace.clip.update(radius=cfg.radius_mm, startAngle=result["before_turn_deg"], target=target)
    return trace.clip


def gesture(target=None):
    """Smooth, staggered flexion, or a user-drawn six-axis command from rest."""
    custom = target is not None
    if custom:
        end = np.asarray(target, dtype=float)
        if end.shape != (6,) or not np.isfinite(end).all() or np.any((end < 0) | (end > 90)):
            raise ValueError("请提供六个 0 到 90 度的目标角")
        marks = [0, 1.25, 2.5]
        values = [np.zeros(6), end, end]
        labels = ["执行手势", "保持"]
    else:
        marks = [0, 1.15, 2.2, 3.35, 4.5, 5.6, 6.8, 8]
        values = [[5, 4, 2, 3, 4, 6], [40, 20, 15, 29, 44, 61], [75, 33, 55, 13, 16, 22],
                  [45, 14, 9, 44, 61, 65], [14, 8, 5, 8, 14, 21],
                  np.array(VENDOR_GRASP_DEG)*.82, [48, 13, 38, 54, 23, 8], [5, 4, 2, 3, 4, 6]]
        labels = ["依次弯曲", "拇食指靠拢", "食指伸展", "五指张开", "协同握合", "逐指松开", "恢复初始"]
    # Each job owns its physics state. Hand applies the existing velocity and collision limits.
    hand = Hand()
    model, data = hand.model, hand.data
    trace = Trace(model, "自定义手势" if custom else "五指联动")
    motors = MotorReadout(model)
    controls = np.minimum(np.deg2rad(values), model.actuator_ctrlrange[:, 1])
    data.ctrl[:] = controls[0]
    data.qpos[:] = motors.projection @ controls[0]
    times = np.arange(round(marks[-1]*1000)+1)/1000
    seg = np.clip(np.searchsorted(marks, times, "right")-1, 0, len(labels)-1)
    u = ((times - np.asarray(marks)[seg])/np.diff(marks)[seg])[:, None]
    commands = controls[seg] + (controls[seg+1]-controls[seg]) * (u*u*(3-2*u))
    for i, command in enumerate(commands):
        if i % STEP == 0:
            q = data.qpos[trace.q].copy()
        hand.tick(command)
        if hand.guard_trips:
            trace.clip.update(stopped=True, requested=values[-1].tolist())
            trace.clip["phases"].append([len(trace.clip["rows"])-1, "碰撞前停止"])
            break
        if i % STEP == 0:
            trace.add(data, labels[seg[i]], times[i], angles=q, current=motors.currents(data)[1])
    return trace.clip


def workbook(model):
    clips = {"wave": gesture()}
    for key, title in (("gap", "指尖捏合"), ("axes", "单指轮动"), ("pen", "指间转笔"), ("cap", "旋转瓶盖")):
        clips[key] = lab_trial(key, title)
    for trial, title in zip(TRIALS, TRIAL_NAMES, strict=True):
        clips[trial.name] = load_trial(model, trial, title)
    return dict(parts=mesh_data(model), clips=clips, drives=model.actuator_trnid[:, 0].tolist(),
                pads=[[model.body(name).id-1, (np.asarray(offset)*1000).tolist()] for name, offset in PADS.values()],
                kt=DEFAULT_KT_N)


def build(model, path=OUTPUT):
    raw = json.dumps(workbook(model), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    content = (UI / "index.html").read_text(encoding="utf-8")
    for key in ("style.css", "hand.js", "plots.js", "app.js"):
        content = content.replace(f"<!-- {key} -->", (UI / key).read_text(encoding="utf-8"))
    content = content.replace("<!-- simulation -->", pack(gzip.compress(raw, compresslevel=6, mtime=0)))
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(content, encoding="utf-8")
    print(f"已生成 {path}  {path.stat().st_size:,} 字节", flush=True)


def glove_frames(port):
    """Receive only the existing local right-glove stream, while a viewer is listening."""
    from handdriver_mujoco import open_ingress
    from wearable_lab import GloveOnly, Trial, model_for, parse_packet

    try:
        profile = GloveOnly.load()
    except (OSError, KeyError, TypeError, ValueError):
        yield {"error": "未找到可用的右手套标定文件，请先完成手套训练"}
        return
    try:
        sock = open_ingress(port)
    except OSError:
        yield {"error": f"本机端口 {port} 已被占用，请先停止其他手套接收程序"}
        return
    with sock:
        state = Trial(model_for("free"), "free", profile)
        trace = Trace(state.m, "手套跟随")
        sender = sample = None
        tick = last_sent = time.monotonic()
        last = -1.
        status = "waiting"
        yield {"state": status}
        while True:
            now = time.monotonic()
            for _ in range(64):
                try:
                    packet, address = sock.recvfrom(65535)
                except (BlockingIOError, ConnectionResetError):
                    break
                if address != sender and now-last < .2:
                    continue
                for role, angles in parse_packet(packet):
                    if role != profile.role or not all(f"r{i}" in angles for i in range(24)):
                        continue
                    raw = np.array([angles[f"r{i}"] for i in range(24)])
                    if np.isfinite(raw).all() and np.max(abs(raw)) <= 360:
                        sample, sender, last = raw, address, now
            if now-last < .2:
                status = "online"
                tick = max(tick, now-.05)
                while tick+.005 <= now:
                    state.step(sample)
                    tick += .005
                    if state.steps % 2 == 0:
                        trace.add(state.d, "跟随", state.d.time)
                if now-last_sent >= .02 and trace.clip["rows"]:
                    yield {"state": status, "rows": trace.clip["rows"]}
                    trace.clip["rows"] = []
                    last_sent = now
            else:
                # Hold the last displayed sample. Never fill an input gap with zero currents.
                tick = now
                state.last = None
                trace.clip["rows"].clear()
                if status == "online" or now-last_sent >= .25:
                    status = "waiting" if sample is None else "lost"
                    yield {"state": status}
                    last_sent = now
            time.sleep(.004)


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, content, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path == "/":
            self.reply(200, OUTPUT.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/favicon.ico":
            self.reply(204, b"", "image/x-icon")
        else:
            self.send_error(404)

    def do_POST(self):
        if (self.path not in ("/gesture", "/glove") or self.headers.get("Origin") != self.server.origin or
                self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size < 512:
                raise ValueError
            target = json.loads(self.rfile.read(size))
        except (ValueError, OverflowError):
            return self.reply(400, b"{}", "application/json")
        if self.path == "/glove":
            return self.stream_glove()
        try:
            if not isinstance(target, list) or not all(type(x) in (int, float) for x in target):
                raise ValueError
            clip = gesture(target)
            body = json.dumps(clip, ensure_ascii=False, allow_nan=False).encode()
        except (TypeError, ValueError, OverflowError):
            return self.reply(400, b"{}", "application/json")
        self.reply(200, body, "application/json; charset=utf-8")

    def stream_glove(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.connection.settimeout(2)
        stream = glove_frames(self.server.glove_port)
        try:
            for value in stream:
                line = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                self.wfile.write((line+"\n").encode())
        except (ConnectionError, TimeoutError):
            pass
        finally:
            stream.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true", help="仅生成离线文件")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--glove-port", type=int, default=5555, help="本机右手套输入端口")
    args = parser.parse_args()
    if not 1 <= args.glove_port <= 65535:
        parser.error("手套端口超出范围")
    files = [*UI.glob("*"), *HERE.glob("*.py"), HERE/"wa100.xml", POLICY, *LOGS.glob("wa100-current-*.csv"),
             *(ROOT/"Assets"/"meshes").glob("*.STL")]
    if args.build or not OUTPUT.is_file() or any(p.stat().st_mtime > OUTPUT.stat().st_mtime for p in files):
        build(load_hand()[1])
    if args.build:
        return
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.glove_port = args.glove_port
        server.origin = f"http://127.0.0.1:{server.server_port}"
        print(f"灵巧手工作台已启动  {server.origin}/\n关闭此窗口可停止本地仿真服务。", flush=True)
        if not args.no_open:
            threading.Timer(.1, webbrowser.open, [server.origin + "/"]).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
