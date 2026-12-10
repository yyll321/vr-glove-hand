"""Continuously retarget a right HandDriver glove in the shared WA100 scene."""

from copy import copy
import math

import mujoco as mj
import numpy as np

from handdriver_mujoco import GloveInput, MAX_ANGLE_RAD
from wa100_glove_fit import evaluate_free, smooth_unit


RIGHT_CHANNELS = tuple(f"r{index}" for index in range(24))
MIN_EMPTY_APERTURE_M = 0.006  # Scene-world clearance for both the pads and distal CAD hulls.
# Leave room for the index to lead its servo reference under gravity.
INDEX_CLOSURE_ALLOWANCE_RAD = np.deg2rad(4.0)
INDEX_TRACKING_RESERVE_RAD = np.deg2rad(2.0)
# Keep the approach used by the previous mapping. Near a deliberate pinch,
# turn the thumb farther across the palm and extend its tip to face the index.
APPROACH_RAD = np.deg2rad([84.0, 40.0, 50.0])
GUIDE_RAD = np.deg2rad([86.0, 28.5, 58.0])
ALIGN_PROGRESS = 0.75
APPROACH_FILTER_SECONDS = 0.06
RELEASE_CONFIRM_US = 120_000


class ContinuousRetarget:
    def __init__(self, model, active, couplings, profile):
        self.model = model
        self.active = active
        self.follower, self.driver = couplings
        self.glove = GloveInput(profile)
        self.role = profile["role"]
        self.calibrated_columns = np.array([RIGHT_CHANNELS.index(name) for name in profile["channels"]])
        free = profile["free"]
        self.profile_neutral = np.array(free["neutral"])
        travel = free.get("oppositionRange")
        self.isolated_thumb = None
        if travel and travel.get("enabled"):
            controls = travel.get("indexLeakTrajectory", travel["isolatedFlexion"])
            self.isolated_thumb = np.array([r["values"] for r in controls])
            self.thumb_match_scale = np.array(travel.get("indexLeakScale", travel["matchScale"]))
            self.thumb_match_radius = travel["matchRadius"]
            self.isolated_index_rad = np.array([
                MAX_ANGLE_RAD * evaluate_free(free, row + self.profile_neutral)[2] for row in self.isolated_thumb
            ])
        self.scratch = mj.MjData(model)
        # Native distance queries reported zero or positive gaps for some
        # intersecting distal hulls. Use the alternate CCD on a query-only copy.
        self.hull_query_model = copy(model)
        self.hull_query_model.opt.disableflags |= int(mj.mjtDisableBit.mjDSBL_NATIVECCD)
        self.pads = (model.geom("pad_thumb").id, model.geom("pad_index").id)
        self.hulls = (model.geom("Thumb_L3_mesh").id, model.geom("Index_Finger_L2_mesh").id)
        self.stamp_us = 0
        self.request = None
        self.target = None
        self.index_allowance = INDEX_CLOSURE_ALLOWANCE_RAD
        self.progress = 0.0
        self.alignment = 0.0
        self.approaching = False
        self.motion = 0.0
        self.open_since_us = None
        self.status = "waiting_glove"

    def offer(self, role, channels, stamp_us, current, actual=None):
        if channels is None:
            self.status = "waiting_glove"
            return None
        if role != self.role:
            self.status = "wrong_role"
            return None
        if stamp_us < self.stamp_us:
            return None
        if stamp_us > self.stamp_us:
            elapsed = (stamp_us - self.stamp_us) / 1e6
            if elapsed > .2:
                self.open_since_us = None
            self.stamp_us = stamp_us
            base = self.glove.offer_angles(dict(zip(RIGHT_CHANNELS, channels, strict=True)), stamp_us / 1e6)
            self.request = None if base is None else self.retarget_request(base, channels, min(elapsed, .05))
        if self.request is None:
            self.status = "calibrating_open"
            return None
        if actual is not None:
            if self.progress < 0.05 and max(actual[2], current[2]) < np.deg2rad(15.0):
                self.index_allowance = INDEX_CLOSURE_ALLOWANCE_RAD
            else:
                lead = actual[2] - current[2] + INDEX_TRACKING_RESERVE_RAD
                self.index_allowance = max(self.index_allowance, lead)
        if self.approaching:
            self.target = self.limit_approach(self.request, current)
        else:
            self.target = self.limit_aperture(self.request, current)
        self.status = "tracking"
        return self.target

    def retarget_request(self, base, channels, elapsed):
        relative = channels[self.calibrated_columns] - self.glove.neutral
        delta = np.zeros(len(RIGHT_CHANNELS))
        delta[self.calibrated_columns] = relative
        index_target = base[2]
        if self.isolated_thumb is not None:
            shape = relative - self.profile_neutral
            isolated_distances = np.linalg.norm((self.isolated_thumb - shape) * self.thumb_match_scale, axis=1)
            near = float(np.min(isolated_distances))
            weight = smooth_unit(3.0 - near / self.thumb_match_radius)
            # The real isolated-thumb recordings include apparent index curl.
            # Use the observed spread near this pose as the leakage allowance.
            # Intentional curl beyond that allowance still reaches the index.
            neighbors = isolated_distances <= near + .025
            leak = np.zeros(len(RIGHT_CHANNELS))
            leak[self.calibrated_columns] = np.min(self.isolated_thumb[neighbors], axis=0)
            delta[4:8] -= weight * np.minimum(0.0, leak[4:8])
            index_target = max(0.0, index_target - weight * np.max(self.isolated_index_rad[neighbors]))
        # A shallow pinch can show up mainly at the MCP or mainly at the PIP.
        # The larger PIP dead zone rejects leakage seen in isolated thumb curls.
        thumb_curl = -(0.85 * delta[0] + 0.15 * delta[1])
        thumb = smooth_unit((thumb_curl - 12.0) / 22.0)
        mcp_curl = -delta[6]
        index_mcp = smooth_unit((mcp_curl - 1.5) / 3.5)
        index_pip = smooth_unit((-delta[5] - 9.0) / 10.0)
        # Start guiding on a small MCP motion when the calibrated index also
        # moves. Suppress this small-signal gain in the saturated thumb-CMC
        # region where the isolated thumb recording showed index leakage.
        calibrated_index = smooth_unit((math.degrees(index_target) - 0.4) / 1.1)
        weak_index = min(smooth_unit((mcp_curl - 0.8) / 1.7), calibrated_index)
        cmc_saturated = smooth_unit((-delta[2] - 38.0) / 18.0)
        early_index = .65 * weak_index * (1.0 - cmc_saturated)
        measured = min(thumb, max(index_mcp, index_pip, early_index))
        self.motion += -math.expm1(-elapsed / APPROACH_FILTER_SECONDS) * (measured - self.motion)
        previous = self.progress
        # The index can straighten slightly when its pad rolls into place.
        # Releasing uses a sustained return toward neutral on either digit.
        opening = thumb_curl < 10.0 or (-delta[6] < 0.8 and -delta[5] < 2.0)
        if not opening:
            self.open_since_us = None
        elif self.open_since_us is None:
            self.open_since_us = self.stamp_us
        released = self.open_since_us is not None and self.stamp_us - self.open_since_us >= RELEASE_CONFIRM_US
        if previous >= .25 and not released:
            self.progress = max(previous, self.motion)
        else:
            self.progress = self.motion
        self.approaching = self.progress > 0.05 and self.progress >= previous
        self.alignment = smooth_unit((self.progress - ALIGN_PROGRESS) / (1 - ALIGN_PROGRESS))
        request = base.copy()
        request[2] = index_target
        approach = np.maximum(request[:3], self.progress * APPROACH_RAD)
        request[:3] = approach + self.alignment * (GUIDE_RAD - approach)
        return request

    def gaps(self, data):
        return (mj.mj_geomDistance(self.model, data, *self.pads, 2.0, None),
                mj.mj_geomDistance(self.hull_query_model, data, *self.hulls, 2.0, None))

    def command_gaps(self, angles):
        self.scratch.qpos[self.active] = angles
        self.scratch.qpos[self.follower] = self.scratch.qpos[self.driver]
        mj.mj_kinematics(self.model, self.scratch)
        return self.gaps(self.scratch)

    def has_clearance(self, angles):
        if min(self.command_gaps(angles)) < MIN_EMPTY_APERTURE_M:
            return False
        # The same extra flex is evaluated at a midpoint since the hull can
        # intersect during the arc even when both extreme poses are clear.
        extra_closure = angles.copy()
        for fraction in (0.5, 1.0):
            extra_closure[2] = min(1.57, angles[2] + fraction * self.index_allowance)
            if min(self.command_gaps(extra_closure)) < MIN_EMPTY_APERTURE_M:
                return False
        return True

    def limit_aperture(self, request, current):
        if self.has_clearance(request):
            return request
        # Prefer opening the index so a clearance correction does not cancel
        # the user's thumb opposition. Retreat the whole pinch only if needed.
        index_open = request.copy()
        index_open[2] = 0
        if self.has_clearance(index_open):
            return self.bisect_clearance(index_open, request)
        safe = request.copy()
        safe[:3] = current[:3]
        if not self.has_clearance(safe):
            safe[:3] = 0
        return self.bisect_clearance(safe, request) if self.has_clearance(safe) else current.copy()

    def limit_approach(self, request, current):
        # If the next closing goal would intersect, advance only as far as
        # clearance allows. Keep the other three fingers on their own targets.
        start = request.copy()
        start[:3] = current[:3]
        if not self.has_clearance(start):
            return self.limit_aperture(request, current)
        goal = np.maximum(request, start)
        if self.alignment > 0.0:
            # The tip moves toward the index by extending the distal thumb
            # even though the hand is still closing overall.
            goal[1] = request[1]
        return goal if self.has_clearance(goal) else self.bisect_clearance(start, goal)

    def limit_step(self, command, current):
        if self.has_clearance(command):
            return command
        safe = command.copy()
        safe[:3] = current[:3]
        if not self.has_clearance(safe):
            # Withdraw at the existing servo rate if a session starts inside the clearance.
            return command
        return self.bisect_clearance(safe, command)

    def bisect_clearance(self, safe, request):
        lower, upper = 0.0, 1.0
        for _ in range(10):
            midpoint = (lower + upper) / 2
            if self.has_clearance(safe + midpoint * (request - safe)):
                lower = midpoint
            else:
                upper = midpoint
        return safe + lower * (request - safe)
