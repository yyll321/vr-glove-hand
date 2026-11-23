"""Register the actual CAD mounting cylinders; never infer fit from URDF alone.
Input is a read-only Unity mesh export in palm coordinates (metres).
Output supplies per-finger origins and a reproducible cylinder-fit residual.
"""
import json
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

folder = Path(__file__).resolve().parents[1] / 'Logs/VisualMountFit'
rows = json.loads((folder / 'geometry.json').read_text())['rows']
palm = np.unique(np.round([[p[c] for c in 'xyz'] for a in rows
    if a['name'] in ('base_link_2', 'base_link_3') for p in a['points']], 7), axis=0) * 1000
rng = np.random.default_rng(191)
result = []
for row in rows:
    if row['link'] == 'base_link':
        continue
    rot = Rotation.from_quat([row['linkRotation'][c] for c in 'xyzw']).as_matrix()
    origin = np.array([row['linkPosition'][c] for c in 'xyz']) * 1000
    points = np.unique(np.round([[p[c] for c in 'xyz'] for p in row['points']], 7), axis=0) * 1000
    local = (points - origin) @ rot
    y, z = {'Little_Finger_L1': (176.5, -33), 'Ring_Finger_L1': (186.5, -11),
            'Middle_Finger_L1': (191.5, 11), 'Index_Finger_L1': (186.5, 33)}[row['link']]
    x = -6.1 if row['link'].startswith('Index') else -4.8
    subset = palm[(abs(palm[:, 0] - x) < 7) & (abs(palm[:, 1] - y) < 10) & (abs(palm[:, 2] - z) < 10)]
    uv = subset @ rot[:, [0, 2]]
    guess = np.array([x, y, z]) @ rot[:, [0, 2]]
    best = None
    for _ in range(9000):
        v = uv[rng.choice(len(uv), 3, replace=False)]
        a = 2 * (v[1:] - v[0]); b = (v[1:] ** 2).sum(1) - (v[0] ** 2).sum()
        if abs(np.linalg.det(a)) < 1e-7:
            continue
        center = np.linalg.solve(a, b); radius = np.linalg.norm(v[0] - center)
        if abs(radius - 3.5) > .015 or abs(center[1] - x) > .05 or abs(center[0] - guess[0]) > 4:
            continue
        selected = abs(np.linalg.norm(uv - center, axis=1) - radius) < .003
        count = int(selected.sum())
        if best is None or count > best[0]:
            best = count, selected
    if best is None or best[0] < 40:
        raise RuntimeError('Insufficient mounting cylinder evidence: ' + row['link'])
    count, selected = best
    v = uv[selected]
    coeff = np.linalg.lstsq(np.c_[2 * v, np.ones(len(v))], (v * v).sum(1), rcond=None)[0]
    center = coeff[:2]; radius = np.sqrt(coeff[2] + sum(center ** 2))
    rms = float(np.sqrt(np.mean((np.linalg.norm(v - center, axis=1) - radius) ** 2)))
    axial = subset[selected] @ rot[:, 1]
    target = rot[:, [0, 2]] @ center + rot[:, 1] * ((axial.min() + axial.max()) / 2)
    # The proximal L1 hinge is at local X=Z=0. Its width midplane is
    # measured from the complete L1 mesh, not the asymmetric screw recess.
    child_mid = (local[:, 1].min() + local[:, 1].max()) / 2
    child_center = origin + rot[:, 1] * child_mid
    delta = target - child_center
    result.append(dict(link=row['link'], position=dict(zip('xyz', (origin + delta) / 1000)),
        translation=dict(zip('xyz', delta / 1000)), mountCenter=dict(zip('xyz', target / 1000)),
        childMountLocal=dict(x=0, y=child_mid / 1000, z=0), radiusMm=radius, rmsMm=rms, inlierCount=count))
    print(row['link'], 'shift mm', delta.round(6), 'cylinder RMS mm', round(rms, 7), 'inliers', count)
(folder / 'fit.json').write_text(json.dumps(dict(rows=result,
    method='CAD 3.5 mm cylindrical bearing fit to proximal L1 hinge, preserving URDF axis orientation and measured width midplane'), indent=2))
