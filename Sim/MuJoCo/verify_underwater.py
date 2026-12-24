"""Build, verify, and optionally show the WA100 A3 underwater grasp scene."""

import argparse
import json
import math
from pathlib import Path
import time
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from sim_current import DEFAULT_KT_N, LOADED, MID, NO_LOAD, LoadedHand, ramp, run_trial
from underwater import (
    ABS_BODY, ABS_CUBE, ABS_DENSITY, ABS_SIDE, CUBE_DISPLACEMENT, GRIP_DEG, PADS, PAD_RADIUS,
    PINCH_DEG, SLIDING_FRICTION, WATER_DENSITY, StillWater, contact_forces, contact_scene,
    hand_and_displacement, pad_center, pickup_geometry, quadratic_drag, set_hand_pose,
    step_water, touch_normals, vec,
)
from verify_wa100 import MODEL, sha


HERE = Path(__file__).resolve().parent
SCENE = HERE / "wa100_underwater.xml"
REPORT = HERE / "report_underwater.json"
IMAGE = HERE / "A3_lift.png"
WEIGHT_LIMIT = 0.20
STATIC_SECONDS = 1.9
STATIC_WINDOW = 0.25
GRIP_RAMP_S = 0.7
LIFT_START_S = 1.4
LIFT_RAMP_S = 2.2
LIFT_COMMAND_M = 0.122
MIN_LIFT_M = 0.120
LIFT_SECONDS = 5.0
LIFT_HOLD_WINDOW_S = 0.5
MAX_RELATIVE_TRANSLATION_M = 0.003


def result(passed, **details):
    return {"status": "pass" if passed else "fail", **details}


def body_speeds(model, data, body):
    velocity = np.empty(6)
    mj.mj_objectVelocity(model, data, mj.mjtObj.mjOBJ_BODY, body, velocity, 0)
    return float(np.linalg.norm(velocity[3:])), float(np.linalg.norm(velocity[:3]))


def stationary(model, data, body):
    linear, angular = body_speeds(model, data, body)
    return linear < 1e-4 and angular < 1e-4 and not np.any(data.warning.number)


def evaluate_static(model, data, water, measure, *, apply_external=None):
    count = round(STATIC_SECONDS / model.opt.timestep)
    first = count - round(STATIC_WINDOW / model.opt.timestep)
    samples = []
    for i in range(count):
        step_water(model, data, water, apply_external=apply_external)
        if i >= first:
            samples.append(measure(data))
    return np.asarray(samples).mean(axis=0)


def vertical_contact_force(model, data, on_geom, from_geom):
    return sum(float(force[2]) for other, force, _ in contact_forces(model, data, on_geom) if other == from_geom)


def weigh_cube(xml, assets, pieces):
    model = mj.MjModel.from_xml_string(contact_scene(xml), assets)
    cube = model.body(ABS_BODY).id
    block = model.geom(ABS_BODY).id
    floor = model.geom("floor").id
    g = float(-model.opt.gravity[2])
    weight = float(model.body_mass[cube]) * g
    apparent = weight * (1 - WATER_DENSITY / ABS_DENSITY)
    observations = {}
    for label, density in (("air", 0.0), ("water", WATER_DENSITY)):
        data = mj.MjData(model)
        water = StillWater(model, pieces, density=density)
        reaction = float(evaluate_static(model, data, water,
                         lambda sample: vertical_contact_force(model, sample, block, floor)))
        observations[label] = {"floor_reaction_N": reaction, "stationary": stationary(model, data, cube)}
    error = abs(observations["water"]["floor_reaction_N"] - apparent) / apparent
    passed = (error < WEIGHT_LIMIT and all(row["stationary"] for row in observations.values())
              and math.isclose(observations["air"]["floor_reaction_N"], weight, rel_tol=WEIGHT_LIMIT))
    return result(passed, material="ABS, INEOS Styrolution Terluran GP-22",
                  side_m=ABS_SIDE, density_kg_per_m3=ABS_DENSITY, mass_kg=float(model.body_mass[cube]),
                  dry_weight_N=weight, apparent_weight_formula="m*g*(1-rho_water/rho_abs)",
                  analytical_apparent_weight_N=apparent, relative_error=error,
                  relative_error_limit=WEIGHT_LIMIT, **observations)


