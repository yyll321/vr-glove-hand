"""Check the WA100 admittance controller and compare identical loaded grasps."""

import argparse
import json
import math
from pathlib import Path

import mujoco as mj
import numpy as np

from admittance import (
    ATTENUATED_SCALE, ATTENUATION_MA, COMMAND_MAX, CURRENT_GAIN, ENTER_MA, EXIT_MA, FILTER_ALPHA,
    LOAD_DAMPING, MASS, OFFSET_MAX, PROTECT_MA, RETURN_DAMPING, STIFFNESS,
    Admittance, device_units_to_radians, radians_to_device_units, radians_to_units, units_to_radians,
)
from sim_current import DEFAULT_KT_N, MID, TIP_OFFSET_M, ZERO_TORQUE, ramp
from underwater import (
    CUBE_DISPLACEMENT, StillWater, contact_scene, hand_and_displacement, pickup_geometry, step_water, touch_normals,
)
from verify_a3_extensions import check_absolute_drag, sensor_linearity, steel_lift
from verify_underwater import LiftTrial, result
from verify_wa100 import MODEL, sha


HERE = Path(__file__).resolve().parent
REPORT = HERE / "report_admittance.json"
FIGURE = HERE / "A4_admittance.png"
ERROR_LIMIT = 0.20
STEP_MA = 520.0
ZERO_OFFSET_TOL_UNITS = 0.1
AFTER_LIFT_S = 4.5
END_S = 8.75
PULSE_N = 5.1
PULSE_ON_S = 0.25
PULSE_OFF_S = 0.95
TEN_START_S = 3.7
THIRTY_START_S = 6.0
OVERLOAD_RAMP_S = 0.60
PRELOAD_DEG_PER_N = 1.2
FALL_DISPLACEMENT_M = 0.02


def modes(damping):
    root = math.sqrt(damping**2 - 4 * MASS * STIFFNESS)
    return (-damping + root) / (2 * MASS), (-damping - root) / (2 * MASS)


def analytic_response(t, damping, drive, x0=0.0, v0=0.0):
    slow, fast = modes(damping)
    final = drive / STIFFNESS
    a = (v0 - fast * (x0 - final)) / (slow - fast)
    b = x0 - final - a
    return final + a * np.exp(slow * t) + b * np.exp(fast * t)


def crossing(time, values, level):
    i = int(np.flatnonzero(values >= level)[0])
    if i == 0:
        return float(time[0])
    fraction = (level - values[i - 1]) / (values[i] - values[i - 1])
    return float(time[i - 1] + fraction * (time[i] - time[i - 1]))


def fit_slow_constant(time, error, scale):
    # Fit the slow tail after the fast overdamped component has largely decayed.
    keep = (error > 0.05 * scale) & (error < 0.35 * scale)
    slope, _ = np.polyfit(time[keep], np.log(error[keep]), deg=1)
    return -1.0 / float(slope)


def digital_boundaries(dt):
    control = Admittance()
    start = control.step(2000.0, COMMAND_MAX, dt)
    between = control.step(100.0, COMMAND_MAX, dt)
    exit_load = control.step(0.0, COMMAND_MAX, dt)
    upper = Admittance()
    upper.offset_units, upper.velocity_units_s = OFFSET_MAX - 1.0, 4000.0
    high = upper.step(0.0, COMMAND_MAX, dt)
    lower = Admittance()
    lower.offset_units, lower.velocity_units_s = 0.001, -1000.0
    low = lower.step(0.0, 0.0, dt)
    flags = (
        start.current_filtered_mA == 500.0 and start.loaded
        and between.current_filtered_mA == 400.0 and between.loaded
        and exit_load.current_filtered_mA == 300.0 and not exit_load.loaded
        and exit_load.damping == RETURN_DAMPING
        and high.command_units == COMMAND_MAX and high.offset_units == OFFSET_MAX
        and low.command_units == low.offset_units == low.offset_velocity_units_s == 0
        and math.isclose(units_to_radians(COMMAND_MAX), math.pi / 2, abs_tol=1e-12)
    )
    return result(flags, filtered_mA=[start.current_filtered_mA, between.current_filtered_mA, exit_load.current_filtered_mA],
                  load_latch=[start.loaded, between.loaded, exit_load.loaded],
                  offset_clamp_units=[low.offset_units, high.offset_units],
                  device_command_clamp_units=[low.command_units, high.command_units])


