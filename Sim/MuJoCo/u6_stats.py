"""Bias-reduced logistic fits and paired-start bootstrap for U6."""

from collections import Counter
import math

import numpy as np


BOOTSTRAP_SEED = 20261131
BOOTSTRAP_N = 1000
MIN_FINITE_FRACTION = 0.975
REPEATS = 20


def sigmoid(logit):
    return 1 / (1 + np.exp(-np.clip(logit, -35, 35)))


def firth_logistic(x, successes, repeats):
    """Fit a binomial intercept and slope with the Jeffreys information penalty."""
    design = np.column_stack((np.ones(len(x)), x))
    total = successes.sum()
    beta = np.array([math.log((total + 0.5) / (len(x) * repeats - total + 0.5)), 0.0])

    def evaluate(coefficients):
        linear = design @ coefficients
        probability = sigmoid(linear)
        weight = repeats * probability * (1 - probability)
        information = (design.T * weight) @ design
        penalty = np.linalg.slogdet(information)[1] / 2
        likelihood = np.sum(successes * linear - repeats * np.logaddexp(0, linear))
        return likelihood + penalty, probability, weight, information

    for _ in range(120):
        score, probability, weight, information = evaluate(beta)
        inverse = np.linalg.inv(information)
        hat = weight * np.sum((design @ inverse) * design, axis=1)
        modified_score = design.T @ (successes - repeats * probability + hat * (0.5 - probability))
        shift = inverse @ modified_score
        if np.max(np.abs(shift)) < 1e-8:
            return beta
        for backtrack in range(20):
            proposal = beta + shift * 0.5**backtrack
            if evaluate(proposal)[0] >= score - 1e-13:
                beta = proposal
                break
        else:
            if np.max(np.abs(shift)) < 1e-5:
                return beta
            raise ArithmeticError("The Firth likelihood failed to improve")
    if np.max(np.abs(shift)) < 1e-5:
        return beta
    raise ArithmeticError("The Firth logistic fit did not converge")


def threshold(d, successes, repeats, beta):
    center, scale = (d[0] + d[-1]) / 2, (d[-1] - d[0]) / 2
    if not (np.any(successes < repeats / 2) and np.any(successes >= repeats / 2)) or beta[1] <= 1e-9:
        return None
    value = center - scale * beta[0] / beta[1]
    return float(value) if d[0] <= value <= d[-1] else None


def interval(estimate, bootstrap):
    finite = np.asarray(bootstrap)[np.isfinite(bootstrap)]
    coverage = len(finite) / len(bootstrap)
    valid = estimate is not None and coverage >= MIN_FINITE_FRACTION
    return {"estimate": estimate,
            "ci95": np.percentile(finite, [2.5, 97.5], method="linear").tolist() if valid else None,
            "bootstrap_valid_fraction": coverage}


def fit_condition(levels, trials, bootstrap_indices, *, repeats=REPEATS, return_all_bootstrap=False):
    """Return the fit and bootstrap preload draws, or all three draws in d50/preload/holding order."""
    d = np.array([level["interference_mm"] for level in levels])
    midpoint, scale = (d[0] + d[-1]) / 2, (d[-1] - d[0]) / 2
    x = (d - midpoint) / scale
    ordered = sorted(trials, key=lambda row: (row["level"], row["repetition"]))
    if [(row["level"], row["repetition"]) for row in ordered] != [
            (level, index) for level in range(1, 9) for index in range(1, repeats + 1)]:
        raise ValueError("Expected one observation per interference level and paired starting pose")
    success = np.array([row["success"] for row in ordered], dtype=bool).reshape(8, repeats)
    preload = np.array([row["preload_mean_n"] for row in ordered]).reshape(8, repeats)
    hold_min = np.array([row["hold_min_n"] for row in ordered]).reshape(8, repeats)
    fits = {}

    def fit(counts):
        key = tuple(counts)
        if key not in fits:
            beta = firth_logistic(x, counts, repeats)
            fits[key] = beta, threshold(d, counts, repeats, beta)
        return fits[key]

    counts = success.sum(axis=1)
    beta, d50 = fit(counts)
    critical = float(np.interp(d50, d, preload.mean(axis=1))) if d50 is not None else None
    hold_critical = float(np.interp(d50, d, hold_min.min(axis=1))) if d50 is not None else None
    boot = np.full((len(bootstrap_indices), 3), np.nan)
    for i, order in enumerate(bootstrap_indices):
        _, value = fit(success[:, order].sum(axis=1))
        if value is not None:
            boot[i] = value, np.interp(value, d, preload[:, order].mean(axis=1)), np.interp(value, d, hold_min[:, order].min(axis=1))
    slope = float(beta[1] / scale)
    intercept = float(beta[0] - midpoint * slope)
    return {
        "status": "crossing_in_scan" if d50 is not None else "crossing_unidentified",
        "probabilities_at_levels": sigmoid(intercept + slope * d).tolist(),
        "logit_intercept": intercept, "logit_slope_per_mm": slope,
        "d50_mm": interval(d50, boot[:, 0]),
        "f_crit_preload_n": interval(critical, boot[:, 1]),
        "f_crit_hold_min_n": interval(hold_critical, boot[:, 2]),
    }, boot if return_all_bootstrap else boot[:, 1]


