"""Instrument one archived aluminum-water case and its single low-friction comparison."""

import argparse
import csv
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

import u4_trials as u4
from u5_scan import write_csv
from u6_trials import window_samples
from u7_scene import ALUMINUM, FINGERS, commands_for, compile_variant, digest, rigid_bundle
from u7_trials import OUTPUT as U7, new_failures


OUTPUT = U7.parent / "U8"
CASE = ("A", ALUMINUM.name, "water")
LEVEL = 2
LOW_MU = 0.1
SIDE_COSINE = 0.1


def archived_trial(source):
    with (source / "trials.csv").open(encoding="utf-8", newline="") as stream:
        eligible = [row for row in csv.DictReader(stream) if
                    (row["grasp"], row["block"], row["environment"]) == CASE and
                    int(row["level"]) == LEVEL and row["success"] == "True"]
    return min(eligible, key=lambda row: int(row["repetition"]))


def friction_variant(bundle, mu):
    template, hand, cubes = bundle
    root = ET.fromstring(template.xml)
    for geom in root.iter("geom"):
        name = geom.get("name", "")
        if name == ALUMINUM.name or name.startswith("pad_"):
            old = geom.get("friction").split()
            old[0] = str(mu)
            geom.set("friction", " ".join(old))
    return compile_variant(root, template), hand, cubes