def synthetic_step(dt):
    controller = Admittance()
    t = np.arange(round(34.0 / dt)) * dt
    raw = np.select(((t >= 0.25) & (t < 5.25), (t >= 33.25) & (t < 33.65), t >= 33.65),
                    (STEP_MA, STEP_MA, 760.0))
    samples = [controller.step(float(current), 1000.0, dt) for current in raw]
    offsets = np.array([sample.offset_units for sample in samples])
    loaded = np.array([sample.loaded for sample in samples])
    first = int(np.flatnonzero(loaded)[0])
    released = int(np.flatnonzero((t > 5.25) & ~loaded)[0])
    pulse = int(np.flatnonzero(t >= 33.25)[0])
    guard = next(i for i in range(pulse, len(samples)) if samples[i].protected)

    plateau = CURRENT_GAIN * (STEP_MA - EXIT_MA) / STIFFNESS
    step_mask = slice(first, int(np.searchsorted(t, 5.25)))
    step_x, step_t = offsets[step_mask], t[step_mask]
    analytic_t = np.arange(0.0, 5.0, dt / 10)
    expected_response = analytic_response(analytic_t, LOAD_DAMPING, STIFFNESS * plateau)
    measured_rise = crossing(step_t, step_x, 0.90 * plateau) - crossing(step_t, step_x, 0.10 * plateau)
    expected_rise = (crossing(analytic_t, expected_response, 0.90 * plateau)
                     - crossing(analytic_t, expected_response, 0.10 * plateau))
    load_tau = fit_slow_constant(step_t, plateau - step_x, plateau)
    return_x, return_t = offsets[released:pulse], t[released:pulse]
    return_tau = fit_slow_constant(return_t, return_x, return_x[0])
    theoretical_load_tau = -1 / modes(LOAD_DAMPING)[0]
    theoretical_return_tau = -1 / modes(RETURN_DAMPING)[0]
    release_frame = samples[released]
    analytic_return = analytic_response(return_t - t[released], RETURN_DAMPING, 0.0,
                                       release_frame.offset_units, release_frame.offset_velocity_units_s)
    return_residual = float(np.max(np.abs(return_x - analytic_return)) / return_x[0])
    pairs = {
        "rise_10_to_90_s": (measured_rise, expected_rise),
        "peak_offset_units": (float(max(step_x)), plateau),
        "loaded_slow_constant_s": (load_tau, theoretical_load_tau),
        "return_slow_constant_s": (return_tau, theoretical_return_tau),
        "return_to_loaded_tau_ratio": (return_tau / load_tau, theoretical_return_tau / theoretical_load_tau),
    }

    metrics = {name: result(abs(observed / expected - 1) < ERROR_LIMIT, measured=observed,
                            analytical=expected, relative_error=abs(observed / expected - 1))
               for name, (observed, expected) in pairs.items()}
    pre_guard, guard_frame = samples[guard - 1], samples[guard]
    after = samples[guard:]
    attenuated = [sample for sample in samples[pulse:guard] if sample.current_filtered_mA > ATTENUATION_MA]
    attenuation_ok = bool(attenuated) and all(sample.scale == ATTENUATED_SCALE and math.isclose(
        sample.input_u, CURRENT_GAIN * (sample.current_filtered_mA - EXIT_MA) * ATTENUATED_SCALE)
        for sample in attenuated)
    protection_ok = (pre_guard.current_filtered_mA < PROTECT_MA <= guard_frame.current_filtered_mA
                     and pre_guard.offset_units > 0 and abs(pre_guard.offset_velocity_units_s) > 1e-6
                     and all(sample.offset_units == sample.offset_velocity_units_s == 0 for sample in after))
    near_zero = float(offsets[pulse - 1])
    releases = result(near_zero <= ZERO_OFFSET_TOL_UNITS and return_residual < ERROR_LIMIT,
                      returned_offset_units=near_zero, zero_tolerance_units=ZERO_OFFSET_TOL_UNITS,
                      elapsed_after_release_s=float(t[pulse - 1] - t[released]),
                      measured_ratio=return_tau / load_tau, nominal_B_ratio=RETURN_DAMPING / LOAD_DAMPING,
                      max_return_trace_error_fraction=return_residual)
    return {
        "device_units_and_hysteresis": digital_boundaries(dt),
        "second_order_step": result(all(metric["status"] == "pass" for metric in metrics.values()),
                                    input_mA=STEP_MA, relative_error_limit=ERROR_LIMIT, metrics=metrics,
                                    analytical_model="x = u/K + a*exp(r_s*t) + b*exp(r_f*t), "
                                    "r_s,f = (-B ± sqrt(B² - 4*M*K))/(2*M), tau_s = -1/r_s",
                                    loaded_roots_s_inv=list(modes(LOAD_DAMPING)),
                                    return_roots_s_inv=list(modes(RETURN_DAMPING))),
        "release_to_zero": releases,
        "soft_protection": result(protection_ok and attenuation_ok, threshold_filtered_mA=PROTECT_MA,
                                  trigger_s=float(t[guard]), trigger_mA=guard_frame.current_filtered_mA,
                                  before_offset_units=pre_guard.offset_units,
                                  before_velocity_units_s=pre_guard.offset_velocity_units_s,
                                  trigger_offset_units=guard_frame.offset_units,
                                  trigger_velocity_units_s=guard_frame.offset_velocity_units_s,
                                  remains_reset_under_high_current=protection_ok,
                                  attenuation_verified=attenuation_ok),
    }


