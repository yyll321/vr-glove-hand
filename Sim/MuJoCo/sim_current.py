"""WA100 output-side motor current and repeatable fingertip load trials."""

from copy import copy
import csv
from dataclasses import dataclass, replace
from hashlib import sha256
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import mujoco as mj
import numpy as np


DEFAULT_KT_N = 0.35
RUN_SECONDS = 5.0
STEADY_SECONDS = 0.5
LOAD_RAMP_SECONDS = 0.6
CLOSE_RAMP_SECONDS = 3.0
TIP_OFFSET_M = 0.030
MID = "Middle_Finger_J1"
OPPOSITION = "Thumb_J1"
BALANCE_TOL_NM = 1e-8
THUMB_TOL_NM = 0.001
ZERO_TORQUE = np.zeros(3)


@dataclass(frozen=True)
class Trial:
    name: str
    title: str
    joint: str
    distal_body: str
    target_deg: float
    force_N: float
    kp: float | None = None


NO_LOAD = Trial("0N", "Middle finger / no load", MID, "Middle_Finger_L2", 89.0, 0.0)
LOADED = replace(NO_LOAD, name="10N", title="Middle finger / 10 N", force_N=10.0)
THUMB = Trial("thumb-5N", "Thumb opposition / 5 N", OPPOSITION, "Thumb_L3", 75.0, 5.0)
TRIALS = (
    NO_LOAD,
    LOADED,
    THUMB,
    replace(LOADED, name="10N-kp5", title="Middle finger / 10 N / kp 5", kp=5.0),
    replace(LOADED, name="10N-kp15", title="Middle finger / 10 N / kp 15", kp=15.0),
)


class MotorReadout:
    """Map eleven joint DOFs to the six WA100 motor output shafts."""

    def __init__(self, model, kt_n=DEFAULT_KT_N):
        if not math.isfinite(kt_n) or kt_n <= 0:
            raise ValueError("Kt_N must be finite and positive")
        if (model.nu, model.nv, model.neq) != (6, 11, 5):
            raise ValueError("WA100 current readout expects six drives, eleven DOFs and five equalities")
        if np.any(model.actuator_trntype != mj.mjtTrn.mjTRN_JOINT):
            raise ValueError("WA100 current readout expects direct joint drives")
        if np.any(model.jnt_type != mj.mjtJoint.mjJNT_HINGE):
            raise ValueError("WA100 current readout expects scalar hinge DOFs")
        if np.any(model.actuator_gear[:, 0] != 1.0):
            raise ValueError("WA100 current readout expects the direct output-side transmission")

        self.kt_n = kt_n
        self.joints = model.actuator_trnid[:, 0].copy()
        self.dofs = model.jnt_dofadr[self.joints].copy()
        if len(set(self.dofs)) != model.nu:
            raise ValueError("Each WA100 motor must have its own driven joint")
        self.names = tuple(model.joint(int(joint)).name for joint in self.joints)
        self.projection = np.eye(model.nv)[:, self.dofs]
        self.followers = {}
        for eq_id, eq_type in enumerate(model.eq_type):
            follower, driver = map(int, (model.eq_obj1id[eq_id], model.eq_obj2id[eq_id]))
            ratio = float(model.eq_data[eq_id, 1])
            if (eq_type != mj.mjtEq.mjEQ_JOINT or driver not in self.joints
                    or follower in self.joints or follower in self.followers
                    or not model.eq_active0[eq_id]
                    or ratio == 0 or np.any(model.eq_data[eq_id, 2:5] != 0)):
                raise ValueError("WA100 current readout expects five enabled linear follower joints")
            motor = self.names.index(model.joint(driver).name)
            self.projection[model.jnt_dofadr[follower], motor] = ratio
            self.followers[follower] = motor

    def currents(self, data):
        torque = data.qfrc_actuator[self.dofs].copy()
        return torque, np.abs(torque) / self.kt_n

    def follower_friction(self, model, data):
        # A scalar DOF friction row has unit Jacobian at its DOF address.
        rows = data.efc_type == mj.mjtConstraint.mjCNSTR_FRICTION_DOF
        friction = np.bincount(data.efc_id[rows], weights=data.efc_force[rows], minlength=model.nv)
        return friction @ self.projection - friction[self.dofs]

    def deadband(self, model, tracking_deg):
        kp = model.actuator_gainprm[:, 0]
        if np.any(kp <= 0) or not np.isfinite(kp).all():
            raise ValueError("The WA100 position gains must be finite and positive")
        local = np.rad2deg(model.dof_frictionloss[self.dofs] / kp)
        total = np.rad2deg((model.dof_frictionloss @ np.abs(self.projection)) / kp)
        return {
            "friction_deadband_deg": dict(zip(self.names, local.tolist(), strict=True)),
            "effective_friction_deadband_deg": dict(zip(self.names, total.tolist(), strict=True)),
            "combined_deadband_upper_bound_deg": float(max(total)),
            "a1b_tracking_threshold_deg": tracking_deg,
            "interpretation": (
                f"{max(total):.3f}° 是当前五组主动轴与从动轴的摩擦折算上界，"
                f"{tracking_deg:.1f}° 是 A1b 空载跟踪门槛。"
                "A2 验收稳态力矩、电流和力臂的一致性。跟踪质量由独立的 A1b 指标评估。"
            ),
        }


