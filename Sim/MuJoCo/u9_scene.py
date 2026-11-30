"""Construct the unchanged ABS reference and the calibrated steel soft pads."""

from functools import lru_cache
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from u7_scene import ABS_CUBE, FINGERS, build_soft_layer, commands_for, digest, rigid_bundle
from u7_trials import OUTPUT as U7
from underwater import set_hand_pose


HERE = Path(__file__).parent
OUTPUT = U7.parent / "U9"
PROTOCOL = HERE / "U9_protocol.md"
PLANS = {name: HERE / f"u9_{name}_scan.json" for name in ("abs", "steel")}


def active_fingers(grasp):
    return FINGERS[:3] if grasp == "A" else FINGERS


@lru_cache(maxsize=6)
def cached_bundle(grasp, block, encoded_settings):
    base = rigid_bundle(grasp, block)
    if encoded_settings is None:
        return base
    return build_soft_layer(json.loads(encoded_settings), template_bundle=base, fingers=active_fingers(grasp))


def bundle_for(variant):
    settings = variant.get("settings")
    encoded = json.dumps(settings, sort_keys=True) if settings is not None else None
    result = cached_bundle(variant["grasp"], variant["block"], encoded)
    if "scene_sha256" in variant and digest(result[0].xml) != variant["scene_sha256"]:
        raise ValueError("U9 scene differs from its frozen calibration")
    return result


class ThumbApproach:
    """Use the original actuator line and the central thumb cell's signed clearance."""

    def __init__(self, grasp, block, bundle):
        self.world = bundle[0]
        self.model = self.world.model
        self.data = mj.MjData(self.model)
        self.index = next(i for i, item in enumerate(self.world.blocks) if item.name == block)
        self.block = self.world.blocks[self.index]
        self.data.qpos[self.world.wrist_qpos] = self.world.pick_wrist[self.index]
        address = self.model.joint(self.block.name + "_free").qposadr[0]
        self.data.qpos[address+2] = self.block.side_m / 2
        self.thumb = self.model.geom(self.world.pad_groups["thumb"][0]).id
        preshape, old_levels = commands_for(grasp, self.block.name)
        self.origin = np.array(preshape, dtype=float)
        self.stroke = np.asarray(old_levels[-1]["command_deg"], dtype=float) - self.origin

    def command(self, fraction):
        result = self.origin + fraction * self.stroke
        if min(result) < 0 or max(result) > np.rad2deg(1.57):
            raise ValueError("U9 command would exceed a joint limit")
        return result

    def depth(self, fraction):
        set_hand_pose(self.model, self.data, self.command(fraction))
        return -1000 * mj.mj_geomDistance(self.model, self.data, self.thumb,
                                         self.world.block_ids[self.index], 0.30, None)

    def level(self, index, fraction):
        return {"level": index, "interference_mm": self.depth(fraction), "stroke_fraction": float(fraction),
                "command_deg": self.command(fraction).tolist()}

    def align_levels(self, first, last):
        low, high = self.depth(first), self.depth(last)
        sampled = [self.depth(fraction) for fraction in np.linspace(first, last, 129)]
        if high <= low or min(np.diff(sampled)) < -0.002:
            raise ValueError("The chosen thumb approach is not monotone in the proposed scan")
        levels = []
        for level, target in enumerate(np.linspace(low, high, 8), 1):
            fraction = self.at_depth(target, first, last)
            row = self.level(level, fraction)
            if abs(row["interference_mm"] - target) > 0.002:
                raise ValueError("Interference calibration mismatch")
            row["interference_mm"] = float(target)
            levels.append(row)
        return levels

    def at_depth(self, depth, first, last):
        for _ in range(38):
            middle = (first + last) / 2
            if self.depth(middle) < depth:
                first = middle
            else:
                last = middle
        return (first + last) / 2


def abs_variant():
    preshape, levels = commands_for("A", ABS_CUBE.name)
    return {"grasp": "A", "block": ABS_CUBE.name, "preshape_deg": preshape, "levels": levels,
            "scene_sha256": digest(rigid_bundle("A", ABS_CUBE.name)[0].xml), "settings": None,
            "interference_coordinate": "original U5 signed distance of the thumb cylinder to ABS"}