def load_schedule(time_s, *, pulse_N=PULSE_N):
    """Small identification pulse, a 10 N hold, and then a 30 N overload."""
    pulse = pulse_N * (ramp(max(time_s - PULSE_ON_S, 0), 0.30)
                       - ramp(max(time_s - PULSE_OFF_S, 0), 0.25))
    established = 10 * ramp(max(time_s - TEN_START_S, 0), 0.80)
    overload = 20 * ramp(max(time_s - THIRTY_START_S, 0), OVERLOAD_RAMP_S)
    return pulse + established + overload, PRELOAD_DEG_PER_N * (pulse + established)


def simulate_grasp(model, pieces, *, enabled, protection_mA=PROTECT_MA, positive_opens=True,
                   schedule=load_schedule, enable_at_s=0.0, duration_s=END_S):
    trial = LiftTrial(model, pieces)
    data = trial.data
    dt = model.opt.timestep
    ids = model.actuator_trnid[:6, 0]
    dofs = model.jnt_dofadr[ids]
    hand_joints = [model.joint(int(joint)).name for joint in ids]
    index = hand_joints.index(MID)
    body = model.body("Middle_Finger_L2").id
    lower, upper = model.actuator_ctrlrange[:6].T
    feedback = [Admittance(protection_mA) for _ in ids] if enabled else []
    first_step = round(AFTER_LIFT_S / dt)
    enable_step = first_step + round(enable_at_s / dt)
    count = round(duration_s / dt)
    keys = ("time_s", "applied_tip_N", "desired_deg", "command_deg", "middle_deg", "middle_I_sim_mA",
            "filtered_mA", "offset_units", "velocity_units_s", "loaded", "protected",
            "middle_normal_N", "thumb_normal_N", "cube_z_m", "middle_torque_Nm", "signed_model_offset_units")
    trace = np.empty((count, len(keys)))
    for i in range(first_step + count):
        t = (i - first_step) * dt
        trial.set_controls()
        force_N, preload_deg = schedule(t)
        data.ctrl[index] += math.radians(preload_deg)
        q_desired = float(data.ctrl[index])
        record_state = None
        if enabled and i >= enable_step:
            currents = np.abs(data.qfrc_actuator[dofs]) * (1000 / DEFAULT_KT_N)
            if i == enable_step and enable_step > first_step:
                # The delayed comparison starts from the same steady 10 N current.
                for control, current in zip(feedback, currents, strict=True):
                    control.current_filtered_mA = float(current)
            commands = radians_to_device_units(data.ctrl[:6], positive_opens=positive_opens)
            updates = [control.step(float(current), float(command), dt)
                       for control, current, command in zip(feedback, currents, commands, strict=True)]
            command_units = np.asarray([row.command_units for row in updates])
            q_rad = device_units_to_radians(command_units, positive_opens=positive_opens)
            data.ctrl[:6] = np.clip(q_rad, lower, upper)
            record_state = updates[index]

        def apply_tip_load(state):
            axis = state.xmat[body].reshape(3, 3)[:, 1]
            tip = state.xpos[body] + TIP_OFFSET_M * axis
            mj.mj_applyFT(model, state, -force_N * axis, ZERO_TORQUE, tip, body, state.qfrc_applied)

        step_water(model, data, trial.water, apply_external=apply_tip_load)
        if i >= first_step:
            normals = touch_normals(data)
            drive = float(data.qfrc_actuator[dofs[index]])
            current_mA = abs(drive) / DEFAULT_KT_N * 1000
            control_fields = (
                record_state.current_filtered_mA, record_state.offset_units, record_state.offset_velocity_units_s,
                record_state.loaded, record_state.protected,
            ) if record_state else (current_mA, 0.0, 0.0, False, False)
            trace[i - first_step] = (
                t, force_N, math.degrees(q_desired), math.degrees(data.ctrl[index]),
                math.degrees(data.qpos[model.jnt_qposadr[ids[index]]]), current_mA,
                *control_fields, normals["middle"], normals["thumb"], data.xpos[trial.cube, 2], drive,
                radians_to_units(data.ctrl[index] - q_desired),
            )
    return dict(zip(keys, trace.T, strict=True)), int(data.warning.number.sum())