@dataclass
class Sample:
    time_s: float
    target_deg: float
    actual_deg: float
    tip_m: np.ndarray
    force_N: np.ndarray
    load_torque_Nm: float
    geometric_torque_Nm: float
    bias_torque_Nm: float
    servo_torque_Nm: float
    balance_error_Nm: float
    active_limit_count: int
    torque_Nm: np.ndarray
    current_A: np.ndarray
    follower_friction_Nm: np.ndarray
    saturated: np.ndarray


def ramp(time_s, duration):
    s = min(time_s / duration, 1.0)
    return s * s * (3.0 - 2.0 * s)


class LoadedHand:
    """Use the same force and integration path for batch checks and the viewer."""

    def __init__(self, model, kt_n=DEFAULT_KT_N, *, apply_body_forces=None):
        self.model = model
        self.data = mj.MjData(model)
        self.motors = MotorReadout(model, kt_n)
        self.kp = model.actuator_gainprm[:, 0].copy()
        self.position_bias = model.actuator_biasprm[:, 1].copy()
        self.inertial_torque = np.empty(model.nv)
        self.apply_body_forces = apply_body_forces

    def reset(self, trial):
        self.trial = trial
        self.drive = self.motors.names.index(trial.joint)
        self.joint = int(self.motors.joints[self.drive])
        self.dof = int(self.motors.dofs[self.drive])
        self.body = self.model.body(trial.distal_body).id
        self.weights = self.motors.projection[:, self.drive]
        self.link_joints = np.flatnonzero(self.weights[self.model.jnt_dofadr])
        self.model.actuator_gainprm[:, 0] = self.kp
        self.model.actuator_biasprm[:, 1] = self.position_bias
        self.trial_kp = float(self.kp[self.drive]) if trial.kp is None else trial.kp
        self.model.actuator_gainprm[self.drive, 0] = self.trial_kp
        self.model.actuator_biasprm[self.drive, 1] = -self.trial_kp
        self.target_rad = math.radians(trial.target_deg)
        low, high = self.model.actuator_ctrlrange[self.drive]
        if not low <= self.target_rad <= high:
            raise ValueError(f"Trial {trial.name} target is outside its actuator limit")
        mj.mj_resetDataKeyframe(self.model, self.data, self.model.key("half").id)
        self.start = float(self.data.ctrl[self.drive])
        mj.mj_forward(self.model, self.data)

    def step(self):
        model, data = self.model, self.data
        # The first stage computes kinematics at the same t as the applied force and drive output.
        mj.mj_step1(model, data)
        time_s = data.time
        angle_rad = float(data.qpos[model.jnt_qposadr[self.joint]])
        speed = float(data.qvel[self.dof])
        y = data.xmat[self.body].reshape(3, 3)[:, 1]
        is_thumb = self.trial.joint == OPPOSITION
        tip = data.xpos[self.body] + TIP_OFFSET_M * (-y if is_thumb else y)
        lever = np.cross(data.xaxis[self.link_joints], tip - data.xanchor[self.link_joints])
        direction = -y
        if is_thumb:
            direction = -lever[0] / np.linalg.norm(lever[0])
        force = self.trial.force_N * ramp(time_s, LOAD_RAMP_SECONDS) * direction
        geometric_torque = float((lever @ force) @ self.weights[model.jnt_dofadr[self.link_joints]])
        data.qfrc_applied[:] = 0.0
        mj.mj_applyFT(model, data, force, ZERO_TORQUE, tip, self.body, data.qfrc_applied)
        tip_torque = float(data.qfrc_applied @ self.weights)
        if self.apply_body_forces is not None:
            self.apply_body_forces(data)
        target = self.start + (self.target_rad - self.start) * ramp(time_s, CLOSE_RAMP_SECONDS)
        data.ctrl[self.drive] = target
        servo_torque = self.trial_kp * (target - angle_rad) + model.actuator_biasprm[self.drive, 2] * speed
        mj.mj_step2(model, data)

        torque, current = self.motors.currents(data)
        low, high = model.actuator_forcerange.T
        saturated = model.actuator_forcelimited & ((torque <= low + 1e-9) | (torque >= high - 1e-9))
        mj.mj_mulM(model, data, self.inertial_torque, data.qacc)
        residual = (data.qfrc_actuator + data.qfrc_applied + data.qfrc_passive + data.qfrc_constraint
                    - data.qfrc_bias - self.inertial_torque)
        return Sample(
            time_s, math.degrees(target), math.degrees(angle_rad), tip, force,
            tip_torque, geometric_torque, float(data.qfrc_bias @ self.weights),
            float(servo_torque), float(np.max(np.abs(residual))),
            int(np.count_nonzero(data.efc_type == mj.mjtConstraint.mjCNSTR_LIMIT_JOINT)),
            torque, current, self.motors.follower_friction(model, data), saturated,
        )