def fisher_greater(success_b, n_b, success_a, n_a):
    successes = success_a + success_b
    possible = range(success_b, min(successes, n_b) + 1)
    return sum(math.comb(n_b, k) * math.comb(n_a, successes - k) for k in possible
               if 0 <= successes - k <= n_a) / math.comb(n_a + n_b, successes)


def compare(conditions, boots, weights):
    output = {"abs": {}, "steel": {}, "force_saturation": {}}
    w_air, w_water = (weights[medium]["abs_cube"]["expected_n"] for medium in ("air", "water"))
    for grasp in ("A", "B"):
        keys = [(grasp, "abs_cube", env) for env in ("air", "water")]
        air, water = (conditions[k]["fit"]["f_crit_preload_n"]["estimate"] for k in keys)
        boot_air, boot_water = (boots[k] for k in keys)
        delta = water - air if water is not None and air is not None else None
        floor = (w_air * water - w_water * air) / (w_air - w_water) if delta is not None else None
        output["abs"][grasp] = {
            "water_minus_air_n": interval(delta, boot_water - boot_air),
            "water_over_air_force": water / air if delta is not None and air > 0 else None,
            "water_over_air_weight": w_water / w_air,
            "force_floor_n": interval(floor, (w_air * boot_water - w_water * boot_air) / (w_air - w_water)),
        }
    a, b = (output["abs"][grasp]["water_minus_air_n"]["estimate"] for grasp in ("A", "B"))
    def boot_delta(grasp):
        return boots[grasp, "abs_cube", "water"] - boots[grasp, "abs_cube", "air"]

    output["abs"]["interaction_water_air_b_minus_a_n"] = interval(
        b - a if a is not None and b is not None else None, boot_delta("B") - boot_delta("A"))
    for medium, historic in (("air", 2), ("water", 6)):
        rows = conditions["B", "steel_cube", medium]["levels"]
        comparison = []
        for row in rows:
            p = fisher_greater(row["successes"], row["n"], historic, 10)
            comparison.append({"level": row["level"], "successes": row["successes"], "n": row["n"],
                               "p_one_sided": p, "p_bonferroni": min(1.0, p * len(rows))})
        output["steel"][medium] = {"u5_A_historic_best": [historic, 10], "by_level": comparison,
                                  "any_adjusted_p_below_0_05": any(x["p_bonferroni"] < 0.05 for x in comparison)}
    for key, condition in conditions.items():
        if key[0] != "B":
            continue
        eligible = sorted((row for row in condition["levels"] if min(row["hold_point_median"]) >= 3),
                          key=lambda row: row["preload_mean_n"])
        counts = np.array([row["successes"] for row in eligible])
        if len(eligible) < 2:
            status = "insufficient_multipoint_levels"
        elif np.any(np.diff(counts) < 0):
            status = "higher_force_with_lower_observed_success"
        elif counts[-1] > counts[0]:
            status = "observed_success_increased"
        else:
            status = "observed_success_unchanged"
        output["force_saturation"]["/".join(key)] = {
            "status": status, "eligible_levels": [{k: row[k] for k in ("level", "hold_point_median", "preload_mean_n",
                                                                       "successes", "n")} for row in eligible],
        }
    return output


def failure_modes(trials):
    return dict(Counter(trial["instability"] for trial in trials if not trial["success"]))
