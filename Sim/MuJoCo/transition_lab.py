"""Opt-in K simulator. Only --live opens loopback UDP and the MuJoCo viewer."""
import argparse
from collections import deque
import socket
import time

import mujoco as mj
import numpy as np

from wearable_lab import GloveOnly, Trial, model_for, set_camera
from handdriver_packet import parse_packet
from wa100_transition import TransitionPinch


def calibration_packets(history, stamp):
    recent = [(t, x) for t, x in history if stamp-750000 <= t < stamp]
    if (not recent or stamp-recent[-1][0] > 100000
            or recent[-1][0]-recent[0][0] < 400000):
        return []
    return [x for _, x in recent]


def readiness(profile, history, stamp, *, dwell_ms=250, headroom=True):
    """Only a hint. Same H statistics, no writes to the active controller."""
    if dwell_ms not in (0, 250, 500):
        raise ValueError("Unexpected stability duration")
    probe = TransitionPinch(profile.axis)
    # Re-check the recent windows, even if the viewer skipped a frame.
    for age in range(0, dwell_ms+1, 50):
        if not probe.calibrate("H", calibration_packets(history, stamp-1000*age)):
            return "WAIT"
        # 100 and 80 degrees are the observed output limits of r5 and r6.
        # Don't advertise a stable reference if neither channel has room
        # to support the weak branch. This says nothing about real pressure.
        if headroom and np.all(probe.reference[2:] + probe.joint_level*probe.scale[1:] > [100., 80.]):
            return "LIMIT"
    return "STEADY"


class Session:
    """Clocked, single-sender input. Never integrate an angle before its arrival."""

    def __init__(self, model, profile):
        self.model = model
        self.profile = profile
        self.history = deque(maxlen=512)
        self.now = None
        self.reset()

    def reset(self):
        self.trial = Trial(self.model, "anchored", self.profile)
        self.trial.pinch = TransitionPinch(self.profile.axis)
        self.history.clear()
        self.sender = self.next_tick = None

    def advance(self, stamp, *, inclusive=True):
        if self.now is not None and stamp < self.now:
            raise ValueError("Clock went backwards")
        self.now = stamp
        if not self.history:
            return False
        last, x = self.history[-1]
        if stamp-last >= 200000:
            self.reset()
            return False
        while self.next_tick < stamp or (inclusive and self.next_tick == stamp):
            self.trial.step(x)
            self.next_tick += 5000
        return True

    def receive(self, packet, sender, stamp):
        self.advance(stamp, inclusive=False)
        if self.sender is not None and sender != self.sender:
            return False
        for role, data in parse_packet(packet):
            if role != self.profile.role or not all(f"r{k}" in data for k in range(24)):
                continue
            x = np.array([data[f"r{k}"] for k in range(24)], dtype=float)
            if not np.isfinite(x).all() or abs(x).max() > 360:
                return False
            if not self.history:
                self.next_tick = stamp
            self.history.append((stamp, x))
            self.sender = sender
            return True
        return False

    def calibrate(self, stamp):
        self.advance(stamp, inclusive=False)
        return self.trial.pinch.calibrate("H", calibration_packets(self.history, stamp))


def live(model, profile):
    import mujoco.viewer
    from wa100_monitor import CurrentPanel

    session = Session(model, profile)
    keys = deque()
    panel = CurrentPanel(model, forward=keys.append)
    display = mj.MjData(model)
    last_preview = -50000
    hint = "WAIT"

    def clock():
        return time.monotonic_ns()//1000

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 5555))
        sock.setblocking(False)
        with mujoco.viewer.launch_passive(model, display, key_callback=panel.key,
                                          show_left_ui=False, show_right_ui=False) as win, panel:
            set_camera(win.cam, "anchored")
            while win.is_running():
                while keys:
                    button = keys.popleft()
                    if button == 82:  # R
                        session.reset()
                    elif button == 72:  # H
                        session.calibrate(clock())
                for _ in range(128):
                    try:
                        packet, sender = sock.recvfrom(65535)
                    except BlockingIOError:
                        break
                    session.receive(packet, sender, clock())
                now = clock()
                online = session.advance(now)
                trial = session.trial
                with win.lock():
                    display.qpos[:] = trial.d.qpos
                    display.qvel[:] = trial.d.qvel
                    display.ctrl[:] = trial.d.ctrl
                    display.time = trial.d.time
                    mj.mj_forward(model, display)
                status = trial.pinch.status if online else "NO UDP / H cleared"
                if online and trial.pinch.reference is None:
                    if now-last_preview >= 50000:
                        last_preview = now
                        hint = readiness(profile, session.history, now)
                    status = {"STEADY": "STEADY / H if 1 cm gap",
                              "LIMIT": "LIMIT / relax index, keep 1 cm gap",
                              "WAIT": "Hold 1 cm gap / wait"}[hint]
                else:
                    last_preview, hint = -50000, "WAIT"
                win.set_texts((None, None, f"WA100 / K / {status}\nH gap, R reset", None))
                panel.update(win, trial.d, available=online, status="K 手套跟随" if online else "等待手套")
                win.sync()
                time.sleep(.008)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true", required=True)
    cli.parse_args()
    live(model_for("anchored"), GloveOnly.load())