def write_log(path, samples, names):
    common = ("time_s", "target_deg", "actual_deg", "tip_x_m", "tip_y_m", "tip_z_m",
              "force_x_N", "force_y_N", "force_z_N", "load_torque_Nm", "geometric_torque_Nm",
              "bias_torque_Nm", "servo_torque_Nm", "balance_error_Nm", "active_limit_count")
    per_motor = ((f"tau_drive_{name}_Nm", f"I_sim_{name}_A", f"follower_friction_{name}_Nm",
                  f"saturated_{name}") for name in names)
    header = (*common, *(field for fields in per_motor for field in fields))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            writer = csv.writer(out)
            writer.writerow(header)
            for row in samples:
                channels = zip(row.torque_Nm, row.current_A, row.follower_friction_Nm, row.saturated, strict=True)
                values = (row.time_s, row.target_deg, row.actual_deg, *row.tip_m, *row.force_N,
                          row.load_torque_Nm, row.geometric_torque_Nm, row.bias_torque_Nm,
                          row.servo_torque_Nm, row.balance_error_Nm, row.active_limit_count,
                          *(value for channel in channels for value in channel))
                writer.writerow(format(float(value), ".10g") for value in values)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(), "samples": len(samples)}


def run_trial(hand, trial, log_dir):
    hand.reset(trial)
    dt = hand.model.opt.timestep
    samples = [hand.step() for _ in range(round(RUN_SECONDS / dt))]
    if not np.allclose([row.time_s for row in samples], np.arange(len(samples)) * dt, rtol=0, atol=1e-9):
        raise RuntimeError(f"Trial {trial.name} has a discontinuity in simulation time")
    steady = samples[-round(STEADY_SECONDS / dt):]
    amps = np.stack([row.current_A for row in steady])
    coupled = np.stack([row.follower_friction_Nm for row in samples])
    torque = np.asarray([row.torque_Nm[hand.drive] for row in steady])
    expected_force = np.asarray([np.linalg.norm(row.force_N) for row in steady])
    geometry_error = max(abs(row.load_torque_Nm - row.geometric_torque_Nm) for row in samples)
    balance_error = max(row.balance_error_Nm for row in samples)
    servo_error = max(abs(row.torque_Nm[hand.drive] - row.servo_torque_Nm) for row in steady)
    warnings = int(hand.data.warning.number.sum())
    native_finite = all(np.isfinite(values).all() for values in (
        hand.data.qpos, hand.data.qvel, hand.data.qacc, amps, coupled, expected_force,
        (geometry_error, balance_error, servo_error),
    ))
    if not native_finite:
        raise RuntimeError(f"Trial {trial.name} contains a non-finite state or force")
    steady_limited = any(row.saturated[hand.drive] or row.active_limit_count for row in steady)
    passed = (native_finite and warnings == 0 and not steady_limited
              and np.allclose(expected_force, trial.force_N, rtol=0, atol=1e-9)
              and max(geometry_error, balance_error, servo_error) <= BALANCE_TOL_NM)
    mean_deg = float(np.mean([row.actual_deg for row in steady]))
    mean_torque = float(torque.mean())
    result = {
        "status": "pass" if passed else "fail",
        "test_channel": trial.joint,
        "load_N": trial.force_N,
        "direction": "opposes opposition axis tangentially" if trial.joint == OPPOSITION
        else "along distal phalanx toward its base",
        "tip_offset_m": TIP_OFFSET_M,
        "kp_Nm_per_rad": hand.trial_kp,
        "target_deg": trial.target_deg,
        "mean_actual_deg": mean_deg,
        "loaded_deflection_deg": trial.target_deg - mean_deg,
        "mean_drive_torque_Nm": mean_torque,
        "mean_servo_torque_Nm": float(np.mean([row.servo_torque_Nm for row in steady])),
        "mean_tip_torque_at_motor_Nm": float(np.mean([row.geometric_torque_Nm for row in steady])),
        "mean_projected_bias_torque_Nm": float(np.mean([row.bias_torque_Nm for row in steady])),
        "max_tip_projection_error_Nm": geometry_error,
        "max_dynamics_balance_error_Nm": balance_error,
        "max_steady_servo_error_Nm": servo_error,
        "steady_actuator_or_joint_limited": bool(steady_limited),
        "finite": bool(native_finite),
        "warning_count": warnings,
        "steps": len(samples),
        "step_s": dt,
        "steady_state_window_s": [RUN_SECONDS - STEADY_SECONDS, RUN_SECONDS],
        "channels": {
            name: {
                "mean_I_sim_A": float(amps[:, index].mean()),
                "min_I_sim_A": float(amps[:, index].min()),
                "max_I_sim_A": float(amps[:, index].max()),
                "peak_follower_friction_Nm": float(np.max(np.abs(coupled[:, index]))),
            }
            for index, name in enumerate(hand.motors.names)
        },
    }
    if log_dir is not None:
        result["log"] = write_log(log_dir / f"wa100-current-{trial.name}.csv", samples, hand.motors.names)
    return result