def replay(bundle, archived, offset, preshape, level, mu):
    records, samples = [], []
    potential = ALUMINUM.mass_kg * -bundle[0].model.opt.gravity[2]
    lift = float(archived["lift_command_m"])

    def observe(world, sample):
        if sample.phase not in ("grip", "lift", "hold"):
            return
        model, data = world.model, world.data
        target = world.block_ids[0]
        wrench = np.empty(6)
        parts = []
        for index, hit in enumerate(data.contact):
            first, second = hit.geom
            if target not in (first, second):
                continue
            mj.mj_contactForce(model, data, index, wrench)
            if wrench[0] <= 1e-10:
                continue
            other = first if second == target else second
            sign = 1.0 if second == target else -1.0
            axes = hit.frame.reshape(3, 3)
            n = sign * axes[0]
            reaction = sign * axes.T @ wrench[:3]
            normal_z = float(wrench[0] * n[2])
            source = "floor" if other == world.floor_id else model.geom(int(other)).name
            friction = float(hit.friction[0])
            if source.startswith("pad_") and not np.allclose(hit.friction[:2], mu, rtol=0, atol=1e-12):
                raise ValueError("The effective pad friction differs from the requested comparison")
            if source == "floor" and abs(friction - 0.6) > 1e-12:
                raise ValueError("The support-plane friction changed")
            parts.append({
                "mu_requested": mu, "phase": sample.phase, "time_s": sample.time_s, "surface": source,
                "nx": float(n[0]), "ny": float(n[1]), "nz": float(n[2]), "normal_n": float(wrench[0]),
                "normal_z_n": normal_z, "tangent_z_n": float(reaction[2] - normal_z), "friction": friction,
                "tangent_z_upper_n": friction * float(wrench[0]) * float(np.sqrt(max(0.0, 1-n[2]**2))),
            })
        records.extend(parts)
        pads = [row for row in parts if row["surface"].startswith("pad_")]
        joint = model.joint(ALUMINUM.name + "_free")
        dof = joint.dofadr[0]
        samples.append({
            "mu_requested": mu, "phase": sample.phase, "time_s": sample.time_s, "cube_z_m": sample.position[2],
            "cube_vz_m_s": float(data.qvel[dof+2]), "on_floor": sample.on_plane,
            "pad_normal_sum_n": sum(row["normal_n"] for row in pads),
            "pad_normal_z_n": sum(row["normal_z_n"] for row in pads),
            "pad_tangent_z_n": sum(row["tangent_z_n"] for row in pads),
            "pad_tangent_z_upper_n": sum(row["tangent_z_upper_n"] for row in pads),
            "nonpad_contact_z_n": sum(row["normal_z_n"] + row["tangent_z_n"] for row in parts if row not in pads),
            "fluid_z_n": float(data.qfrc_applied[dof+2]), "weight_air_n": float(potential),
        })

    metrics, states = u4.run_trial(("water", 0, int(archived["repetition"]), offset), model_bundle=bundle,
                                  preshape_degrees=preshape, grip_degrees=level["command_deg"],
                                  lift_m=lift, sample_observer=observe)
    windows, _ = window_samples(states, bundle[0].pick_wrist[0][1] + lift)
    preload = np.array([sum(row.normals_n) for row in windows["preload"]])
    forces = np.array([sum(row.normals_n) for row in windows["hold"]])
    selected = [row for row in samples if row["phase"] == "hold"]
    assert len(selected) == 165
    pad_records = [row for row in records if row["phase"] == "hold" and row["surface"].startswith("pad_")]

    def average(key):
        return float(np.mean([row[key] for row in selected]))

    by_finger = {}
    for finger in FINGERS[:3]:
        rows = [row for row in pad_records if row["surface"] == "pad_" + finger]
        load = sum(row["normal_n"] for row in rows)
        up = sum(row["normal_n"] for row in rows if row["nz"] >= SIDE_COSINE)
        down = sum(row["normal_n"] for row in rows if row["nz"] <= -SIDE_COSINE)
        by_finger[finger] = {
            "mean_normal_n": load / len(selected),
            "weighted_up_side_down_fraction": [up/load, (load-up-down)/load, down/load] if load else None,
            "mean_normal_z_n": sum(row["normal_z_n"] for row in rows) / len(selected),
            "mean_tangent_z_n": sum(row["tangent_z_n"] for row in rows) / len(selected),
        }
    result = {
        "scene_sha256": digest(bundle[0].xml), "mu": mu, "success": not new_failures(metrics),
        "failure_reasons": new_failures(metrics), "minimum_hold_rise_m": metrics["minimum_hold_rise_m"],
        "peak_rise_m": metrics["peak_rise_m"], "hold_s": metrics["hold_s"],
        "max_hold_motion_relative_to_wrist_m": metrics["max_hold_motion_relative_to_wrist_m"],
        "max_rotation_lift_hold_deg": metrics["max_rotation_lift_hold_deg"],
        "preload_mean_n": float(preload.mean()), "hold_mean_n": float(forces.mean()), "hold_min_n": float(forces.min()),
        "required_mean_support_z_n": float(potential) - average("fluid_z_n"),
        "mean_pad_normal_sum_n": average("pad_normal_sum_n"), "mean_pad_normal_z_n": average("pad_normal_z_n"),
        "mean_pad_tangent_z_n": average("pad_tangent_z_n"), "mean_pad_tangent_z_upper_n": average("pad_tangent_z_upper_n"),
        "mean_nonpad_contact_z_n": average("nonpad_contact_z_n"),
        "hold_floor_fraction": float(np.mean([row["on_floor"] for row in selected])),
        "hold_force_balance_error_n": average("pad_normal_z_n") + average("pad_tangent_z_n") +
                                    average("nonpad_contact_z_n") + average("fluid_z_n") - float(potential),
        "hold_force_by_finger": by_finger,
    }
    return result, records, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=U7 / "rigid")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    evidence = args.output / "aluminum_contact.json"
    lock = args.output / "aluminum_contact_started.json"
    if evidence.exists() or lock.exists():
        raise FileExistsError("The single comparison has already been started or recorded.")
    archived = archived_trial(args.archive)
    bounds = np.array(u4.START_TOLERANCE)
    repetition = int(archived["repetition"])
    offset = np.random.default_rng(u4.SEED).uniform(-bounds, bounds, size=(repetition, 3))[-1]
    assert np.allclose([1000*offset[0], 1000*offset[1], offset[2]],
                       [float(archived[k]) for k in ("start_x_mm", "start_y_mm", "start_yaw_deg")], atol=1e-12, rtol=0)
    preshape, levels = commands_for(*CASE[:2])
    bundle = rigid_bundle(*CASE[:2])
    level = levels[LEVEL-1]
    baseline, original_contacts, original_steps = replay(bundle, archived, tuple(offset), preshape, level, 0.6)
    for key in ("minimum_hold_rise_m", "max_hold_motion_relative_to_wrist_m", "max_rotation_lift_hold_deg",
                "preload_mean_n", "hold_mean_n", "hold_min_n", "hold_s"):
        if not np.isclose(baseline[key], float(archived[key]), rtol=0, atol=1e-8):
            raise ValueError(f"Archived {key} did not replay exactly")
    assert baseline["success"]
    args.output.mkdir(parents=True, exist_ok=True)
    perturb = friction_variant(bundle, LOW_MU)
    lock.write_text(json.dumps({"repetition": repetition, "mu": LOW_MU, "level": LEVEL}, indent=2)+"\n", encoding="utf-8")
    comparison, low_contacts, low_steps = replay(perturb, archived, tuple(offset), preshape, level, LOW_MU)
    old_report = json.loads((args.archive / "report.json").read_text(encoding="utf-8"))
    group = old_report["groups"]["/".join(CASE)]
    scan = group["fit"]["f_crit_preload_n"]["estimate"]
    response = {
        "status": "single_comparison_complete", "group": "/".join(CASE), "level": LEVEL, "repetition": repetition,
        "baseline_matches_archive": True, "baseline_replay": baseline, "low_friction_comparison": comparison,
        "directly_observed_kinematic_successes_at_level": group["levels"][LEVEL-1]["successes"],
        "scan_preload_f_crit_n": scan, "scan_preload_times_mu_n": 0.6*scan,
        "level_preload_n": group["levels"][LEVEL-1]["preload_mean_n"],
        "apparent_weight_n": old_report["weight_checks"]["/".join(CASE[:2])]["water"][ALUMINUM.name]["expected_n"],
        "normal_direction_definition": "force on aluminum, vertical component positive up",
        "up_side_down_boundary_abs_nz": SIDE_COSINE,
    }
    write_csv(args.output / "aluminum_contact_vectors.csv", original_contacts + low_contacts)
    write_csv(args.output / "aluminum_contact_balance.csv", original_steps + low_steps)
    evidence.write_text(json.dumps(response, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(json.dumps(response, ensure_ascii=False))


if __name__ == "__main__":
    main()
