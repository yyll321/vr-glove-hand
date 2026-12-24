"""Optional read-only current overlay for the existing WA100 MuJoCo viewers."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
import sys
import time

import mujoco as mj
import numpy as np

from sim_current import DEFAULT_KT_N

JOINTS = ("Thumb_J1", "Thumb_J2", "Index_Finger_J1", "Middle_Finger_J1", "Ring_Finger_J1", "Little_Finger_J1")
LABELS = ("拇指对掌", "拇指屈曲", "食指", "中指", "无名指", "小指")
TRIAL_LABELS = {"0N": "中指空载", "10N": "中指负载 10 牛", "thumb-5N": "拇指对掌 5 牛",
                "10N-kp5": "中指负载 10 牛", "10N-kp15": "中指负载 10 牛"}
WINDOW = 5.
F8, F9, F10 = 297, 298, 299  # GLFW keys


@dataclass(frozen=True)
class Reading:
    seconds: float
    angles: np.ndarray
    targets: np.ndarray
    torque: np.ndarray
    amps: np.ndarray
    status: str
    trial: str = ""
    drive: int = 3
    force: float = 0.
    gain: float = 0.


class Currents:
    """Use named finger drives only, including in scenes with extra wrist/object DOFs."""
    def __init__(self, model, kt_n=DEFAULT_KT_N):
        if not np.isfinite(kt_n) or kt_n <= 0:
            raise ValueError("转矩常数必须为正数")
        self.kt_n = kt_n
        joints = np.array([model.joint(name).id for name in JOINTS])
        self.positions = model.jnt_qposadr[joints]
        self.dofs = model.jnt_dofadr[joints]
        ids = []
        for j in joints:
            # Some Unity bridge scenes directly set qpos and have no motor torque.
            found = np.flatnonzero((model.actuator_trntype == mj.mjtTrn.mjTRN_JOINT)
                                   & (model.actuator_trnid[:, 0] == j))
            if len(found) != 1:
                break
            ids.append(int(found[0]))
        self.drives = np.array(ids, dtype=int) if len(ids) == 6 else None
        self.history = deque()

    def read(self, data, status="实时仿真"):
        if self.drives is None:
            return None
        torque = data.qfrc_actuator[self.dofs]
        return Reading(data.time, np.rad2deg(data.qpos[self.positions]), np.rad2deg(data.ctrl[self.drives]),
                       torque, np.abs(torque)/self.kt_n, status)

    def trial_reading(self, hand, sample, automatic, paused):
        # Use the exact pre-integration A2 sample, including applied force and signed torque.
        angles = np.rad2deg(hand.data.qpos[self.positions])
        angles[hand.drive] = sample.actual_deg
        targets = np.rad2deg(hand.data.ctrl[self.drives])
        targets[hand.drive] = sample.target_deg
        return Reading(sample.time_s, angles, targets, sample.torque_Nm, sample.current_A,
                       "已暂停" if paused else "自动轮换" if automatic else "单项循环",
                       TRIAL_LABELS[hand.trial.name], hand.drive, float(np.linalg.norm(sample.force_N)),
                       hand.trial_kp)

    def record(self, stamp, amps):
        if self.history:
            if stamp < self.history[-1][0]:
                self.history.clear()
            elif stamp == self.history[-1][0]:
                return
        self.history.append((stamp, amps))
        while self.history[0][0] < stamp-WINDOW-1e-9:
            self.history.popleft()

    def series(self, index):
        n = len(self.history)
        x = np.fromiter((t for t, _ in self.history), float, n)
        y = np.fromiter((a[index] for _, a in self.history), float, n)
        return x, y*1000


class CurrentPanel:
    """Attach to launch_passive without replacing its window, camera or input handlers."""
    def __init__(self, model, *, enabled=False, kt_n=DEFAULT_KT_N, forward=None):
        self.model = model
        self.kt_n = kt_n
        self.forward = forward
        self.enabled = enabled or os.environ.get("WA100_CURRENT_UI") == "1"
        self.pending = deque()
        self.layer = self.meter = None
        self.worker = self.paint_job = self.last_frame = None
        self.next_paint = 0.
        self.channel = None
        self.opacity = 0
        self.status = None

    def key(self, key):
        # MuJoCo invokes this callback on its own thread. Do not draw or take its lock here.
        if key in (F8, F9, F10):
            self.pending.append(key)
        elif self.forward:
            self.forward(key)

    def _events(self):
        while self.pending:
            key = self.pending.popleft()
            if key == F8:
                self.enabled = not self.enabled
                if not self.enabled:
                    self.close()
            elif key == F9:
                self.opacity = (self.opacity+1) % 3
            elif key == F10:
                self.channel = (self.focus+1) % 6
            self.next_paint = 0.

    @property
    def focus(self):
        if self.channel is not None:
            return self.channel
        return self.status.drive if self.status is not None else 3

    def _attach(self):
        if sys.platform != "win32":
            raise OSError("透明面板仅用于 Windows 桌面")
        from monitor.win_layer import Layer, viewer_windows
        windows = viewer_windows()
        if len(windows) != 1:
            raise OSError("未找到唯一的本进程 MuJoCo 窗口")
        self.meter = Currents(self.model, self.kt_n)
        self.layer = Layer(windows[0])
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="WA100 HUD")

    def record_step(self, sample):
        # Record every 1 ms A2 sample, even when the overlay is repainted less often.
        if self.meter is not None:
            self.meter.record(sample.time_s, sample.current_A)

    def update(self, viewer, data, *, trial=None, status="实时仿真", available=True):
        self._events()
        if not self.enabled:
            return False
        try:
            if self.layer is None:
                self._attach()
            if trial is not None:
                reading = self.meter.trial_reading(*trial)
            else:
                reading = self.meter.read(data, status) if available else None
            if reading is not None:
                self.meter.record(reading.seconds, reading.amps)
            elif self.status is not None:
                self.meter.history.clear()
            now = time.perf_counter()
            changed = (reading is None) != (self.status is None)
            if reading is not None and self.status is not None:
                changed |= reading.status != self.status.status or reading.seconds < self.status.seconds
            self.status = reading
            if changed or now >= self.next_paint:
                self.next_paint = now+1/30
                self._paint(viewer, status)
            return True
        except (OSError, ImportError, RuntimeError, ValueError, KeyError) as exc:
            # Failure of optional display features must not affect the control loop.
            self.close()
            self.enabled = False
            print(f"电流面板未启用，保留原窗口。{exc}", file=sys.stderr, flush=True)
            return False

    def _paint(self, viewer, status):
        # Never queue frames behind a slow paint. All MuJoCo reads happen on the
        # calling thread, and the painter only receives copied telemetry.
        if self.paint_job is not None:
            if not self.paint_job.done():
                return
            self.paint_job.result()
            self.paint_job = None
        width, height = self.layer.bounds()
        vp = viewer.viewport
        if vp is None or min(width, vp.width) < 190 or min(height, vp.height) < 210:
            self.layer.hide()
            self.last_frame = None
            return
        # Follow the 3-D viewport if the user opens the original left/right MuJoCo menus.
        right = min(width, vp.left+vp.width)
        top = max(0, height-vp.bottom-vp.height)
        area = min(height-top, vp.height)
        if area < 210:
            self.layer.hide()
            self.last_frame = None
            return
        no_data = "无电机驱动" if self.meter.drives is None else status
        reading, focus, opacity = self.status, self.focus, self.opacity
        left, width = vp.left, vp.width
        stamp = (reading.seconds, reading.trial, reading.status) if reading else no_data
        frame = (stamp, focus, opacity, left, right, top, width, area)
        if frame == self.last_frame:
            return
        self.last_frame = frame
        series = self.meter.series(focus)

        def draw():
            from monitor.panels import render
            image, margin = render(series, self.kt_n, reading, focus, opacity, width, area, no_data)
            self.layer.paint(image, max(left, right-margin-image.width), top+margin)

        self.paint_job = self.worker.submit(draw)

    def close(self):
        if self.worker is not None:
            self.worker.shutdown(wait=True, cancel_futures=True)
        self.worker = self.paint_job = self.last_frame = None
        if self.layer is not None:
            self.layer.close()
        self.layer = self.meter = self.status = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


if __name__ == "__main__":
    # Keep the previous launcher path, now using the original A2 viewer.
    from view_current import main
    main(current_ui=True)