def rising_edges(flag):
    return np.flatnonzero(flag & ~np.r_[False, flag[:-1]])


def curve_events(trace):
    t = trace["time_s"]
    loaded, protected = (trace[key].astype(bool) for key in ("loaded", "protected"))
    entering = rising_edges(loaded)
    release = np.flatnonzero(~loaded & np.r_[False, loaded[:-1]])
    protection = rising_edges(protected)
    if not all(map(len, (entering, release, protection))):
        raise RuntimeError("The in-simulation trace did not exercise load, release, and protection")
    peak = int(np.argmax(trace["offset_units"]))
    indices = {"enter_loaded": int(entering[0]), "offset_peak": peak,
               "return_mode_started": int(release[0]), "soft_protection": int(protection[0])}
    return {name: {"time_s": float(t[i]), "filtered_mA": float(trace["filtered_mA"][i]),
                   "offset_units": float(trace["offset_units"][i]),
                   "offset_velocity_units_s": float(trace["velocity_units_s"][i])}
            for name, i in indices.items()}


def describe_grasp(trace, torque_limits):
    t = trace["time_s"]
    clamp = (trace["middle_normal_N"] + trace["thumb_normal_N"]) / 2
    initial_z = float(trace["cube_z_m"][0])
    fall = np.flatnonzero(trace["cube_z_m"] < initial_z - FALL_DISPLACEMENT_M)
    had_pairs = (trace["middle_normal_N"] > 1e-6) & (trace["thumb_normal_N"] > 1e-6)
    loss = np.flatnonzero((t >= THIRTY_START_S) & ~had_pairs)
    windows = {}
    for name, (start, end) in {
        "pulse_5_1N": (0.65, 0.95), "hold_10N": (5.5, 6.0), "hold_30N": (8.25, 8.75),
    }.items():
        use = (t >= start) & (t < end)
        windows[name] = {
            "time_window_s": [start, end], "mean_applied_tip_N": float(trace["applied_tip_N"][use].mean()),
            "mean_grip_normal_N": float(clamp[use].mean()),
            "mean_middle_tip_normal_N": float(trace["middle_normal_N"][use].mean()),
            "mean_thumb_tip_normal_N": float(trace["thumb_normal_N"][use].mean()),
            "mean_middle_I_sim_mA": float(trace["middle_I_sim_mA"][use].mean()),
            "mean_middle_joint_deg": float(trace["middle_deg"][use].mean()),
            "mean_middle_offset_units": float(trace["offset_units"][use].mean()),
            "protected_fraction": float(trace["protected"][use].mean()),
            "opposed_contact_fraction": float(had_pairs[use].mean()),
            "actuator_saturation_fraction": float((
                (trace["middle_torque_Nm"][use] <= torque_limits[0] + 1e-8)
                | (trace["middle_torque_Nm"][use] >= torque_limits[1] - 1e-8)
            ).mean()),
        }
    return {
        "has_fallen_20mm": len(fall) > 0,
        "fall_20mm_at_s": float(t[fall[0]]) if len(fall) else None,
        "first_pair_loss_during_increase_s": float(t[loss[0]]) if len(loss) else None,
        "force_at_first_pair_loss_N": float(trace["applied_tip_N"][loss[0]]) if len(loss) else None,
        "final_drop_m": initial_z - float(trace["cube_z_m"][-1]),
        "conditions": windows,
    }


