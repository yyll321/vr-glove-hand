"""Continuously retarget a right HandDriver glove in the shared WA100 scene."""

from copy import copy

import mujoco as mj
import numpy as np

from handdriver_mujoco import GloveInput
from wa100_glove_fit import smooth_unit


RIGHT_CHANNELS = tuple(f"r{index}" for index in range(24))
MIN_EMPTY_APERTURE_M = 0.006  # Scene-world clearance for both the pads and distal CAD hulls.
# Leave room for the index to lead its servo reference under gravity.
INDEX_CLOSURE_ALLOWANCE_RAD = np.deg2rad(4.0)
INDEX_TRACKING_RESERVE_RAD = np.deg2rad(2.0)
# Joint-space guide from a three-axis scan with the scene's registered hand.
# The endpoint trades some aperture for pad alignment and keeps the CAD clear.
# It is blended continuously; a gesture never switches the hand to this pose.
GUIDE_RAD = np.deg2rad([67.0, 34.0, 72.0])


class ContinuousRetarget:
    def __init__(self, model, active, couplings, profile):
        self.model = model
        self.active = active
        self.follower, self.driver = couplings
        self.glove = GloveInput(profile)
        self.role = profile["role"]
        self.calibrated_columns = np.array([RIGHT_CHANNELS.index(name) for name in profile["channels"]])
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
            self.stamp_us = stamp_us
            base = self.glove.offer_angles(dict(zip(RIGHT_CHANNELS, channels, strict=True)), stamp_us / 1e6)
            self.request = None if base is None else self.retarget_request(base, channels)
        if self.request is None:
            self.status = "calibrating_open"
            return None
        if actual is not None:
            if self.progress < 0.05 and max(actual[2], current[2]) < np.deg2rad(15.0):
                self.index_allowance = INDEX_CLOSURE_ALLOWANCE_RAD
            else:
                lead = actual[2] - current[2] + INDEX_TRACKING_RESERVE_RAD
                self.index_allowance = max(self.index_allowance, lead)
        self.target = self.limit_aperture(self.request, current)
        self.status = "tracking"
        return self.target

    def retarget_request(self, base, channels):
        delta = np.zeros(len(RIGHT_CHANNELS))
        delta[self.calibrated_columns] = channels[self.calibrated_columns] - self.glove.neutral
        # A thumb curl alone cannot add the index assist. Use both index flexion
        # channels, so movement on only one channel contributes no progress.
        thumb_curl = -(0.85 * delta[0] + 0.15 * delta[1])
        index_curl = min(-delta[5], -delta[6])
        other_fingers = float(np.mean(base[3:]) / 1.57)
        self.progress = (smooth_unit((thumb_curl - 15.0) / 20.0)
                         * smooth_unit((index_curl - 2.0) / 10.0)
                         * (1.0 - smooth_unit((other_fingers - 0.2) / 0.45)))
        request = base.copy()
        request[:3] += self.progress * (GUIDE_RAD - request[:3])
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
