"""Steel lift, contact sensor range, and absolute drag checks for the A3 model."""

import math
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from sim_current import ramp
from underwater import (
    ABS_CUBE, CUBE_DISPLACEMENT, Cube, PAD_RADIUS, PADS, SLIDING_FRICTION, WATER_DENSITY,
    StillWater, contact_scene, pad_center, pickup_geometry, touch_normals,
)
from verify_underwater import (
    evaluate_static, result, run_lift, stationary, vertical_contact_force,
)


STEEL = Cube("steel_cube", 0.037, 7850.0)
STEEL_PINCH_DEG = (53.5, 54.0, 0.0, 60.0, 0.0, 0.0)
STEEL_GRIP_DEG = (57.5, 52.0, 0.0, 64.0, 0.0, 0.0)
NORMAL_LOADS_N = (0.1, 1.0, 5.0, 10.0)
DRAG_TEST_SPEED_M_S = 0.2


def steel_lift(xml, assets, hand, pieces):
    center, quat = pickup_geometry(hand, STEEL_PINCH_DEG)
    scene = contact_scene(xml, center=center, quat=quat, block=STEEL, moving_wrist=True)
    model = mj.MjModel.from_xml_string(scene, assets)
    trial, _ = run_lift(model, pieces + (STEEL.displacement,), SLIDING_FRICTION,
                        block=STEEL, pinch_deg=STEEL_PINCH_DEG, grip_deg=STEEL_GRIP_DEG)
    apparent = STEEL.side_m**3 * (STEEL.density_kg_m3 - WATER_DENSITY) * -model.opt.gravity[2]
    normals = trial["prelift_tip_normals_N"]
    vertical_friction_estimate = SLIDING_FRICTION * (normals["thumb"] + normals["middle"])
    valid = trial["finite"] and trial["warnings"] == 0 and min(normals["thumb"], normals["middle"]) > 0.1
    return result(valid, material="structural steel", side_m=STEEL.side_m,
                  density_kg_m3=STEEL.density_kg_m3, mass_kg=STEEL.mass_kg, apparent_weight_N=float(apparent),
                  density_source="https://www.bd.gov.hk/doc/en/resources/codes-and-references/code-and-design-manuals/SUOS2011.pdf",
                  sliding_friction_estimate=SLIDING_FRICTION, coarse_prelift_friction_budget_N=vertical_friction_estimate,
                  grip_held=trial["held"], pinch_pose_deg=list(STEEL_PINCH_DEG),
                  grip_command_deg=list(STEEL_GRIP_DEG), trial=trial)


def sensor_linearity(xml, assets, pieces):
    scene = ET.fromstring(contact_scene(xml, guided=True))
    # A rigid calibration mount isolates the touch channels from the soft position servos.
    scene.remove(scene.find("actuator"))
    scene.remove(scene.find("equality"))
    palm = scene.find("./worldbody/body[@name='base_link']")
    for body in palm.iter("body"):
        for joint in body.findall("joint"):
            body.remove(joint)
    for geom in palm.iter("geom"):
        if geom.get("name", "").startswith("pad_"):
            geom.set("solref", "0.004 1")
    model = mj.MjModel.from_xml_string(ET.tostring(scene, encoding="unicode"), assets)
    cube = model.body(ABS_CUBE.name).id
    block_geom = model.geom(ABS_CUBE.name).id
    guide_dof = model.jnt_dofadr[model.joint("weighing_guide").id]
    pads = {finger: model.geom(f"pad_{finger}").id for finger in PADS}
    static_data = mj.MjData(model)
    mj.mj_forward(model, static_data)
    apparent = float(ABS_CUBE.side_m**3 * (ABS_CUBE.density_kg_m3 - WATER_DENSITY) * -model.opt.gravity[2])
    channels = {}
    for finger, pad in pads.items():
        for other in pads.values():
            model.geom_contype[other] = int(other == pad)
            model.geom_conaffinity[other] = 2 * int(other == pad)
        model.body_pos[cube] = pad_center(static_data, model, finger) + (0, 0, PAD_RADIUS + ABS_CUBE.side_m / 2 + 0.001)
        rows = []
        for target in NORMAL_LOADS_N:
            data = mj.MjData(model)
            water = StillWater(model, pieces + (CUBE_DISPLACEMENT,))

            def press(sample):
                sample.qfrc_applied[guide_dof] -= (target - apparent) * ramp(sample.time, 0.3)

            def measure(sample):
                readings = touch_normals(sample)
                other_max = max(force for name, force in readings.items() if name != finger)
                return readings[finger], vertical_contact_force(model, sample, block_geom, pad), other_max

            observed, reference, crosstalk = map(float, evaluate_static(model, data, water, measure, apply_external=press))
            error = abs(observed - target) / target
            rows.append(result(stationary(model, data, cube) and error < 0.02 and abs(observed - reference) < 1e-5
                               and crosstalk < 1e-6,
                               reference_N=target, touch_N=observed, solver_normal_N=reference, relative_error=error))
        fitted = np.asarray([row["touch_N"] for row in rows])
        slope, intercept = map(float, np.polyfit(NORMAL_LOADS_N, fitted, deg=1))
        residual = fitted - (slope * np.asarray(NORMAL_LOADS_N) + intercept)
        r2 = 1.0 - float(np.sum(residual**2) / np.sum((fitted - fitted.mean())**2))
        channels[finger] = result(all(row["status"] == "pass" for row in rows) and np.all(np.diff(fitted) > 0),
                                  points=rows, slope=slope, intercept_N=intercept, r_squared=r2,
                                  max_relative_error=max(row["relative_error"] for row in rows))
    return result(all(row["status"] == "pass" for row in channels.values()), approach=(
        "竖直无驱动导向上的 ABS 水下表观重量与外施力相加。逐个指尖用刚性校准架，水平底面压指尖。"
        "校准接触时间常数 0.004 s。所涉量程为 MuJoCo 触觉通道。"),
        points_N=list(NORMAL_LOADS_N), channels=channels)


def check_absolute_drag(xml, assets, pieces):
    model = mj.MjModel.from_xml_string(contact_scene(xml, center=(0.18, 0, 0.25)), assets)
    data = mj.MjData(model)
    cube = model.body(ABS_CUBE.name).id
    dof = model.jnt_dofadr[model.joint("cube_free").id]
    data.qvel[dof] = DRAG_TEST_SPEED_M_S
    mj.mj_step1(model, data)
    water = StillWater(model, pieces + (CUBE_DISPLACEMENT,))
    water.apply(data)
    mj.mj_forward(model, data)
    area = ABS_CUBE.side_m**2
    expected = 0.5 * WATER_DENSITY * CUBE_DISPLACEMENT.drag_coefficient * area * DRAG_TEST_SPEED_M_S**2
    measured = -float(model.body_mass[cube] * data.qacc[dof])
    relative = abs(measured - expected) / expected
    return result(relative < 0.01 and data.ncon == 0 and math.isfinite(measured),
                  source="自由 ABS 方块沿水平轴未接触时的 m·a_x，绝对值与 ½ρCdAv² 对照。",
                  speed_m_s=DRAG_TEST_SPEED_M_S, density_kg_m3=WATER_DENSITY,
                  cd_estimate=CUBE_DISPLACEMENT.drag_coefficient, projected_area_m2=area,
                  expected_drag_N=expected, measured_drag_N=measured, relative_error=relative)