def compare_grasps(hand_xml, assets, hand, pieces):
    center, quat = pickup_geometry(hand)
    model = mj.MjModel.from_xml_string(contact_scene(hand_xml, center=center, quat=quat, moving_wrist=True), assets)
    # The A4 report preserves the original closing-direction fixture for comparison with A4b.
    on, on_warnings = simulate_grasp(model, pieces + (CUBE_DISPLACEMENT,), enabled=True, positive_opens=False)
    off, off_warnings = simulate_grasp(model, pieces + (CUBE_DISPLACEMENT,), enabled=False)
    drive = model.actuator(f"drive_{MID}").id
    torque_limits = model.actuator_forcerange[drive]
    enabled, disabled = describe_grasp(on, torque_limits), describe_grasp(off, torque_limits)
    matched = np.array_equal(on["applied_tip_N"], off["applied_tip_N"]) and np.array_equal(on["desired_deg"], off["desired_deg"])
    verified = (
        matched and on_warnings == off_warnings == 0 and all(np.isfinite(row).all() for row in (*on.values(), *off.values()))
        and np.all(off["offset_units"] == 0) and np.array_equal(off["desired_deg"], off["command_deg"])
        and all(report["conditions"]["hold_10N"]["opposed_contact_fraction"] == 1
                and abs(report["conditions"]["hold_10N"]["mean_applied_tip_N"] - 10.0) < 1e-6
                and abs(report["conditions"]["hold_30N"]["mean_applied_tip_N"] - 30.0) < 1e-6
                for report in (enabled, disabled))
    )
    events = curve_events(on)
    comparison = {
        name: enabled["conditions"][name]["mean_grip_normal_N"] - disabled["conditions"][name]["mean_grip_normal_N"]
        for name in enabled["conditions"]
    }
    return result(
        verified, enabled=enabled, disabled=disabled, identical_command_and_force=matched,
        warnings={"enabled": on_warnings, "disabled": off_warnings},
        position_servo_kp_Nm_per_rad=float(model.actuator_gainprm[drive, 0]),
        position_servo_force_range_Nm=torque_limits.tolist(),
        command_setup=(
            "两次都先用 A3 的姿态抬起 35 mm ABS 自由方块。控制开始后在中指沿末节朝指根施力，"
            "加载点距末节原点 30 mm。用相同的预载命令在 10 N 阶段建立稳定夹持，"
            "两次均把中指原始 64° 命令按 1.2°/N 同步增到 76°，加码到 30 N 时保持 76°。"
            "用于观察进出滞回的小脉冲为 5.1 N，其中同步预载为 6.12°，撤掉后命令恢复。"
        ), command_preload_deg_per_N=PRELOAD_DEG_PER_N,
        mean_grip_normal_change_on_minus_off_N=comparison, chart_events=events,
        fall_definition="方块相对载荷前的高度下降超过 20 mm；配对接触首次消失另列。",
    ), on


