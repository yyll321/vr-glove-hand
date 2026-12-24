"""WA100 drive state shared by the native view, graphs and export."""
from collections import deque
from copy import copy
import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import mujoco as mj
import numpy as np

from poses import control_at_percent
from sim_current import LoadedHand, MotorReadout, RUN_SECONDS, TRIALS
from u2_bridge import Hand

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
LOGS = ROOT / "Logs" / "MuJoCo"
NAMES = ("Thumb_J1", "Thumb_J2", "Index_Finger_J1", "Middle_Finger_J1", "Ring_Finger_J1", "Little_Finger_J1")
LABELS = ("拇指对掌", "拇指屈曲", "食指", "中指", "无名指", "小指")
CASES = {
    "0N": "中指空载", "10N": "中指负载 10 牛", "thumb-5N": "拇指对掌 5 牛",
    "10N-kp5": "中指 10 牛 · 增益 5", "10N-kp15": "中指 10 牛 · 增益 15",
}
POSITIONS = {"open": "张开", "half": "半握", "full": "厂商抓握"}
MANUAL, GLOVE, REPLAY = range(3)
MODES = ("手动调节", "手套跟随", "电流回放")
STRIDE = 10  # 1 kHz physics, 100 Hz display history


@dataclass(frozen=True)
class Frame:
    time: float
    qpos: np.ndarray  # all 11 simulated hinges, radians in wa100.xml coordinates
    drive: np.ndarray  # six actuator setpoints at this instant, degrees
    current: np.ndarray  # six equivalent motor current magnitudes, mA
    force: float = 0.


def load_trial(model, trial):
    """Pair the original A2 currents with the state at the same step, before integration."""
    sim = LoadedHand(copy(model))
    sim.reset(trial)
    path = LOGS / f"wa100-current-{trial.name}.csv"
    count = round(RUN_SECONDS / model.opt.timestep)
    rows = None
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if len(rows) != count:
            raise ValueError("电流记录长度与仿真不符")
    frames = []
    for i in range(count):
        emit = i % STRIDE == 0 or i == count - 1
        if emit:
            q = sim.data.qpos.copy()
        sample = sim.step()
        if not emit:
            continue
        current = sample.current_A
        if rows:
            row = rows[i]
            current = np.array([float(row[f"I_sim_{name}_A"]) for name in NAMES])
            if (not np.isclose(float(row["time_s"]), sample.time_s, rtol=0, atol=1e-7)
                    or not np.isclose(float(row["actual_deg"]), sample.actual_deg, rtol=0, atol=1e-5)
                    or not np.allclose(current, sample.current_A, atol=1e-6, rtol=1e-5)):
                raise ValueError(f"电流记录第 {i} 步与仿真不符")
        frames.append(Frame(sample.time_s, q, np.rad2deg(sim.data.ctrl), current * 1000,
                            float(np.linalg.norm(sample.force_N))))
    return frames, sim.drive, "原始仿真记录" if rows else "重新仿真"


class Glove:
    """Receive only local right-glove packets. Never send device commands."""
    def __init__(self, port):
        from handdriver_mujoco import open_ingress
        from wearable_lab import GloveOnly, parse_packet

        try:
            self.profile = GloveOnly.load()
        except (OSError, KeyError, ValueError, TypeError) as err:
            raise ValueError("请先完成右手套标定") from err
        try:
            self.socket = open_ingress(port)
        except OSError as err:
            raise ValueError(f"无法打开本机端口 {port}，请检查占用") from err
        self.parse = parse_packet
        self.raw = self.filtered = self.sender = None
        self.last = -np.inf

    def poll(self, now):
        if now - self.last >= .2:
            self.filtered = None
        for _ in range(64):
            try:
                packet, address = self.socket.recvfrom(65535)
            except (BlockingIOError, ConnectionResetError):
                break
            if self.sender != address and now - self.last < .2:
                continue
            for role, angles in self.parse(packet):
                if role == self.profile.role and all(f"r{i}" in angles for i in range(24)):
                    raw = np.array([angles[f"r{i}"] for i in range(24)], dtype=float)
                    if np.isfinite(raw).all() and np.max(abs(raw)) <= 360:
                        self.raw, self.sender, self.last = raw, address, now
        return now - self.last < .2

    def command(self):
        if self.filtered is None:
            self.filtered = self.raw.copy()
        self.filtered += .12 * (self.raw - self.filtered)
        return self.profile.command(self.filtered)

    def close(self):
        self.socket.close()