def evaluate_current(model, kt_n, tracking_deg, log_dir=None):
    hand = LoadedHand(copy(model), kt_n)
    deadband = hand.motors.deadband(model, tracking_deg)
    trials = {trial.name: run_trial(hand, trial, log_dir) for trial in TRIALS}
    idle, loaded, thumb = (trials[case.name] for case in (NO_LOAD, LOADED, THUMB))
    for row, limits in ((idle, (0.01, 0.05)), (loaded, (0.8, 0.9))):
        current = row["channels"][MID]["mean_I_sim_A"]
        row["accepted_current_range_A"] = list(limits)
        row["status"] = "pass" if row["status"] == "pass" and limits[0] <= current <= limits[1] else "fail"
    thumb_error = abs(thumb["mean_drive_torque_Nm"] + thumb["mean_tip_torque_at_motor_Nm"])
    thumb["thumb_drive_vs_tip_error_Nm"] = thumb_error
    thumb["thumb_torque_tolerance_Nm"] = THUMB_TOL_NM
    thumb["status"] = "pass" if (
        thumb["status"] == "pass" and thumb_error <= THUMB_TOL_NM
        and abs(thumb["mean_tip_torque_at_motor_Nm"]) > THUMB_TOL_NM
    ) else "fail"
    coverage = {}
    for name in hand.motors.names:
        row = thumb if name == OPPOSITION else idle
        current = row["channels"][name]["mean_I_sim_A"]
        passed = row["status"] == "pass" and (name == OPPOSITION or 0.01 <= current <= 0.05)
        coverage[name] = {
            "status": "pass" if passed else "fail",
            "trial": THUMB.name if name == OPPOSITION else NO_LOAD.name,
            "mean_I_sim_A": current,
            "criterion": "Opposes the independent fingertip moment within 0.001 N m" if name == OPPOSITION
            else "Mean current in [0.01, 0.05] A in the unloaded reference trial",
        }

    nominal_moment = LOADED.force_N * TIP_OFFSET_M
    tip_moment = abs(loaded["mean_tip_torque_at_motor_Nm"])
    drive_moment = abs(loaded["mean_drive_torque_Nm"])
    delta_percent = 100 * abs(tip_moment - drive_moment) / nominal_moment
    sensitivity = [{key: trials[name][key] for key in (
        "status", "kp_Nm_per_rad", "mean_actual_deg", "loaded_deflection_deg", "mean_drive_torque_Nm"
    )} for name in (LOADED.name, "10N-kp5", "10N-kp15")]
    deflections = [row["loaded_deflection_deg"] for row in sensitivity]
    paired_motors = {hand.motors.names[motor] for motor in hand.motors.followers.values()}
    coupled_peaks = {name: loaded["channels"][name]["peak_follower_friction_Nm"]
                     for name in hand.motors.names if name in paired_motors}
    coupled_observed = all(peak > 1e-9 for peak in coupled_peaks.values())
    passed = (all(row["status"] == "pass" for row in (*trials.values(), *coverage.values()))
              and deflections[0] > deflections[1] > deflections[2] > 0 and coupled_observed)
    return {
        "status": "pass" if passed else "fail",
        "kt_n_Nm_per_A": kt_n,
        "calibrated_on_hardware": False,
        "method": "输出端等效电流 I_sim = abs(qfrc_actuator[active_dof]) / Kt_N，每步保存六路。",
        "acceptance_scope": (
            "0.8–0.9 A 区间与 A1b 的 Kt_N=0.35 估计共用 10 N × 30 mm 和整手 5 A ÷ 6 的假设。"
            "本项验收只覆盖力矩与力臂的一致性。Kt_N 的数值需要独立的硬件辨识。"
        ),
        "fixed_wrist_base_mass_kg": float(model.body_mass[model.body("base_link").id]),
        "friction_transfer": {
            "method": "按 equality 拿到五组从动轴，取摩擦约束行并按 dq_follower/dq_drive 折算。",
            "observed_all_five_in_10N_trial": coupled_observed,
            "peak_follower_friction_at_drives_Nm": coupled_peaks,
            "pairs": {model.joint(joint).name: hand.motors.names[motor] for joint, motor in hand.motors.followers.items()},
        },
        **deadband,
        "torque_chain": {
            "assumed_kt_n_Nm_per_A": kt_n,
            "nominal_10N_times_30mm_Nm": nominal_moment,
            "actual_effective_tip_arm_m": tip_moment / LOADED.force_N,
            "mean_tip_moment_Nm": tip_moment,
            "mean_drive_moment_Nm": drive_moment,
            "mean_signed_bias_moment_Nm": loaded["mean_projected_bias_torque_Nm"],
            "motor_to_tip_difference_pct_of_nominal": delta_percent,
            "max_balance_error_Nm": loaded["max_dynamics_balance_error_Nm"],
            "conclusion": (
                f"在假定 Kt_N={kt_n:g} 下力矩链闭合，偏差 {delta_percent:.1f}%。"
                if loaded["status"] == "pass" else f"在假定 Kt_N={kt_n:g} 下，中指 10 N 工况未通过验收。"
            ),
            "difference_definition": (
                "偏差为指尖力矩幅值与驱动力矩幅值之差，按名义 0.300 N·m 归一化。"
                "该工况的差值来自助闭合的关节重力矩，动力学平衡残差另列。"
            ),
        },
        "kp_sensitivity": {
            "parameter_status": "pending_hardware_identification",
            "metric": "10 N 稳态下沉角 = 89° 命令角 − 实际稳态角。",
            "rows": sensitivity,
            "a4_impact": (
                "当前 kp=1.25 时约 13° 的持载下沉对实物伺服偏大，实际刚度待辨识。"
                "A4 若使用受载位姿、接触点或电流，刚度不确定性会通过关节角和接触力臂传入这些量。"
            ),
        },
        "channel_coverage": coverage,
        "trials": trials,
    }
