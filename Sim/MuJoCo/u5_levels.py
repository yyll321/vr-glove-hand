"""Calibrate eight command interference levels without advancing the grasp simulation."""

import hashlib
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from u3_scene import BLOCKS, GRIPS, build_scene
from u4_trials import FINGERS
from underwater import set_hand_pose


LEVELS = Path(__file__).with_name("u5_levels.json")
LEVEL_COUNT = 8
MAX_STROKE_FRACTION = 1.10


def calibrate():
    world = build_scene()
    model = world.model
    pads = [model.geom(f"pad_{finger}").id for finger in FINGERS]
    levels = {}
    for i, block in enumerate(BLOCKS):
        data = mj.MjData(model)
        data.qpos[world.wrist_qpos] = world.pick_wrist[i]
        address = model.joint(block.name + "_free").qposadr[0]
        data.qpos[address + 2] = block.side_m / 2
        preshape, grip = (np.array(pose) for pose in GRIPS[i])
        stroke = grip - preshape
        cube = world.block_ids[i]

        def depths(fraction):
            set_hand_pose(model, data, preshape + fraction * stroke)
            return np.array([-1000 * mj.mj_geomDistance(model, data, pad, cube, 0.30, None) for pad in pads])

        end = depths(MAX_STROKE_FRACTION)
        sweep = [depths(fraction)[0] for fraction in np.linspace(0, MAX_STROKE_FRACTION, 221)]
        if sweep[0] >= 0 or np.any(np.diff(sweep) <= 0) or np.any(end <= 0):
            raise ValueError(f"{block.name} does not have a monotonic thumb approach and three-pad overlap at the endpoint")
        if np.any(np.deg2rad(preshape + MAX_STROKE_FRACTION * stroke) > 1.57):
            raise ValueError(f"{block.name} calibration would exceed the joint limits")

        levels[block.name] = []
        for level, interference in enumerate(np.linspace(0, end[0], LEVEL_COUNT), 1):
            low, high = 0.0, MAX_STROKE_FRACTION
            for _ in range(40):
                midpoint = (low + high) / 2
                if depths(midpoint)[0] < interference:
                    low = midpoint
                else:
                    high = midpoint
            fraction = (low + high) / 2
            command = preshape + fraction * stroke
            levels[block.name].append({
                "level": level, "interference_mm": float(interference), "stroke_fraction": fraction,
                "command_deg": command.tolist(), "virtual_pad_overlap_mm": depths(fraction).tolist(),
            })
    return {
        "scene_sha256": hashlib.sha256(world.xml.encode("utf-8")).hexdigest(), "pad_order": FINGERS,
        "upper_stroke_fraction": MAX_STROKE_FRACTION, "levels": levels,
    }


if __name__ == "__main__":
    result = calibrate()
    LEVELS.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    for name, levels in result["levels"].items():
        print(name, ", ".join(f"{row['interference_mm']:.4f} mm" for row in levels))
