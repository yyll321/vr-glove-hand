"""Optional L simulation. Requires explicit --live. No camera or hardware output."""
import argparse
from collections import deque
import socket
import time

import mujoco as mj

from transition_lab import Session, readiness
from wa100_guarded import GuardedTransitionPinch
from wearable_lab import GloveOnly, model_for, set_camera


class GuardedSession(Session):
    def reset(self):
        super().reset()
        self.trial.pinch = GuardedTransitionPinch(self.profile.axis)


def hint(profile, history, stamp):
    """Explain the unchanged six-window K test without calibrating the hand."""
    for age in range(0, 251, 50):
        state = readiness(profile, history, stamp-age*1000, dwell_ms=0)
        if state != "STEADY":
            if age:
                return f"Hold gap / {age-50} of 250 ms steady"
            if state == "LIMIT":
                return "LIMIT / relax index, keep 1 cm gap"
            return "WAIT / hold 1 cm gap"
    return "STEADY / H if 1 cm gap"


def live(model, profile, *, session_type=GuardedSession, mode="L"):
    import mujoco.viewer
    from wa100_monitor import CurrentPanel

    session = session_type(model, profile)
    keys = deque()
    panel = CurrentPanel(model, forward=keys.append)
    display = mj.MjData(model)
    next_hint = 0

    def clock():
        return time.monotonic_ns()//1000

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 5555))
        sock.setblocking(False)
        with mj.viewer.launch_passive(model, display, key_callback=panel.key,
                                      show_left_ui=False, show_right_ui=False) as win, panel:
            set_camera(win.cam, "anchored")
            while win.is_running():
                while keys:
                    key = keys.popleft()
                    if key == 82:
                        session.reset()
                        next_hint = 0
                    elif key == 72:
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
                if online and trial.pinch.reference is None:
                    if now >= next_hint:
                        message = hint(profile, session.history, now)
                        next_hint = now+50000
                    status = message
                else:
                    next_hint = 0
                    status = trial.pinch.status if online else "NO UDP / H cleared"
                win.set_texts((None, None, f"WA100 / {mode} / {status}\nH gap, R reset", None))
                panel.update(win, trial.d, available=online, status=f"{mode} 手套跟随" if online else "等待手套")
                win.sync()
                time.sleep(.008)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true", required=True)
    cli.parse_args()
    live(model_for("anchored"), GloveOnly.load())
