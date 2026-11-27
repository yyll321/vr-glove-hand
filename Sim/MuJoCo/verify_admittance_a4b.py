"""Audit the WA100 offset direction and sweep protection against a matched overload."""

from functools import partial
import json
import math
from pathlib import Path

import mujoco as mj
import numpy as np

from admittance import (
    ATTENUATION_MA, CURRENT_GAIN, ENTER_MA, EXIT_MA, PROTECT_MA, STIFFNESS, units_to_radians,
)
from sim_current import DEFAULT_KT_N, MID, TIP_OFFSET_M
from underwater import (
    CUBE_DISPLACEMENT, PINCH_DEG, contact_scene, hand_and_displacement, pad_center,
    pickup_geometry, set_hand_pose,
)
from verify_admittance import (
    AFTER_LIFT_S, END_S, FALL_DISPLACEMENT_M, OVERLOAD_RAMP_S, PULSE_N, THIRTY_START_S, load_schedule, simulate_grasp,
)
from verify_underwater import result
from verify_wa100 import MODEL, sha


HERE = Path(__file__).resolve().parent
REPORT = HERE / "report_admittance_a4b.json"
SIGN_PNG = HERE / "A4b_sign.png"
SWEEP_PNG = HERE / "A4b_protection_sweep.png"
SIGN_DURATION_S = 2.3
SIGN_WINDOW_S = (0.65, 0.95)
THRESHOLDS = (PROTECT_MA, 900.0, 1100.0)
KT_VALUES = (DEFAULT_KT_N, 0.44)
SUSTAINED_LOSS_S = 0.05
OFF_COLOR = "#525f69"
OPEN_COLOR = "#126d9a"
CLOSE_COLOR = "#a54b2a"


def between(time, limits):
    return (time >= limits[0]) & (time < limits[1])


def grip(trace):
    return (trace["thumb_normal_N"] + trace["middle_normal_N"]) / 2.0


def opposed(trace):
    return (trace["thumb_normal_N"] > 1e-6) & (trace["middle_normal_N"] > 1e-6)


def signed_direction(hand):
    data = mj.MjData(hand)
    channels = [hand.joint(int(joint)).name for joint in hand.actuator_trnid[:6, 0]]
    index = channels.index(MID)
    spans = {}
    for degree in (0, 1, -1):
        pose = list(PINCH_DEG)
        pose[index] += degree
        set_hand_pose(hand, data, pose)
        gap = pad_center(data, hand, "middle") - pad_center(data, hand, "thumb")
        spans[degree] = float(np.linalg.norm(gap))
    return result(spans[1] < spans[0] < spans[-1], baseline_span_m=spans[0],
                  span_delta_plus_1deg_m=spans[1] - spans[0], span_delta_minus_1deg_m=spans[-1] - spans[0],
                  definition="MuJoCo 中指主从联动屈曲角变化，其他命令固定，测两指尖代理垫的中心距离。")