def calibrate_fingertips(xml, assets, pieces, expected):
    model = mj.MjModel.from_xml_string(contact_scene(xml, guided=True), assets)
    cube = model.body(ABS_BODY).id
    block = model.geom(ABS_BODY).id
    pads = {finger: model.geom(f"pad_{finger}").id for finger in PADS}
    rows = {}
    for finger, pad in pads.items():
        # The unactuated vertical slide keeps the test face level and transfers no vertical force.
        # Isolating one pad at a time measures that fingertip's sensor against a known normal load.
        for candidate in pads.values():
            model.geom_contype[candidate] = int(candidate == pad)
            model.geom_conaffinity[candidate] = 2 * int(candidate == pad)
        data = mj.MjData(model)
        set_hand_pose(model, data, (0,) * 6)
        model.body_pos[cube] = pad_center(data, model, finger) + (0, 0, PAD_RADIUS + ABS_SIDE / 2 + 0.002)
        mj.mj_forward(model, data)
        water = StillWater(model, pieces)

        def measure(sample):
            normals = touch_normals(sample)
            other_peak = max(value for name, value in normals.items() if name != finger)
            reaction = vertical_contact_force(model, sample, block, pad)
            return normals[finger], reaction, other_peak

        normal, vertical, crosstalk = map(float, evaluate_static(model, data, water, measure))
        error = abs(normal - expected) / expected
        still = stationary(model, data, cube)
        rows[finger] = result(still and error < WEIGHT_LIMIT and abs(normal - vertical) < 1e-6
                              and crosstalk < 1e-6,
                              sensor=f"touch_{finger}", normal_force_N=normal, vertical_reaction_N=vertical,
                              relative_error=error, other_sensors_peak_mean_N=crosstalk, stationary=still)
    return result(all(row["status"] == "pass" for row in rows.values()),
                  expected_normal_N=expected, plane_normal_world=[0, 0, 1], fingertips=rows,
                  method="ABS 方块的水平底面压在被测指尖上，竖直导向约束侧移与转动。每次单独启用一个接触垫，导向轴无驱动。")


class LiftTrial:
    def __init__(self, model, pieces, *, block=ABS_CUBE, pinch_deg=PINCH_DEG, grip_deg=GRIP_DEG):
        self.model = model
        self.data = mj.MjData(model)
        self.water = StillWater(model, pieces)
        self.actuator = model.actuator("fixture_lift").id
        self.wrist = model.body("wrist_carriage").id
        self.cube = model.body(block.name).id
        displaced_hand = WATER_DENSITY * sum(piece.volume_m3 for piece in pieces if piece.name != block.name)
        gravity = float(-model.opt.gravity[2])
        self.wrist_bias = ((model.body_subtreemass[self.wrist] - displaced_hand) * gravity
                           / model.actuator_gainprm[self.actuator, 0])
        self.pinch_deg = pinch_deg
        self.initial_ctrl = np.deg2rad(pinch_deg)
        self.grip_delta = np.deg2rad(np.asarray(grip_deg) - pinch_deg)
        self.reset()

    def reset(self):
        mj.mj_resetData(self.model, self.data)
        set_hand_pose(self.model, self.data, self.pinch_deg)
        self.data.ctrl[self.actuator] = self.wrist_bias

    def set_controls(self):
        t = self.data.time
        self.data.ctrl[:6] = self.initial_ctrl + self.grip_delta * ramp(t, GRIP_RAMP_S)
        self.data.ctrl[self.actuator] = self.wrist_bias + LIFT_COMMAND_M * ramp(max(t - LIFT_START_S, 0), LIFT_RAMP_S)

    def step(self):
        self.set_controls()
        step_water(self.model, self.data, self.water)


