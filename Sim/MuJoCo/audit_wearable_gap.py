"""Check zero mesh distances against a separating plane. Never replace raw scores."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from assess_wearable import ROOT, GloveOnly, fingerprint, load_paired, measure, model_for, replay


def mesh_vertices(m, geom):
    if m.geom_type[geom] != mj.mjtGeom.mjGEOM_MESH:
        raise ValueError("A vertex projection requires a mesh")
    index = m.geom_dataid[geom]
    start = m.mesh_vertadr[index]
    return m.mesh_vert[start:start+m.mesh_vertnum[index]].astype(float)


def lower_bound_mm(vertices, rotations, positions, direction):
    """Positive projected interval gap certifies separation in the current pose only."""
    length = np.linalg.norm(direction)
    if not np.isfinite(length) or length < 1e-10:
        return 0.
    axis = direction / length
    a, b = [v @ (rot.reshape(3, 3).T @ axis) + pos @ axis
            for v, rot, pos in zip(vertices, rotations, positions)]
    return float(1000 * max(0., b.min()-a.max(), a.min()-b.max()))


def audit(rec, profile, mode, m):
    tips = tuple(sorted(m.geom(k).id for k in ("Thumb_L3_mesh", "Index_Finger_L2_mesh")))
    vertices = [mesh_vertices(m, i) for i in tips]
    last_axis = None
    points = np.zeros(6)
    bounds = []
    loaded = ambiguous = ticks = 0

    def inspect(state):
        nonlocal last_axis, loaded, ambiguous, ticks
        tick = rec.t[0] + 5000*(state.steps-1)
        if not rec.reference_us <= tick < rec.events[0][2]:
            return
        ticks += 1
        d = state.d
        distance = mj.mj_geomDistance(m, d, *tips, .5, points)
        if 0 < distance < .5:
            last_axis = points[3:] - points[:3]
        if distance != 0:
            return
        mm, force = measure(m, d, tips)
        if mm != 0:
            raise ValueError("Distance query with witness points disagrees with scoring")
        if force > .01:
            loaded += 1
            return
        # The last witness suggests a direction, never a distance. Project all
        # current vertices. Two overlapping projections do not prove contact.
        x, r = d.geom_xpos[list(tips)], d.geom_xmat[list(tips)]
        directions = [x[1]-x[0]]
        if last_axis is not None:
            directions.append(last_axis)
        bound = max(lower_bound_mm(vertices, r, x, axis) for axis in directions)
        if bound > .001:  # leave a micrometre for rounding
            bounds.append(bound)
        else:
            ambiguous += 1

    result = replay(rec, profile, mode, m, on_step=inspect)
    if not result["h_ok"] or not ticks:
        raise ValueError("No accepted H reference or no scoring interval")
    return dict(session=rec.name, mode=mode, pose=rec.events[0][0], ticks=ticks,
                zero_loaded=loaded, zero_unresolved=ambiguous, zero_separated=len(bounds),
                min_certified_bound_mm=round(min(bounds), 6) if bounds else None,
                peak_n=result["phases"]["post_reference"]["peak_n"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("recordings", type=Path, nargs="+")
    cli.add_argument("--profile", type=Path, default=ROOT/"glove-only.json")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose an unused report path")
    snapshot = fingerprint(args.profile)
    profile = GloveOnly.load(args.profile)
    records = [s for folder in args.recordings for s in load_paired(folder, profile.role)]
    if len({s.name for s in records}) != len(records):
        raise ValueError("Duplicate segments")
    model = model_for("free")
    rows = []
    for mode in ("h-45", "anchored"):
        group = [audit(s, profile, mode, model) for s in records]
        print(mode, {k: sum(r[k] for r in group) for k in
                     ("ticks", "zero_loaded", "zero_unresolved", "zero_separated")}, flush=True)
        rows.extend(group)
    if snapshot != fingerprint(args.profile):
        raise RuntimeError("Evaluation files changed during replay")
    result = dict(fingerprint=snapshot, audit_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                  interval="post_reference", reports=rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(result, output, allow_nan=False)


if __name__ == "__main__":
    main()
