"""Compare U7 with the archived acceptance rule and test the fixed weight law."""

import argparse
from pathlib import Path
import json

from u5_scan import write_csv
from u6_stats import interval
from u7_history import counts, file_hash, historical_rows, json_file
from u7_scene import ABS_CUBE, ALUMINUM, SOFT_PLAN, STEEL
from u7_trials import METRICS, OUTPUT, analyze, fixture_conditions, read_trials


FLOOR_N = 2.25
SLOPE = 4.81
KNEE_N = FLOOR_N / SLOPE


def levels_steel(new_rows, historical):
    result = []
    for grasp, card in (("A", "U5"), ("B", "U6")):
        for medium in ("air", "water"):
            for level in range(1, 9):
                def same_cell(row):
                    return (row["grasp"], row["block"], row["environment"], row["level"]) == (
                        grasp, STEEL.name, medium, level)

                old = [row for row in historical if row["card"] == card and same_cell(row)]
                raised = {row["repetition"]: row for row in new_rows if same_cell(row)}
                paired = [raised[r["repetition"]] for r in old]
                if not all(x[k] == y[k] for x, y in zip(old, paired, strict=True)
                           for k in ("start_x_mm", "start_y_mm", "start_yaw_deg")):
                    raise ValueError("The historical and new steel rows do not have identical offsets")
                original, replay, all_new = counts(old), counts(paired), counts(list(raised.values()))
                result.append({
                    "grasp": grasp, "environment": medium, "level": level,
                    "matched_n": original["n"], "n_140": all_new["n"],
                    "old124_old_rule": original["old_successes"], "old124_new_rule": original["new_successes"],
                    "new140_old_rule_matched": replay["old_successes"], "new140_new_rule_matched": replay["new_successes"],
                    "new140_old_rule_all": all_new["old_successes"], "new140_new_rule_all": all_new["new_successes"],
                    "benefit_of_new_rule_at_124": original["new_successes"]-original["old_successes"],
                    "benefit_of_higher_command_with_new_rule_matched": replay["new_successes"]-original["new_successes"],
                    "new140_new_rule_and_prelift_slip_below_5mm": sum(
                        row["success"] and row["max_lift_hold_shift_from_grip_m"] < 0.005 for row in raised.values()),
                })
    return result


def weight_model(rigid, history):
    points = {}
    for name, group in rigid["groups"].items():
        g, b, m = name.split("/")
        force = group["fit"]["f_crit_hold_min_n"]
        weight = rigid["weight_checks"][f"{g}/{b}"][m][b]["expected_n"]
        ci = force["ci95"]
        value = force["estimate"]
        predicted = max(FLOOR_N, SLOPE*weight)
        qualified = ci is not None and ci[0] > FLOOR_N
        points[name] = {
            "weight_n": weight, "fixed_model_n": predicted, "hold_minimum_threshold_n": force,
            "weight_branch_by_fixed_model": weight > KNEE_N,
            "observed_ci_above_floor": qualified,
            "difference_measured_minus_fixed_n": value - predicted if value is not None else None,
            "fixed_model_inside_ci95": ci[0] <= predicted <= ci[1] if ci else None,
            "k_estimate": value / weight if qualified else None,
            "k_ci95": [ci[0]/weight, ci[1]/weight] if qualified else None,
            "k_4_81_inside_ci95": ci[0] <= SLOPE*weight <= ci[1] if qualified else None,
        }
    bounds = {}
    source = rigid["weight_checks"]["A/" + ALUMINUM.name]
    for grasp in ("A", "B"):
        abs_fit = history["groups"][f"U6/{grasp}/{ABS_CUBE.name}/air"]["critical"]["new"]["f_crit_hold_min_n"]
        abs_weight = source["air"][ALUMINUM.name]["expected_n"] * (ABS_CUBE.density_kg_m3 / ALUMINUM.density_kg_m3)
        al_water = points[f"{grasp}/{ALUMINUM.name}/water"]
        abs_ci = abs_fit["ci95"]
        if abs_ci and abs_ci[0] <= FLOOR_N <= abs_ci[1] and al_water["observed_ci_above_floor"]:
            bounds[grasp] = [abs_weight, al_water["weight_n"]]
        else:
            bounds[grasp] = None
    return {"floor_n": FLOOR_N, "k_fixed": SLOPE, "fixed_knee_n": KNEE_N,
            "points": points, "observational_transition_bracket_n_by_grasp": bounds}