def run_lift(model, pieces, friction, *, block=ABS_CUBE, pinch_deg=PINCH_DEG, grip_deg=GRIP_DEG):
    trial = LiftTrial(model, pieces, block=block, pinch_deg=pinch_deg, grip_deg=grip_deg)
    data = trial.data
    block_geom = model.geom(block.name).id
    pad_ids = {model.geom("pad_thumb").id, model.geom("pad_middle").id}
    count = round(LIFT_SECONDS / model.opt.timestep)
    reference_step = round(LIFT_START_S / model.opt.timestep) - 1
    first_hold_step = count - round(LIFT_HOLD_WINDOW_S / model.opt.timestep)
    max_drift = 0.0
    max_rise = 0.0
    min_hold_rise = math.inf
    normal_min = {name: math.inf for name in PADS}
    airborne_frames = 0
    unexpected_contacts = set()
    lost_opposition_frames = 0
    first_loss_s = None
    finite = True
    for i in range(count):
        trial.step()
        finite &= bool(np.isfinite(data.qpos).all() and np.isfinite(data.qvel).all())
        if i == reference_step:
            initial_cube, initial_wrist = data.xpos[[trial.cube, trial.wrist]].copy()
            before = data.qpos.copy()
            before_normals = touch_normals(data)
        if i > reference_step:
            cube_displacement = data.xpos[trial.cube] - initial_cube
            wrist_displacement = data.xpos[trial.wrist] - initial_wrist
            max_drift = max(max_drift, float(np.linalg.norm(cube_displacement - wrist_displacement)))
            max_rise = max(max_rise, float(cube_displacement[2]))
            if i >= first_hold_step:
                min_hold_rise = min(min_hold_rise, float(cube_displacement[2]))
            if wrist_displacement[2] > 0.003:
                airborne_frames += 1
                hits = {int(j) for j, _, normal in contact_forces(model, data, block_geom) if normal > 1e-8}
                unexpected_contacts.update(model.geom(j).name for j in hits - pad_ids)
                normals = touch_normals(data)
                for name, normal in normals.items():
                    normal_min[name] = min(normal_min[name], normal)
                if not pad_ids <= hits or min(normals[name] for name in ("thumb", "middle")) <= 1e-8:
                    lost_opposition_frames += 1
                    if first_loss_s is None:
                        first_loss_s = i * model.opt.timestep

    rise = float(cube_displacement[2])
    warnings = int(data.warning.number.sum())
    linear, angular = body_speeds(model, data, trial.cube)
    held = (min_hold_rise >= MIN_LIFT_M and max_drift <= MAX_RELATIVE_TRANSLATION_M and not unexpected_contacts
            and airborne_frames > 0 and lost_opposition_frames == 0)
    return {
        "held": held, "finite": finite, "warnings": warnings, "steps": count,
        "sliding_friction": friction, "cube_joint": "free", "wrist_command_travel_m": LIFT_COMMAND_M,
        "wrist_measured_travel_m": float(wrist_displacement[2]), "cube_measured_rise_m": rise,
        "peak_cube_rise_m": max_rise, "first_lost_opposing_contact_s": first_loss_s,
        "hold_window_s": [LIFT_SECONDS - LIFT_HOLD_WINDOW_S, LIFT_SECONDS], "minimum_hold_rise_m": min_hold_rise,
        "final_cube_linear_speed_m_s": linear, "final_cube_angular_speed_rad_s": angular,
        "max_relative_translation_m": max_drift, "translation_limit_m": MAX_RELATIVE_TRANSLATION_M,
        "airborne_frames_after_3mm_wrist_travel": airborne_frames,
        "airborne_non_grip_contacts": sorted(unexpected_contacts),
        "lost_opposing_contacts_frames": lost_opposition_frames,
        "airborne_min_normal_N": {name: None if not math.isfinite(value) else value for name, value in normal_min.items()},
        "prelift_tip_normals_N": before_normals,
        "final_tip_normals_N": touch_normals(data),
        "peak_translation_drag_N": dict(zip((piece.name for piece in pieces),
                                             trial.water.peak_drag_N.tolist(), strict=True)),
    }, (before, data.qpos.copy())