def draw_curves(trace, events):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    t = trace["time_s"]
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=(11, 7.6),
                             gridspec_kw={"height_ratios": (1, 1, 1.05)})
    fig.patch.set_facecolor("#f4f8fa")
    colors = ("#00699c", "#7a43a2", "#247351")
    data = (trace["filtered_mA"], trace["offset_units"], trace["middle_normal_N"])
    labels = ("Filtered current (mA)", "Admittance offset (units)", "Middle tip normal (N)")
    for ax, y, label, ink in zip(axes, data, labels, colors, strict=True):
        ax.plot(t, y, color=ink, linewidth=1.7)
        ax.set_ylabel(label, color="#1b3544")
        ax.grid(axis="y", color="#dbe5ea")
        ax.spines[["right", "top"]].set_visible(False)
        for phase in ((0.55, 0.95), (4.5, 6.0), (6.6, END_S)):
            ax.axvspan(*phase, facecolor="#e7f1f5", alpha=0.6, zorder=0)
    for key, label, panel, xytext, color in (
        ("enter_loaded", "Load entered", 0, (1.45, 515), "#00699c"),
        ("offset_peak", "Offset peak", 1, (2.10, 73), "#7a43a2"),
        ("return_mode_started", "Return starts (B = 21)", 1, (2.40, 24), "#247351"),
        ("soft_protection", "Soft protection", 0, (5.37, 1100), "#b0452d"),
    ):
        event = events[key]
        when = event["time_s"]
        for ax in axes:
            ax.axvline(when, color=color, linestyle="--", linewidth=0.95, alpha=0.62)
        y = event["filtered_mA"] if panel == 0 else event["offset_units"]
        axes[panel].scatter(when, y, color=color, s=22, zorder=5)
        axes[panel].annotate(f"{label}\n{when:.3f} s", xy=(when, y), xytext=xytext,
                             fontsize=9, color=color,
                             arrowprops={"arrowstyle": "-", "color": color, "linewidth": 0.85})
    axes[0].axhline(PROTECT_MA, color="#b0452d", alpha=0.35, linewidth=0.8)
    axes[0].text(8.62, PROTECT_MA + 40, "680 mA", color="#b0452d", fontsize=8, ha="right")
    axes[2].set_ylim(bottom=-0.12)
    for x, label in ((0.75, "5.1 N pulse"), (5.25, "10 N applied"), (7.58, "30 N applied")):
        axes[2].text(x, 0.18, label, fontsize=9, color="#486477", ha="center",
                     transform=axes[2].get_xaxis_transform())
    axes[2].set_xlabel("Time after lifting the ABS block (s)")
    axes[2].set_xlim(0, END_S)
    fig.align_ylabels()
    fig.suptitle("WA100 A4 / Underwater grasp with admittance enabled", x=0.12, y=0.97,
                 ha="left", fontsize=18, color="#163447")
    fig.subplots_adjust(left=0.11, right=0.97, top=0.91, bottom=0.095, hspace=0.14)
    fig.savefig(FIGURE, dpi=165, facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-plot", action="store_true", help="Run the checks without writing the figure")
    args = parser.parse_args()
    xml, assets, pieces = hand_and_displacement()
    hand = mj.MjModel.from_xml_string(xml, assets)
    numerical = synthetic_step(hand.opt.timestep)
    comparison, trace = compare_grasps(xml, assets, hand, pieces)
    extensions = {
        "steel_lift": steel_lift(xml, assets, hand, pieces),
        "tactile_linearity": sensor_linearity(xml, assets, pieces),
        "absolute_drag": check_absolute_drag(xml, assets, pieces),
    }
    if not args.no_plot:
        draw_curves(trace, comparison["chart_events"])
    checks = {**numerical, "paired_underwater_grasp": comparison, **extensions}
    report = {
        "schema_version": 1, "status": "pass" if all(check["status"] == "pass" for check in checks.values()) else "fail",
        "scope": "验证所给控制律与当前 MuJoCo 模型的自洽性。实机对比留待 A5。",
        "mujoco_version": mj.__version__, "hand_model_sha256": sha(MODEL), "time_step_s": hand.opt.timestep,
        "controller": {
            "source": "用户提供的厂商导纳算法", "current_input": "A2 等效电流 I_sim 每个仿真步乘 1000 转为 mA",
            "kt_n_Nm_per_A": DEFAULT_KT_N, "command_max_units": COMMAND_MAX, "command_max_degrees": 90.0,
            "offset_bounds_units": [0.0, OFFSET_MAX], "filter_alpha_per_step": FILTER_ALPHA,
            "filter_and_soft_guard_use_mA": True, "enter_mA": ENTER_MA, "exit_mA": EXIT_MA,
            "attenuation_above_mA": ATTENUATION_MA, "attenuated_scale": ATTENUATED_SCALE,
            "gain": CURRENT_GAIN, "soft_protection_mA": PROTECT_MA, "M": MASS, "B_loaded": LOAD_DAMPING,
            "B_return": RETURN_DAMPING, "K": STIFFNESS,
            "implementation_choices": (
                "每 1 ms 更新，关闭门槛取 <=300 mA、进入取 >=500 mA。"
                "550 mA 以上直接用 0.2 倍，保护对滤波电流生效且超阈期间保持清零。"
                "正偏移按本模型方向增加屈曲。内部使用 mA 与 0–2000 命令单位，进入 MuJoCo 时换为铰链弧度。"
            ),
        },
        "figure": None if args.no_plot else {"path": FIGURE.name, "sha256": sha(FIGURE),
                                             "signal_source": "同一组水下开导纳抓举，前两条为中指信号，底图为中指触觉法向力。"},
        "checks": checks,
    }
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    for name, check in checks.items():
        print(f"[{check['status'].upper()}] {name}")
    print(f"{report['status'].upper()} | {REPORT}")
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