def soft_comparison(rigid, soft, current, soft_rows, plan):
    if not plan["engineering_gate"]["pass"]:
        return {"status": "gate_unmet", "engineering_gate": plan["engineering_gate"]}
    rigid_name = "B/abs_cube/water"
    soft_name = "soft/abs_cube/water"
    rb, sb = rigid["groups"][rigid_name], soft["groups"][soft_name]
    rv = rb["fit"]["f_crit_preload_n"]["estimate"]
    sv = sb["fit"]["f_crit_preload_n"]["estimate"]
    _, rigid_draws = analyze([r for r in current if r["grasp"] == "B" and r["block"] == ABS_CUBE.name],
                             [("B", ABS_CUBE.name, "water")])
    _, soft_draws = analyze(soft_rows, fixture_conditions("soft"))
    compare = interval(sv-rv if sv is not None and rv is not None else None, soft_draws[soft_name]-rigid_draws[rigid_name])
    return {
        "status": "complete", "engineering_gate": plan["engineering_gate"],
        "mechanical_soft_minus_rigid_preload_n": compare,
        "mechanical_soft_preload_n": sv, "mechanical_rigid_preload_n": rv,
        "points_qualified_soft_preload_n": sb["points_qualified_fit"]["f_crit_preload_n"],
        "qualified_soft_trials": sum(r["points_qualified"] for r in soft_rows),
        "qualified_and_successful_soft_trials": sum(r["points_qualified"] and r["success"] for r in soft_rows),
        "maximum_simultaneous_all_three_fraction": max(row["hold_all_fingers_three_points_fraction"] for row in sb["levels"]),
        "maximum_individual_hold_compression_mm": 1000*max(r["hold_layer_compression_m"] for r in soft_rows),
    }


def flatten_critical(groups):
    rows = []
    for name, info in groups.items():
        cases = [("kinematics", info["fit"]), ("legacy", info["old_rule_fit"])]
        if "points_qualified_fit" in info:
            cases.append(("kinematics_and_five_multipoint_pads", info["points_qualified_fit"]))
        for rule, fit in cases:
            row = {"group": name, "rule": rule, "status": fit["status"]}
            for metric in METRICS:
                quantity = fit[metric]
                row[metric] = quantity["estimate"]
                row[metric + "_ci_low"], row[metric + "_ci_high"] = quantity["ci95"] or (None, None)
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--history-logs", type=Path, default=OUTPUT.parent)
    args = parser.parse_args()
    output = args.output
    history = json_file(output / "history.json")
    rigid = json_file(output / "rigid" / "report.json")
    plan = json_file(SOFT_PLAN)
    if history["trials"] != 1320 or rigid["trials"] != 1440:
        raise ValueError("Expected the full U4–U6 review and U7 rigid trial set")
    historical = historical_rows(args.history_logs)
    new = read_trials(output / "rigid" / "trials.csv")
    steel = levels_steel(new, historical)
    if plan["engineering_gate"]["pass"]:
        soft = json_file(output / "soft" / "report.json")
        soft_rows = read_trials(output / "soft" / "trials.csv")
        if len(soft_rows) != 160 or soft["trials"] != 160:
            raise ValueError("Expected the complete U7 soft-layer scan")
    else:
        soft, soft_rows = None, []
    weight = weight_model(rigid, history)
    envelope = soft_comparison(rigid, soft, new, soft_rows, plan)
    latest_steel = next(row for row in steel if row["grasp"] == "B" and row["environment"] == "air" and row["level"] == 8)
    pred2 = {}
    for grasp in ("A", "B"):
        name = f"{grasp}/{ALUMINUM.name}/air"
        value = rigid["groups"][name]["fit"]["f_crit_preload_n"]["estimate"]
        pred2[grasp] = {"estimate_n": value, "within_1_5_to_2_5": 1.5 <= value <= 2.5 if value is not None else None}
    ref = history["groups"][f"U6/A/{ABS_CUBE.name}/water"]["critical"]["new"]["f_crit_preload_n"]["estimate"]
    if soft:
        sv = envelope["points_qualified_soft_preload_n"]["estimate"]
        ci = envelope["mechanical_soft_minus_rigid_preload_n"]["ci95"]
        closer = abs(sv-ref) if sv is not None and ref is not None else None
        pred3 = {"soft_mechanical_ci_below_rigid": ci[1] < 0 if ci else None,
                 "soft_mechanical_and_points_distance_to_rejudged_A_n": closer,
                 "within_0_5_n": closer <= 0.5 if closer is not None else None}
    else:
        pred3 = {"status": "no_scan_due_to_unmet_point_gate"}
    groups = rigid["groups"] | (soft["groups"] if soft else {})
    result = {
        "status": "complete", "historical_trajectories_rejudged": len(historical), "total_dynamic_trials": len(new)+len(soft_rows),
        "predictions": {
            "steel_B_air_level_8_at_least_15": latest_steel["new140_new_rule_all"] >= 15,
            "aluminum_air_critical_preload": pred2, "abs_soft": pred3,
        },
        "steel_criteria_comparison": steel, "weight_model": weight, "abs_soft_comparison": envelope,
        "rejudged_abs_A_water_reference_n": ref, "groups": groups,
        "historical_abs_water_air_preload_contrast": history["u6_abs_water_air_preload_contrast"],
        "source_sha256": {str(path.relative_to(output)): file_hash(path) for path in
                          [output/"history.json", output/"rigid"/"report.json"] + ([output/"soft"/"report.json"] if soft else [])},
    }
    write_csv(output / "steel_criteria_by_level.csv", steel)
    write_csv(output / "critical.csv", flatten_critical(groups))
    (output / "report.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(json.dumps(result["predictions"], ensure_ascii=False))


if __name__ == "__main__":
    main()