def sign_trial(hand, fixture, pieces):
    traces, warnings = {}, {}
    for label, enabled, opens in (("off", False, True), ("a4_closing", True, False), ("opening", True, True)):
        traces[label], warnings[label] = simulate_grasp(
            fixture, pieces, enabled=enabled, positive_opens=opens, duration_s=SIGN_DURATION_S
        )
    info = {}
    for label, trace in traces.items():
        mask = between(trace["time_s"], SIGN_WINDOW_S)
        x = trace["signed_model_offset_units"]
        info[label] = {
            "mean_I_sim_mA": float(trace["middle_I_sim_mA"][mask].mean()),
            "mean_grip_normal_N": float(grip(trace)[mask].mean()),
            "paired_contact_fraction": float(opposed(trace)[mask].mean()),
            "mean_model_signed_offset_units": float(x[mask].mean()),
            "signed_model_offset_range_units": [float(x.min()), float(x.max())],
            "peak_device_offset_units": float(trace["offset_units"].max()),
        }
    archived = json.loads((HERE / "report_admittance.json").read_text(encoding="utf-8"))
    historic = archived["checks"]["paired_underwater_grasp"]
    archive_match = all(math.isclose(info[key]["mean_grip_normal_N"],
                                     historic[old]["conditions"]["pulse_5_1N"]["mean_grip_normal_N"], abs_tol=1e-9)
                        for key, old in (("off", "disabled"), ("a4_closing", "enabled")))
    sx = {label: trace["signed_model_offset_units"] for label, trace in traces.items()}
    valid_sign = (
        np.all(sx["off"] == 0) and sx["a4_closing"].min() >= -1e-8 and sx["a4_closing"].max() > 0
        and sx["opening"].max() <= 1e-8 and sx["opening"].min() < 0
        and all(np.all(trace["offset_units"] >= 0) for trace in traces.values())
    )
    same_pulse = all(np.array_equal(trace["applied_tip_N"], traces["off"]["applied_tip_N"])
                     and np.array_equal(trace["desired_deg"], traces["off"]["desired_deg"])
                     for trace in traces.values())
    motion = signed_direction(hand)
    reference = CURRENT_GAIN * (520.0 - EXIT_MA) / STIFFNESS
    return result(valid_sign and archive_match and motion["status"] == "pass" and same_pulse
                  and all(count == 0 for count in warnings.values())
                  and all(np.isfinite(series).all() for trace in traces.values() for series in trace.values()),
                  load_N=PULSE_N, window_s=list(SIGN_WINDOW_S), runs=info, warnings=warnings,
                  a4_archived_forces_reproduced=archive_match, directional_kinematics=motion,
                  model_offset_definition="x_plot = (q_cmd,MJ - q_d,MJ) × 2000 / 90°，+ 闭合，− 张开。",
                  steady_520mA_reference={"device_offset_units": reference,
                                          "opening_joint_delta_deg": -math.degrees(units_to_radians(reference))},
                  opening_mapping="q_device = 2000 - q_MJ_in_units。x 在厂商内部为非负，进入 MuJoCo 时改为张开。"), traces


def nominal_thresholds():
    rows = []
    for current, meaning in ((ENTER_MA, "进入受载"), (ATTENUATION_MA, "超过后采用 0.2 增益"),
                             (PROTECT_MA, "软保护清零")):
        rows.append({"filtered_mA": current, "meaning": meaning, "equivalent_force_N": {
            str(kt): (current / 1000.0) * kt / TIP_OFFSET_M for kt in KT_VALUES
        }})
    return result(len(rows) == 3 and all(len(row["equivalent_force_N"]) == 2 for row in rows),
                  moment_arm_m=TIP_OFFSET_M, formula="F = I_mA / 1000 × Kt_N / 0.030",
                  interpretation=("30 mm 垂直有效力臂下的等效力。实际滤波电流还受姿态、"
                                  "负载方向、夹持预紧与水下力矩影响。"), thresholds=rows)


def overloaded(trace, protection_mA):
    t = trace["time_s"]
    start = int(np.searchsorted(t, THIRTY_START_S))
    ramp_end = THIRTY_START_S + OVERLOAD_RAMP_S
    missing = ~opposed(trace)[start:]
    dt = float(t[1] - t[0])
    samples = round(SUSTAINED_LOSS_S / dt)
    missing_starts = np.flatnonzero(np.convolve(missing, np.ones(samples, dtype=int), mode="valid") == samples)
    loss = start + int(missing_starts[0]) if len(missing_starts) else None
    drops = np.flatnonzero(trace["cube_z_m"][start:] < trace["cube_z_m"][start] - FALL_DISPLACEMENT_M)
    drop = start + int(drops[0]) if len(drops) else None
    guarded = np.flatnonzero(trace["protected"][start:] > 0)
    guard = start + int(guarded[0]) if len(guarded) else None
    ramp_window = between(t, (THIRTY_START_S, ramp_end))
    plateau = t >= ramp_end
    final = t >= END_S - 0.5
    return {
        "protection_mA": protection_mA,
        "preload_grip_at_ramp_start_N": float(grip(trace)[start - 1]),
        "ramp_mean_grip_normal_N": float(grip(trace)[ramp_window].mean()),
        "plateau_30N_mean_grip_normal_N": float(grip(trace)[plateau].mean()),
        "last_0_5s_mean_grip_normal_N": float(grip(trace)[final].mean()),
        "plateau_30N_paired_contact_fraction": float(opposed(trace)[plateau].mean()),
        "first_sustained_loss_s_after_ramp_start": float(t[loss] - THIRTY_START_S) if loss is not None else None,
        "applied_N_at_sustained_loss": float(trace["applied_tip_N"][loss]) if loss is not None else None,
        "drop_20mm_s_after_ramp_start": float(t[drop] - THIRTY_START_S) if drop is not None else None,
        "max_opening_offset_model_units": max(0.0, -float(trace["signed_model_offset_units"][start:].min())),
        "first_protection": None if guard is None else {
            "seconds_after_ramp_start": float(t[guard] - THIRTY_START_S),
            "filtered_current_mA": float(trace["filtered_mA"][guard]),
            "applied_tip_N": float(trace["applied_tip_N"][guard]),
        },
    }