def hand_currents(hand, pieces):
    baseline = json.loads((HERE / "report.json").read_text(encoding="utf-8"))["checks"]["motor_current"]["trials"]
    water = StillWater(hand, pieces)
    dry = LoadedHand(hand)
    wet = LoadedHand(hand, apply_body_forces=water.apply)
    rows = {}
    for case in (NO_LOAD, LOADED):
        air = run_trial(dry, case, None)
        submerged = run_trial(wet, case, None)
        channels = {}
        for name in dry.motors.names:
            air_A = air["channels"][name]["mean_I_sim_A"]
            wet_A = submerged["channels"][name]["mean_I_sim_A"]
            archived = baseline[case.name]["channels"][name]["mean_I_sim_A"]
            channels[name] = {"air_A": air_A, "water_A": wet_A, "water_minus_air_A": wet_A - air_A,
                              "matches_a2_air": math.isclose(air_A, archived, rel_tol=0, abs_tol=1e-9)}
        passed = all(row["matches_a2_air"] for row in channels.values())
        air_sum = sum(row["air_A"] for row in channels.values())
        wet_sum = sum(row["water_A"] for row in channels.values())
        rows[case.name] = result(
            passed and air["status"] == submerged["status"] == "pass", fingertip_load_N=case.force_N,
            middle_finger=channels[MID], all_channels=channels,
            sum_of_six_equivalent_currents_A={"air_A": air_sum, "water_A": wet_sum, "water_minus_air_A": wet_sum - air_sum},
            middle_drive_torque_Nm={"air": air["mean_drive_torque_Nm"], "water": submerged["mean_drive_torque_Nm"]},
            middle_tip_torque_Nm={"air": air["mean_tip_torque_at_motor_Nm"], "water": submerged["mean_tip_torque_at_motor_Nm"]},
            middle_last_fluid_torque_Nm=float(water.last_generalized @ wet.weights),
            middle_actual_deg={"air": air["mean_actual_deg"], "water": submerged["mean_actual_deg"]},
            steady_state_window_s=air["steady_state_window_s"],
        )
    return result(all(row["status"] == "pass" for row in rows.values()), kt_n_Nm_per_A=DEFAULT_KT_N,
                  source="A2 固定腕的 0 N / 10 N 工况，命令、刚度和施力点相同。按六路驱动力矩的幅值除以 Kt_N。",
                  interpretation=(
                      "空载时中指在空气中需要抗住重力的助闭合力矩，浮力使这部分电流下降。"
                      "10 N 时重力在空气中帮电机抵抗指尖反力，浮力削弱了这种助力，因此中指电流升高。"
                      "六路等效电流幅值的和用于模型对照。实际总线电流与驱动有关。"
                  ), trials=rows)


def drag_check(pieces, observed):
    velocity = np.array((0.07, 0.02, -0.04))
    rows = {}
    for piece in pieces:
        params = (np.eye(3), piece.projected_box_areas_m2, WATER_DENSITY, piece.drag_coefficient)
        first = quadratic_drag(velocity, *params)
        second = quadratic_drag(2 * velocity, *params)
        ratio = float(np.linalg.norm(second) / np.linalg.norm(first))
        rows[piece.name] = result(math.isclose(ratio, 4, abs_tol=1e-12) and velocity @ first < 0,
                                  drag_ratio_at_double_speed=ratio, observed_peak_N=observed[piece.name])
    moving = observed[ABS_BODY] > 0 and any(observed[name] > 0 for name, _ in PADS.values())
    return result(moving and all(row["status"] == "pass" for row in rows.values()), bodies=rows,
                  model="F_d = -0.5 * rho * Cd * A_projected * |v| * v")


