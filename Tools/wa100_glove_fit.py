"""Fit and validate a WA100 mapping from three separately recorded glove takes."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
from statistics import median

FINGER_SUFFIXES = ((4, 5, 6), (8, 9, 10), (12, 13, 14), (16, 17, 18))
THUMB_SUFFIXES = (0, 1, 2, 3, 20)
TRAVEL_DEGREES = 89.95438
POSES = ("open", "opposition", "thumb_flex", "thumb_both", "four_close", "fist",
         "index_hover", "index_pinch", "middle_hover", "middle_pinch")
FOCUSED_POSES = ("open", "opposition", "thumb_flex", "thumb_both", "four_close", "index_hover", "index_pinch")


def read_capture(path, required_poses=POSES):
    captures = defaultdict(list)
    sources = set()
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            row = json.loads(line)
            sources.add((row["role"], row["side"]))
            if row["pose"] not in required_poses:
                raise ValueError("Unknown pose in capture: " + row["pose"])
            captures[row["take"], row["pose"]].append(row["raw"])
    if len(sources) != 1:
        raise ValueError("Capture must contain one device role and hand side.")
    role, side = sources.pop()
    if not role or side not in ("l", "r"):
        raise ValueError("Invalid role or hand side.")
    takes = sorted({take for take, _ in captures})
    incomplete = [(take, pose) for take in takes for pose in required_poses if len(captures[take, pose]) < 12]
    if len(takes) < 3 or incomplete:
        raise ValueError(f"Three complete takes are required for validation. Missing or short: {incomplete}")
    usable = set.intersection(*(set(frame) for frames in captures.values() for frame in frames))
    channels = [f"{side}{number}" for number in range(24) if f"{side}{number}" in usable]
    if not channels:
        raise ValueError("No common HandDriver finger channels found.")
    vectors = {key: [[row[channel] for channel in channels] for row in rows]
               for key, rows in captures.items()}
    if any(not math.isfinite(value) for rows in vectors.values() for values in rows for value in values):
        raise ValueError("Capture contains non-finite values.")
    return role, side, channels, vectors


def median_vector(vectors):
    return [median(column) for column in zip(*vectors)]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def clip(x):
    return min(1.0, max(0.0, x))


def geometry(vectors):
    centers = {key: median_vector(samples) for key, samples in vectors.items()}
    prototypes = {pose: median_vector([values for (_, tag), values in centers.items() if tag == pose])
                  for pose in sorted({pose for _, pose in centers})}
    # Estimate the within-hold noise and the variation between separate takes.
    noise = []
    spans = []
    for column, all_values in enumerate(zip(*centers.values())):
        jitter = [abs(row[column] - centers[key][column])
                  for key, samples in vectors.items() for row in samples]
        drift = [abs(values[column] - prototypes[tag][column])
                 for (_, tag), values in centers.items()]
        span = max(all_values) - min(all_values)
        spans.append(span)
        noise.append(max(1.4826 * median(jitter), 1.4826 * median(drift), .01 * span, 1e-8))
    return centers, prototypes, noise, spans


def fit_finger(prototypes, channels, suffixes, side, noise):
    chosen = []
    for suffix in suffixes:
        channel = f"{side}{suffix}"
        if channel not in channels:
            continue
        i = channels.index(channel)
        zero = prototypes["open"][i]
        delta = prototypes["four_close"][i] - zero
        thumb_leak = max(abs(prototypes[pose][i] - zero)
                         for pose in ("opposition", "thumb_flex", "thumb_both"))
        if abs(delta) >= 4 * noise[i] and abs(delta) > thumb_leak:
            chosen.append((i, delta, (abs(delta) / (noise[i] + thumb_leak + .05 * abs(delta))) ** 2))
    coeff = [0.0] * len(channels)
    weight_sum = sum(weight for _, _, weight in chosen)
    for i, delta, weight in chosen:
        coeff[i] = weight / (weight_sum * delta)
    return coeff


def thumb_basis(prototypes, channels, side, noise, closed_shift, finger_axes, reference):
    neutral = prototypes["open"]

    def basis_pose(name):
        raw_delta = [value - zero for value, zero in zip(prototypes[name], neutral)]
        closure = sum(clip(dot(axis, raw_delta)) for axis in finger_axes) * .25
        return [value - closure * interference for value, interference in zip(raw_delta, closed_shift)]

    oppose, flex = basis_pose("opposition"), basis_pose("thumb_flex")
    weights = []
    used = {f"{side}{suffix}" for suffix in THUMB_SUFFIXES}
    for channel, a, b, spread in zip(channels, oppose, flex, noise):
        amp = max(abs(a), abs(b))
        weights.append(1.0 / max(spread, .08 * amp) ** 2
                       if channel in used and amp >= 4 * spread else 0.0)

    a = sum(w * x * x for w, x in zip(weights, oppose))
    b = sum(w * x * y for w, x, y in zip(weights, oppose, flex))
    d = sum(w * y * y for w, y in zip(weights, flex))
    cosine = abs(b) / math.sqrt(a * d) if a > 0 and d > 0 else 1.0
    if min(a, d) < 16.0 or cosine >= .96:
        return [[0.0] * len(channels) for _ in range(2)], cosine, False
    ridge = .005 * min(a, d)
    aa, dd = a + ridge, d + ridge
    det = aa * dd - b * b
    axes = [[], []]
    for w, x, y in zip(weights, oppose, flex):
        axes[0].append(reference * w * (dd * x - b * y) / det)
        axes[1].append(reference * w * (aa * y - b * x) / det)
    return axes, cosine, True


def distance(a, b, scales):
    return math.sqrt(sum((s * (x - y)) ** 2 for x, y, s in zip(a, b, scales)))


def fit_anchor(vectors, centers, noise, spans, label):
    # Distances compare motions in units of each channel's observed range.
    active = [span >= 4 * sigma for span, sigma in zip(spans, noise)]
    divisor = math.sqrt(sum(active)) if any(active) else 1.0
    scales = [1.0 / (max(span, 8 * sigma) * divisor) if valid else 0.0
              for span, sigma, valid in zip(spans, noise, active)]
    positive = [center for (_, pose), center in sorted(centers.items()) if pose == label]
    alternative = [center for (_, pose), center in sorted(centers.items()) if pose != label]
    separation = min(distance(p, n, scales) for p in positive for n in alternative)
    excursions = [distance(row, centers[key], scales)
                  for key, frames in vectors.items() if key[1] == label for row in frames]
    excursions.sort()
    p95 = excursions[int(.95 * (len(excursions) - 1))]
    repeat_distance = max(distance(a, b, scales) for a in positive for b in positive)
    radius = min(.70 * separation, max(.035, 1.5 * repeat_distance + 2 * p95))
    return dict(
        scale=scales, positive=[dict(values=p) for p in positive],
        alternative=[dict(values=p) for p in alternative], radius=radius,
        training_separation=separation, training_noise_p95=p95,
    )


def fit_free(vectors, channels, side, reference):
    _, prototypes, noise, _ = geometry(vectors)
    neutral = prototypes["open"]
    closed_shift = [a - b for a, b in zip(prototypes["four_close"], neutral)]
    fingers = [fit_finger(prototypes, channels, group, side, noise) for group in FINGER_SUFFIXES]
    thumb, cosine, thumb_valid = thumb_basis(prototypes, channels, side, noise, closed_shift, fingers, reference)
    eligible = thumb_valid and all(any(axis) for axis in fingers)
    model = dict(neutral=neutral, closedShift=closed_shift, axes=[dict(values=row) for row in thumb + fingers])
    # Isolated thumb demonstrations estimate the spurious closure of the other fingers.
    leakage = []
    for action in ("opposition", "thumb_flex"):
        response = median_vector([evaluate_free(model, median_vector(rows))[2:]
                                  for (_, pose), rows in vectors.items() if pose == action])
        leakage.append([value / reference for value in response])
    model["fingerThumbCoupling"] = [dict(values=list(pair)) for pair in zip(*leakage)]
    return model, eligible, cosine


def fit_anchors(vectors):
    centers, _, noise, spans = geometry(vectors)
    return {pose: fit_anchor(vectors, centers, noise, spans, pose)
               for pose in ("index_pinch", "middle_pinch")}


def evaluate_free(model, raw, correct_fingers=True):
    delta = [value - zero for value, zero in zip(raw, model["neutral"])]
    axes = model["axes"]
    fingers = [clip(dot(axis["values"], delta)) for axis in axes[2:]]
    closure = sum(fingers) * .25
    corrected = [d - closure * s for d, s in zip(delta, model["closedShift"])]
    thumb = [clip(dot(axis["values"], corrected)) for axis in axes[:2]]
    if correct_fingers and "fingerThumbCoupling" in model:
        fingers = [clip(value - dot(coupling["values"], thumb))
                   for value, coupling in zip(fingers, model["fingerThumbCoupling"])]
    travel = model.get("oppositionRange")
    if travel and travel.get("enabled"):
        thumb[0] = evaluate_opposition_range(travel, delta, *thumb)
    return thumb + fingers


def smooth_unit(value):
    value = clip(value)
    return value * value * (3 - 2 * value)


def evaluate_opposition_range(travel, delta, opposition, flexion):
    start, end = travel["flexionStartDegrees"], travel["flexionEndDegrees"]
    bend = smooth_unit((flexion * TRAVEL_DEGREES - start) / (end - start))
    scale = travel["matchScale"]
    isolated = min(distance(delta, row["values"], scale) for row in travel["isolatedFlexion"])
    combined = min(distance(delta, row["values"], scale) for row in travel["combinedThumb"])
    margin = (combined - isolated) / max(1e-8, combined + isolated)
    radius = travel["matchRadius"]
    flex_weight = smooth_unit(2 - isolated / radius) * smooth_unit((margin - .15) / .20)
    combined_weight = smooth_unit(2 - combined / radius) * smooth_unit((-margin - .15) / .20)
    reported = opposition * TRAVEL_DEGREES
    zero, full = travel["openDeadbandDegrees"], travel["fullInputDegrees"]
    expanded = clip((reported - zero) / (full - zero))
    weight = max(bend, combined_weight)
    normal = expanded * (1 - weight) + opposition * weight
    corrected = clip((reported - bend * travel["flexionLeakDegrees"] - zero) / (full - zero))
    return normal * (1 - flex_weight) + corrected * flex_weight


def anchor_score(anchor, row):
    scale = anchor["scale"]
    positive = min(distance(row, template["values"], scale) for template in anchor["positive"])
    other = min(distance(row, template["values"], scale) for template in anchor["alternative"])
    margin = (other - positive) / max(1e-8, positive + other)
    return positive <= anchor["radius"] and margin >= .2


def free_checks(centers, reference):
    def within(pose, axis, minimum=0, maximum=1):
        return minimum <= centers[pose][axis] <= maximum

    return dict(
        open=all(within("open", i, maximum=.20) for i in range(6)),
        opposition=within("opposition", 0, minimum=.60 * reference) and within("opposition", 1, maximum=.25 * reference),
        flexion=within("thumb_flex", 1, minimum=.60 * reference) and within("thumb_flex", 0, maximum=.25 * reference),
        together=all(within("thumb_both", i, minimum=.45 * reference) for i in range(2)),
        four_fingers=all(within("four_close", i, maximum=.25) for i in range(2))
        and all(within("four_close", i, minimum=.60) for i in range(2, 6)),
    )


def adjust_neutral(vectors):
    # Reproduce user calibration using the first second of each 2.5 s open hold.
    # Only the rest of that hold is used to score the neutral pose.
    baselines = {}
    counts = {}
    for (take, pose), rows in vectors.items():
        if pose == "open":
            counts[take] = max(1, int(.4 * len(rows)))
            baselines[take] = median_vector(rows[:counts[take]])
    return {(take, pose): [[sample - zero for sample, zero in zip(row, baselines[take])]
                           for row in (rows[counts[take]:] if pose == "open" else rows)]
            for (take, pose), rows in vectors.items()}


def assess(capture, focused=None):
    role, side, channels, vectors = read_capture(capture)
    captures = {"full": vectors}
    reference = 1.0
    if focused:
        new_role, new_side, new_channels, new_vectors = read_capture(focused, FOCUSED_POSES)
        if (role, side) != (new_role, new_side):
            raise ValueError("The two captures refer to different gloves.")
        common = [name for name in channels if name in new_channels]
        if not common:
            raise ValueError("The two captures have no common finger channels.")

        def retain_columns(source, names):
            columns = [names.index(name) for name in common]
            return {key: [[row[i] for i in columns] for row in rows] for key, rows in source.items()}

        captures["full"] = retain_columns(vectors, channels)
        captures["focused"] = retain_columns(new_vectors, new_channels)
        channels = common
        reference = .5
    free_vectors = adjust_neutral(captures["focused"]) if focused else captures["full"]
    # A take number in the two capture files has separate motion samples.
    tagged = {((protocol, take), pose): rows for protocol, source in captures.items()
              for (take, pose), rows in source.items()}
    folds = []
    for take in sorted({key[0] for key in free_vectors}):
        train = {key: rows for key, rows in free_vectors.items() if key[0] != take}
        free, supported, cosine = fit_free(train, channels, side, reference)
        anchor_train = {key: rows for key, rows in tagged.items() if key[0][1] != take}
        anchors = fit_anchors(anchor_train)
        test = {pose: samples for (n, pose), samples in free_vectors.items() if n == take}
        predicted = {pose: median_vector([evaluate_free(free, values) for values in samples])
                     for pose, samples in test.items()}
        before_correction = {pose: median_vector([evaluate_free(free, values, False) for values in test[pose]])
                             for pose in ("opposition", "thumb_flex", "thumb_both", "four_close")}
        scores = {name: {protocol: {pose: sum(anchor_score(anchor, row) for row in rows) / len(rows)
                                    for (n, pose), rows in source.items() if n == take}
                         for protocol, source in captures.items()} for name, anchor in anchors.items()}
        checks = free_checks(predicted, reference)
        decisions = {name: all((name not in rates or rates[name] >= .80) and
                               max(rate for pose, rate in rates.items() if pose != name) <= .01
                               for rates in per_protocol.values())
                     for name, per_protocol in scores.items()}
        folds.append(dict(take=take, fold_thumb_axis_cosine=cosine, continuous_supported=supported,
                          free_checks=checks, free_pass=supported and all(checks.values()),
                          median_intent=predicted, median_before_finger_correction=before_correction,
                          positive_fraction=scores, anchor_pass=decisions))
    free, supported, cosine = fit_free(free_vectors, channels, side, reference)
    anchors = fit_anchors(tagged)
    principal = anchors["index_pinch"]
    index_ready = all(fold["anchor_pass"]["index_pinch"] for fold in folds)
    middle_ready = all(fold["anchor_pass"]["middle_pinch"] for fold in folds)
    continuous_ready = supported and all(fold["free_pass"] for fold in folds)
    fingerprint = hashlib.sha256(capture.read_bytes()).hexdigest()
    focused_hash = hashlib.sha256(focused.read_bytes()).hexdigest() if focused else None
    profile = dict(version=1, role=role, side=side, channels=channels, captureSha256=focused_hash or fingerprint,
                   free=free, continuousReady=continuous_ready, useLiveNeutral=bool(focused),
                   indexPinchReady=index_ready, indexPinch=principal)
    audit = dict(
        role=role, side=side, channels=channels, capture_sha256=fingerprint,
        focused_capture_sha256=focused_hash,
        segments=[dict(protocol=protocol, take=take, pose=pose, frames=len(samples))
                  for ((protocol, take), pose), samples in sorted(tagged.items())],
        continuous_ready=continuous_ready, index_pinch_ready=index_ready, middle_pinch_separable=middle_ready,
        thumb_axis_cosine=cosine, thumb_reference_fraction=reference, live_neutral_required=bool(focused), folds=folds,
        axes=("opposition", "thumb_flex", "index", "middle", "ring", "little"),
        validation_scope="One entire take held out per fold. Fractions are within each hold, not independent trials.",
    )
    return profile, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--focused", type=Path, help="Use the partial-motion collection for thumb calibration.")
    parser.add_argument("--synthetic", action="store_true", help="Mark this profile as a software-test fixture.")
    args = parser.parse_args()
    profile, audit = assess(args.capture, args.focused)
    profile["synthetic"] = audit["synthetic"] = args.synthetic
    for name, values in (("profile.json", profile), ("analysis.json", audit)):
        output = (args.focused or args.capture).with_name(name)
        output.write_text(json.dumps(values, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({field: audit[field] for field in
                      ("continuous_ready", "index_pinch_ready", "middle_pinch_separable", "thumb_axis_cosine")}))


if __name__ == "__main__":
    main()