def sweep(fixture, pieces):
    schedule = partial(load_schedule, pulse_N=0.0)
    bypass, count = simulate_grasp(fixture, pieces, enabled=False, schedule=schedule)
    initial = overloaded(bypass, None)
    t = bypass["time_s"]
    before = t < THIRTY_START_S
    same_fields = ("applied_tip_N", "desired_deg", "middle_deg", "middle_I_sim_mA",
                   "thumb_normal_N", "middle_normal_N", "cube_z_m")
    cases, traces = {}, {}
    for limit in THRESHOLDS:
        trace, warnings = simulate_grasp(fixture, pieces, enabled=True, protection_mA=limit, schedule=schedule,
                                        enable_at_s=THIRTY_START_S)
        label = str(int(limit))
        traces[label] = trace
        identical_start = all(np.array_equal(trace[key][before], bypass[key][before]) for key in same_fields)
        identical_load = all(np.array_equal(trace[key], bypass[key]) for key in ("applied_tip_N", "desired_deg"))
        protected = trace["protected"].astype(bool)
        protection_resets = (np.count_nonzero(protected) > 0 and np.all(trace["offset_units"][protected] == 0)
                             and np.all(trace["velocity_units_s"][protected] == 0))
        has_30N = np.allclose(trace["applied_tip_N"][t >= THIRTY_START_S + OVERLOAD_RAMP_S], 30.0, rtol=0, atol=1e-12)
        outcome = overloaded(trace, limit)
        row = result(identical_start and identical_load and warnings == 0 and protection_resets and has_30N
                     and all(np.isfinite(series).all() for series in trace.values()), **outcome,
                     shared_10N_state=identical_start, matched_force_and_baseline_command=identical_load,
                     warnings=warnings, offsets_reset_during_protection=bool(protection_resets),
                     enabled_minus_off_ramp_mean_N=outcome["ramp_mean_grip_normal_N"] - initial["ramp_mean_grip_normal_N"],
                     enabled_minus_off_last_0_5s_N=outcome["last_0_5s_mean_grip_normal_N"] - initial["last_0_5s_mean_grip_normal_N"])
        cases[label] = row
    drive = fixture.actuator(f"drive_{MID}").id
    started_held = np.all(opposed(bypass)[between(t, (5.5, 6.0))])
    return result(count == 0 and started_held and all(row["status"] == "pass" for row in cases.values()),
                  kt_n_Nm_per_A=DEFAULT_KT_N, kp_Nm_per_rad=float(fixture.actuator_gainprm[drive, 0]),
                  actuator_torque_range_Nm=fixture.actuator_forcerange[drive].tolist(),
                  sustained_loss_window_s=SUSTAINED_LOSS_S,
                  start="夹持抬起 ABS 方块后，中指命令按 A4 的预载从 64° 到 76°，保持外力 10 N。",
                  protocol=("全程相同命令与外力历史，省略诊断脉冲。稳定 10 N 状态之后，"
                            "在 0.6 s 加码至 30 N。开导纳时在加码起点用当时电流初始化滤波器，"
                            "厂商正偏移映射为张开。"),
                  bypass=initial, cases=cases), (bypass, traces)


def plot_setup(title, ylabel, xlabel):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 1, figsize=(10, 7.3), sharex=True)
    fig.patch.set_facecolor("#f4f8fa")
    for ax, label in zip(axes, ylabel, strict=True):
        ax.set_ylabel(label, color="#163447")
        ax.grid(axis="y", color="#dbe5ea")
        ax.spines[["right", "top"]].set_visible(False)
    axes[-1].set_xlabel(xlabel)
    fig.suptitle(title, x=0.12, y=0.969, ha="left", fontsize=17, color="#163447")
    fig.subplots_adjust(left=0.12, right=0.972, top=0.882, bottom=0.106, hspace=0.18)
    fig.align_ylabels()
    return plt, fig, axes