def camera():
    view = mj.MjvCamera()
    view.lookat[:] = (0.019, -0.030, 0.092)
    view.distance = 0.66
    view.azimuth = 135
    view.elevation = -17
    return view


def render_lift(model, poses, observations):
    frames = []
    data = mj.MjData(model)
    view = camera()
    with mj.Renderer(model, height=550, width=600) as renderer:
        for pose in poses:
            data.qpos[:] = pose
            mj.mj_forward(model, data)
            renderer.update_scene(data, camera=view)
            frames.append(Image.fromarray(renderer.render()))
    canvas = Image.new("RGB", (1240, 665), "#111c27")
    draw = ImageDraw.Draw(canvas)
    title = ImageFont.load_default(size=31)
    regular = ImageFont.load_default(size=20)
    draw.text((15, 10), "WA100 A3  /  Underwater ABS block lift", font=title, fill="#ecf6fb")
    rise_cm = observations["cube_measured_rise_m"] * 100
    for i, (label, frame) in enumerate(zip(("Gripped at the support", f"Held after lifting {rise_cm:.2f} cm"), frames)):
        x = 13 + 614 * i
        draw.text((x, 51), label, font=regular, fill="#bcdadf")
        canvas.paste(frame, (x, 80))
    draw.text((15, 634), "35 mm ABS cube  |  Still fresh water  |  Estimated pad friction 0.6",
              font=regular, fill="#bcdadf")
    canvas.save(IMAGE, optimize=True)


def export_lift(xml, model, pieces):
    scene = ET.fromstring(xml)
    initial = LiftTrial(model, pieces).data
    keyframes = ET.SubElement(scene, "keyframe")
    ET.SubElement(keyframes, "key", name="pinch_ready", qpos=vec(initial.qpos), ctrl=vec(initial.ctrl))
    ET.SubElement(scene.find("custom"), "text", name="a3_fluid_runner",
                  data="Run verify_underwater.py --viewer for per-body water forces and a replay of the lift.")
    ET.SubElement(scene.find("custom"), "numeric", name="a3_water_density_kg_per_m3", data=str(WATER_DENSITY))
    ET.indent(scene)
    SCENE.write_text(ET.tostring(scene, encoding="unicode") + "\n", encoding="utf-8")