class Workbench:
    def __init__(self, port=5555):
        self.hand = Hand()
        self.model = self.hand.model
        self.motors = MotorReadout(self.model)
        if self.motors.names != NAMES:
            raise ValueError("请核对六路电机的顺序")
        self.port = port
        self.glove = None
        self.mode = MANUAL
        self.live = False
        self.selected = 3
        self.trial_index = 1
        self.records = {}
        self.history = deque(maxlen=801)
        self.paused = False
        self.reset_live()

    def reset_live(self):
        hand = self.hand
        mj.mj_resetDataKeyframe(self.model, hand.data, self.model.key("open").id)
        if self.mode == MANUAL:
            # Start at rest, one quarter of the project's existing grasp range.
            hand.data.ctrl[:] = np.deg2rad(control_at_percent(25))
            hand.data.qpos[:] = self.motors.projection @ hand.data.ctrl
        hand.holding = False
        hand.guard_target = hand.guard_pair = None
        hand.steps = 0
        self.target = hand.data.ctrl.copy()
        self.history.clear()
        self.clock = 0.
        self.live = self.paused = False
        self.capture()

    def capture(self):
        data = self.hand.data
        # mj_step leaves actuator force at the previous instant. Resample at q(t).
        mj.mj_forward(self.model, data)
        self.frame = Frame(data.time, data.qpos.copy(), np.rad2deg(data.ctrl),
                           self.motors.currents(data)[1] * 1000)
        self.history.append(self.frame)

    @property
    def actual(self):
        return np.rad2deg(self.frame.qpos[self.hand.active])

    @property
    def waiting(self):
        return self.mode == GLOVE and not self.live

    @property
    def source(self):
        if self.mode == REPLAY:
            return self.records[self.trial_index][2]
        return MODES[self.mode]

    @property
    def status(self):
        if self.waiting:
            return "等待右手套" if self.glove.raw is None else "信号中断 · 已冻结"
        if self.mode == REPLAY:
            return "回放暂停" if self.paused else "正在回放"
        if self.hand.holding:
            return "接触保护 · 已停止"
        if self.paused:
            return "仿真暂停"
        return "手套在线" if self.mode == GLOVE else "仿真运行中"

    def switch(self, mode, trial_index=None):
        if mode == GLOVE and self.mode == GLOVE:
            return
        if mode == REPLAY:
            index = self.trial_index if trial_index is None else trial_index
            if index not in self.records:
                self.records[index] = load_trial(self.model, TRIALS[index])
            self.trial_index = index
            self.frames, self.selected, _ = self.records[index]
        receiver = Glove(self.port) if mode == GLOVE else None
        self.close()
        self.glove = receiver
        self.mode = mode
        if mode == REPLAY:
            self.seek(0.)
            self.paused = False
        else:
            self.reset_live()

    def set_target(self, degrees):
        if self.mode != MANUAL:
            return
        values = np.asarray(degrees, dtype=float)
        if values.shape != (6,) or not np.isfinite(values).all():
            raise ValueError("需要六个有效的目标角度")
        self.target = self.hand.clip_command(np.deg2rad(values))
        self.paused = False

    def position(self, key):
        if key not in POSITIONS:
            raise ValueError("未知手型")
        self.set_target(np.rad2deg(self.model.key(key).ctrl))

    def seek(self, seconds):
        self.clock = min(max(0., seconds), self.frames[-1].time)
        # A2 includes the final step at 4.999 s in addition to the 10 ms grid.
        self.cursor = (len(self.frames)-1 if self.clock >= self.frames[-1].time
                       else int((self.clock + 1e-9) / (STRIDE * self.model.opt.timestep)))
        self.frame = self.frames[self.cursor]
        self.paused = True

    def toggle(self):
        if self.mode == REPLAY and self.frame is self.frames[-1]:
            self.seek(0.)
        if self.mode != GLOVE:
            self.paused = not self.paused

    def advance(self, elapsed, now):
        if self.mode == GLOVE:
            online = self.glove.poll(now)
            if online and not self.live:
                self.history.clear()
                self.clock = self.hand.data.time
            self.live = online
        if self.paused or self.waiting:
            return
        if self.mode == REPLAY:
            self.seek(self.clock + elapsed)
            self.paused = self.frame is self.frames[-1]
            return
        self.clock += min(elapsed, .10)
        hand = self.hand
        while hand.steps < int(self.clock / self.model.opt.timestep):
            if self.mode == GLOVE and hand.steps % 5 == 0:
                self.target = hand.clip_command(np.deg2rad(self.glove.command()))
            hand.tick(self.target)
            if hand.steps % STRIDE == 0:
                self.capture()

    def samples(self):
        return self.frames[:self.cursor+1] if self.mode == REPLAY else list(self.history)

    def export(self, folder=LOGS / "Wa100Monitor"):
        if self.waiting and self.glove.raw is None:
            raise ValueError("尚未接收到手套数据")
        folder.mkdir(exist_ok=True, parents=True)
        name = CASES[TRIALS[self.trial_index].name] if self.mode == REPLAY else MODES[self.mode]
        path = folder / f"{name}-{datetime.now():%Y%m%d-%H%M%S-%f}.csv"
        with path.open("x", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(["来源", "时间（秒）", "指端载荷（牛）"] +
                            [label + unit for unit in ("当前角（度）", "驱动角（度）", "等效电流（毫安）")
                             for label in LABELS])
            for f in self.frames if self.mode == REPLAY else self.samples():
                values = [f.time, f.force, *np.rad2deg(f.qpos[self.hand.active]), *f.drive, *f.current]
                writer.writerow([self.source, *np.round(values, 6)])
        return path

    def close(self):
        if self.glove is not None:
            self.glove.close()
            self.glove = None