def draw_sign(traces):
    plt, fig, axes = plot_setup("WA100 A4b / Offset sign in the 5.1 N pulse",
                                ("Middle current (mA)", "Signed model x (units)", "Grip normal (N)"),
                                "Time after the ABS block is lifted (s)")
    styles = (("a4_closing", CLOSE_COLOR, "A4 mapping (+ closes)", "-"),
              ("opening", OPEN_COLOR, "Opening mapping (- opens)", "-"),
              ("off", OFF_COLOR, "Admittance off", "--"))
    for name, color, label, line in styles:
        trace = traces[name]
        for ax, signal in zip(axes, (trace["middle_I_sim_mA"], trace["signed_model_offset_units"], grip(trace)), strict=True):
            ax.plot(trace["time_s"], signal, color=color, linewidth=1.75, linestyle=line, label=label)
    for ax in axes:
        ax.axvspan(0.55, 0.95, color="#ddebf1", alpha=0.48, zorder=0)
    axes[1].axhline(0, linewidth=0.8, color="#73808a")
    axes[1].text(0.985, 0.96, "+ closes", transform=axes[1].transAxes, ha="right", va="top", color=CLOSE_COLOR, fontsize=10)
    axes[1].text(0.985, 0.07, "- opens", transform=axes[1].transAxes, ha="right", color=OPEN_COLOR, fontsize=10)
    axes[2].set_xlim(0, SIGN_DURATION_S)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.115, 0.934), ncol=3, frameon=False)
    fig.savefig(SIGN_PNG, dpi=165, facecolor=fig.get_facecolor())
    plt.close(fig)


def draw_sweep(bypass, traces, summary):
    plt, fig, axes = plot_setup("WA100 A4b / Grip force during a 10 to 30 N overload",
                                ("Grip normal (N)",) * 3, "Time since overload starts (s)")
    base_time = bypass["time_s"] - THIRTY_START_S
    for ax, (label, trace) in zip(axes, traces.items(), strict=True):
        time = trace["time_s"] - THIRTY_START_S
        ax.axvspan(OVERLOAD_RAMP_S, 1.2, color="#e7f0f5", alpha=0.66, zorder=0)
        ax.plot(time, grip(trace), color=OPEN_COLOR, linewidth=2.1, label="On, opening mapping")
        ax.plot(base_time, grip(bypass), color=OFF_COLOR, linewidth=1.3, linestyle="--", label="Off")
        ax.set_ylim(-0.06, 2.6)
        ax.text(0.98, 0.85, f"{label} mA protection", transform=ax.transAxes, ha="right", fontsize=11, color="#163447")
        outcome = summary["cases"][label]
        delta = outcome["enabled_minus_off_ramp_mean_N"]
        delta_text = "0.000" if abs(delta) < 0.0005 else f"{delta:+.3f}"
        ax.text(0.98, 0.63, f"Ramp mean on - off {delta_text} N", transform=ax.transAxes, ha="right",
                fontsize=9, color=OPEN_COLOR)
        ax.text(0.97, 0.16, "30 N applied", transform=ax.transAxes, ha="right", color="#486477", fontsize=9)
    axes[-1].set_xlim(0, 1.2)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.115, 0.934), ncol=2, frameon=False)
    fig.savefig(SWEEP_PNG, dpi=165, facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    xml, assets, pieces = hand_and_displacement()
    hand = mj.MjModel.from_xml_string(xml, assets)
    center, quat = pickup_geometry(hand)
    fixture = mj.MjModel.from_xml_string(contact_scene(xml, center=center, quat=quat, moving_wrist=True), assets)
    bodies = pieces + (CUBE_DISPLACEMENT,)
    signs, sign_traces = sign_trial(hand, fixture, bodies)
    limits, (bypass, load_traces) = sweep(fixture, bodies)
    draw_sign(sign_traces)
    draw_sweep(bypass, load_traces, limits)
    checks = {"offset_sign": signs, "nominal_trigger_forces": nominal_thresholds(), "overload": limits}
    report = {
        "schema_version": 1, "status": "pass" if all(value["status"] == "pass" for value in checks.values()) else "fail",
        "scope": "WA100 MuJoCo 实验，力与电流均为仿真结果。",
        "mujoco_version": mj.__version__, "hand_model_sha256": sha(MODEL),
        "sample_step_s": fixture.opt.timestep, "time_origin_after_lift_s": AFTER_LIFT_S,
        "figures": {p.stem: {"path": p.name, "sha256": sha(p)} for p in (SIGN_PNG, SWEEP_PNG)},
        "checks": checks,
    }
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    for name, check in checks.items():
        print(f"[{check['status'].upper()}] {name}")
    print(f"{report['status'].upper()} | {REPORT}")
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