def view_lift(model, pieces):
    import mujoco.viewer
    from wa100_monitor import CurrentPanel

    trial = LiftTrial(model, pieces)
    view = camera()
    dt = model.opt.timestep
    period = 1 / 60
    panel = CurrentPanel(model)
    with mujoco.viewer.launch_passive(model, trial.data, key_callback=panel.key,
                                      show_left_ui=False, show_right_ui=False) as viewer, panel:
        with viewer.lock():
            viewer.cam.lookat[:] = view.lookat
            viewer.cam.distance = view.distance
            viewer.cam.azimuth = view.azimuth
            viewer.cam.elevation = view.elevation
        while viewer.is_running():
            started = time.perf_counter()
            with viewer.lock():
                if trial.data.time >= LIFT_SECONDS + 1:
                    trial.reset()
                for _ in range(max(1, round(period / dt))):
                    trial.step()
            readings = touch_normals(trial.data)
            labels = "\n".join(("WA100 A3", "Time", *readings))
            values = "\n".join(("35 mm ABS / freshwater", f"{trial.data.time:.2f} s",
                                *(f"{normal:.4f} N" for normal in readings.values())))
            viewer.set_texts((None, mj.mjtGridPos.mjGRID_TOPLEFT, labels, values))
            panel.update(viewer, trial.data, status="水下仿真")
            viewer.sync()
            time.sleep(max(0.0, period - (time.perf_counter() - started)))


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--viewer", action="store_true", help="Replay the grip-and-lift test with live fingertip normals")
    args.add_argument("--no-render", action="store_true", help="Run the numeric checks without writing the comparison PNG")
    options = args.parse_args()
    xml, assets, hand_pieces = hand_and_displacement()
    pieces = hand_pieces + (CUBE_DISPLACEMENT,)
    hand = mj.MjModel.from_xml_string(xml, assets)
    center, quat = pickup_geometry(hand)
    fixture_xml = contact_scene(xml, center=center, quat=quat, moving_wrist=True)
    fixture = mj.MjModel.from_xml_string(fixture_xml, assets)
    if options.viewer:
        view_lift(fixture, pieces)
        return 0

    weight = weigh_cube(xml, assets, pieces)
    touch = calibrate_fingertips(xml, assets, pieces, weight["analytical_apparent_weight_N"])
    lift, poses = run_lift(fixture, pieces, SLIDING_FRICTION)
    zero_friction = mj.MjModel.from_xml_string(contact_scene(xml, center=center, quat=quat,
                                                            moving_wrist=True, friction=0.0), assets)
    negative, _ = run_lift(zero_friction, pieces, 0.0)
    checks = {
        "abs_apparent_weight": weight,
        "fingertip_normal_forces": touch,
        "grip_lift_12cm": result(lift["held"] and not negative["held"] and lift["finite"] and negative["finite"]
                                  and lift["warnings"] == negative["warnings"] == 0,
                                  minimum_cube_lift_m=MIN_LIFT_M, friction_source="工程估计值",
                                  trial=lift, zero_friction_control=negative),
        "quadratic_drag": drag_check(pieces, lift["peak_translation_drag_N"]),
        "a2_air_vs_water": hand_currents(hand, hand_pieces),
    }
    hand_volume = sum(p.volume_m3 for p in hand_pieces)
    buoyancy_rows = {}
    for piece in pieces:
        source = f"Assets/meshes/{piece.name}.STL" if piece.name != ABS_BODY else "立方体边长的三次方"
        buoyancy_rows[piece.name] = {
            "source": source, "displacement_estimate_m3": piece.volume_m3,
            "center_local_m": piece.center_m.tolist(), "stl_multi_edges": piece.multi_edges,
            "buoyancy_N": WATER_DENSITY * piece.volume_m3 * float(-hand.opt.gravity[2]),
            "drag_coefficient_estimate": piece.drag_coefficient,
            "projected_box_areas_local_m2": piece.projected_box_areas_m2.tolist(),
        }
    checks["buoyancy_all_bodies"] = result(len(fixture.body_mass) == len(pieces) + 2
                                            and len(hand_pieces) == 12,
                                            hand_displacement_m3=hand_volume,
                                            hand_mass_kg=float(hand.body_mass.sum()),
                                            displaced_water_mass_kg=WATER_DENSITY * hand_volume,
                                            bodies=buoyancy_rows)
    export_lift(fixture_xml, fixture, pieces)
    if not options.no_render:
        render_lift(fixture, poses, lift)
    report = {
        "schema_version": 1, "mujoco_version": mj.__version__,
        "status": "pass" if all(check["status"] == "pass" for check in checks.values()) else "fail",
        "environment": "静止淡水、完全浸没、水密排水体积估算。接触使用指尖代理垫，动态抬升使用腕部平移试验架。",
        "water_density_kg_per_m3": WATER_DENSITY, "time_step_s": fixture.opt.timestep,
        "model_source_sha256": sha(MODEL), "underwater_mjcf": {"path": SCENE.name, "sha256": sha(SCENE)},
        "lift_comparison_png": None if options.no_render else {"path": IMAGE.name, "sha256": sha(IMAGE)},
        "checks": checks,
    }
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    for name, check in checks.items():
        print(f"[{check['status'].upper()}] {name}")
    print(f"{report['status'].upper()} | {REPORT}")
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
