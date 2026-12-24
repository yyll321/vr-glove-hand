"""Run the WA100 A2 current trials in the interactive MuJoCo viewer."""

import argparse
import os
from queue import SimpleQueue
import time
import xml.etree.ElementTree as ET

import mujoco as mj
import mujoco.viewer
import numpy as np

from sim_current import DEFAULT_KT_N, LoadedHand, RUN_SECONDS, TRIALS
from verify_wa100 import MODEL, read_mesh_assets
from wa100_monitor import CurrentPanel


CHANNEL_LABELS = {
    "Thumb_J1": "Thumb opposition",
    "Thumb_J2": "Thumb flexion",
    "Index_Finger_J1": "Index",
    "Middle_Finger_J1": "Middle",
    "Ring_Finger_J1": "Ring",
    "Little_Finger_J1": "Little",
}


def draw_load_arrow(viewer, sample):
    scene = viewer.user_scn
    scene.ngeom = 0
    if np.linalg.norm(sample.force_N) < 1e-4:
        return
    arrow = scene.geoms[0]
    kind = mj.mjtGeom.mjGEOM_ARROW
    mj.mjv_initGeom(arrow, kind, np.zeros(3), np.zeros(3), np.eye(3).ravel(), (1.0, 0.24, 0.07, 1.0))
    mj.mjv_connector(arrow, kind, 0.002, sample.tip_m - 0.004 * sample.force_N, sample.tip_m)
    scene.ngeom = 1


def show_values(viewer, hand, sample, automatic, paused):
    measured = sample.actual_deg
    drive_torque = sample.torque_Nm[hand.drive]
    mode = "Paused" if paused else "Auto cycle" if automatic else "Repeat selected"
    trial_labels = "WA100 A2\nFingertip force\nPosition gain\nCommand / actual\nDrive torque\nTrial time"
    trial_values = (
        f"{hand.trial.title}\n{np.linalg.norm(sample.force_N):.2f} N\n{hand.trial_kp:g} N m/rad\n"
        f"{sample.target_deg:.2f} / {measured:.2f} deg\n{drive_torque:+.4f} N m\n{sample.time_s:.2f} s"
    )
    channel_labels = "\n".join(("I_sim", *(CHANNEL_LABELS[name] for name in hand.motors.names)))
    channel_values = "\n".join((f"Kt_N {hand.motors.kt_n:g}", *(f"{current:.3f} A" for current in sample.current_A)))
    viewer.set_texts([
        (None, mj.mjtGridPos.mjGRID_TOPLEFT, trial_labels, trial_values),
        (None, mj.mjtGridPos.mjGRID_TOPRIGHT, channel_labels, channel_values),
        (None, mj.mjtGridPos.mjGRID_BOTTOMLEFT,
         "1 Empty  2 Middle 10 N  3 Thumb 5 N\n4 kp 5  5 kp 15  0 Auto  Space Pause", mode),
    ])


def main(current_ui=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kt-n", type=float, default=DEFAULT_KT_N, help="Output-side torque constant in N·m/A")
    parser.add_argument("--trial", choices=[trial.name for trial in TRIALS], help="Repeat a selected trial")
    parser.add_argument("--current-ui", action="store_true", default=current_ui,
                        help="启动时显示半透明电流面板，F8 可切换")
    args = parser.parse_args()
    xml = MODEL.read_text(encoding="utf-8")
    _, assets = read_mesh_assets(ET.fromstring(xml))
    model = mj.MjModel.from_xml_string(xml, assets)
    hand = LoadedHand(model, args.kt_n)
    case = next((index for index, trial in enumerate(TRIALS) if trial.name == args.trial), 0)
    automatic = args.trial is None
    paused = False
    keys = SimpleQueue()
    panel = CurrentPanel(model, enabled=args.current_ui, kt_n=args.kt_n, forward=keys.put)
    hand.reset(TRIALS[case])
    sample = hand.step()
    frame_period = 1 / 60
    steps_per_frame = max(1, round(frame_period / model.opt.timestep))
    deadline = None

    with mujoco.viewer.launch_passive(model, hand.data, key_callback=panel.key,
                                      show_left_ui=False, show_right_ui=False) as viewer, panel:
        with viewer.lock():
            viewer.cam.type = mj.mjtCamera.mjCAMERA_FREE
            viewer.cam.lookat[:] = (0.0, -0.020, 0.090)
            viewer.cam.distance = 0.37
            viewer.cam.azimuth = 135
            viewer.cam.elevation = -25
        def show_readings():
            if panel.update(viewer, hand.data, trial=(hand, sample, automatic, paused)):
                viewer.clear_texts()
            else:
                show_values(viewer, hand, sample, automatic, paused)

        show_readings()
        viewer.sync()
        print(f"WA100 A2 viewer ready, PID {os.getpid()}", flush=True)
        while viewer.is_running():
            frame_start = time.perf_counter()
            with viewer.lock():
                while not keys.empty():
                    key = keys.get_nowait()
                    if key == ord(" "):
                        paused = not paused
                    elif ord("0") <= key <= ord("5"):
                        automatic = key == ord("0")
                        case = 0 if automatic else key - ord("1")
                        hand.reset(TRIALS[case])
                        sample = hand.step()
                        panel.record_step(sample)
                        deadline = None
                        paused = False
                if not paused:
                    if hand.data.time >= RUN_SECONDS - 0.5 * model.opt.timestep:
                        if deadline is None:
                            deadline = frame_start + 1.2
                        elif frame_start >= deadline:
                            case = (case + 1) % len(TRIALS) if automatic else case
                            hand.reset(TRIALS[case])
                            deadline = None
                    steps_left = round((RUN_SECONDS - hand.data.time) / model.opt.timestep)
                    for _ in range(min(steps_per_frame, steps_left)):
                        sample = hand.step()
                        panel.record_step(sample)
                draw_load_arrow(viewer, sample)
            show_readings()
            viewer.sync()
            time.sleep(max(0.0, frame_period - (time.perf_counter() - frame_start)))


if __name__ == "__main__":
    main()
