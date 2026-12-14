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
# Servo references for tip-to-tip contact on the CAD mount. The two endpoints
# serve different tasks: GUIDE_RAD surrounds the waist of the 46 mm trial piece.
TIP_RAD = np.deg2rad([80.5, 34.5, 60.6])
TIP_WINDOW_RAD = np.deg2rad([6., 5., 7.])
# At low yaw, 65 degrees on both coupled joints puts the distal mesh
# inside the palm. Leave room for the servo and gravity at full curl.
THUMB_TRAVEL_RAD = np.array([MAX_ANGLE_RAD, np.deg2rad(55.)])
ALIGN_PROGRESS = 0.75
APPROACH_FILTER_SECONDS = 0.06
RELEASE_CONFIRM_US = 120_000


class WearingGuide:
    """Bounded interpolation between the wearer's demonstrated holds."""
    columns = [0, 1, 2, 3, 20, 5, 6, 7, 8, 10]
    # Downweight bend channels that can hit the driver's rails between dons.
    # Keep the rotatory root channels discriminative near contact.
    spans = np.array([110, 85, 60, 25, 40, 120, 44, 60, 90, 90])

    def __init__(self, profile, role):
        if profile["version"] != 1 or profile["role"] != role:
            raise ValueError("Wearing guide version or role mismatch")
        self.source = profile.get("source")
        self.groups = []
        for name in ("other", "hover", "touch"):
            rows = np.array(profile[name], dtype=float)
            if (rows.ndim != 2 or not 2 <= len(rows) <= 128 or rows.shape[1] != len(self.columns)
                    or not np.isfinite(rows).all() or np.max(abs(rows)) > 360):
                raise ValueError("Invalid wearing guide poses")
            self.groups.append(rows / self.spans)
        self.curl_limit = min(float(rows[:, 0].min()) for rows in self.groups[1:]) * self.spans[0]

    def distances(self, channels):
        pose = channels[self.columns] / self.spans
        return tuple(float(np.min(np.linalg.norm(rows - pose, axis=1))) for rows in self.groups)

    def estimate(self, channels, approach=None, stamp_us=0):
        other, hover, touch = self.distances(channels)
        near = min(hover, touch)
        local = smooth_unit((.78 - near) / .23) * smooth_unit((other - near) / .18)
        finish = smooth_unit((hover - touch + .06) / .18)
        if approach is not None:
            # Outside the demonstrated curl range, absolute nearest touch is
            # unreliable. Require a stable approach and a further root motion.
            relative = approach.update(channels, stamp_us, local)
            clipped = smooth_unit((self.curl_limit - channels[0] - 5.) / 8.)
            finish += clipped * (relative - finish)
        # No close example is different from a reliable example of an
        # open hand. Only the latter should suppress the original estimator.
        confidence = 1. - smooth_unit((min(other, near) - .50) / .12)
        return local * (.86 + .14 * finish), confidence


class HoverReference:
    """Per-stream relative motion after a stationary near-pinch."""
    def __init__(self):
        self.reference = self.candidate = self.last_near = None

    def update(self, channels, stamp, local):
        if self.last_near is None or stamp - self.last_near >= 200000:
            self.reference = self.candidate = None
        if local < .6:
            self.candidate = None
            return 0.
        self.last_near = stamp
        root = channels[2] + .2 * channels[3]
        if (self.candidate is None or abs(root - self.candidate[1]) > 2. or
                abs(channels[6] - self.candidate[2]) > 3.):
            self.candidate = stamp, root, channels[6]
        elif stamp - self.candidate[0] >= 350000:
            baseline = (root + self.candidate[1]) * .5
            if self.reference is None or baseline > self.reference:
                self.reference = baseline
        return 0. if self.reference is None else smooth_unit((self.reference - root - .8) / 2.2)


class ContinuousRetarget:
    def __init__(self, model, active, couplings, profile, *, fingertip=False):
        self.model = model
        self.fingertip = fingertip
        self.active = active
        self.follower, self.driver = couplings
        self.glove = GloveInput(profile)
        self.role = profile["role"]
        self.calibrated_columns = np.array([RIGHT_CHANNELS.index(name) for name in profile["channels"]])
        free = profile["free"]
        self.profile_neutral = np.array(free["neutral"])
        travel = free.get("oppositionRange")
        self.isolated_thumb = None
        self.roll_span = None
        if travel and travel.get("enabled"):
            controls = travel.get("indexLeakTrajectory", travel["isolatedFlexion"])
            self.isolated_thumb = np.array([r["values"] for r in controls])
            self.combined_thumb = np.array([r["values"] for r in travel["combinedThumb"]])
            if profile.get("useLiveNeutral") and {"r3", "r5", "r6", "r20"} <= set(profile["channels"]):
                roll = self.combined_thumb[:, profile["channels"].index("r20")]
                self.roll_span = float(np.percentile(roll, 95))
                self.index_span = -np.array([free["closedShift"][profile["channels"].index(k)]
                                             for k in ("r5", "r6")])
                self.index_columns = [profile["channels"].index(k) for k in ("r5", "r6")]
            self.thumb_match_scale = np.array(travel.get("indexLeakScale", travel["matchScale"]))
            self.thumb_match_radius = travel["matchRadius"]
            self.leak_controls = np.vstack((self.isolated_thumb, self.combined_thumb))
            self.leak_index_rad = np.array([
                MAX_ANGLE_RAD * evaluate_free(free, row + self.profile_neutral)[2] for row in self.leak_controls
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
        self.retreat_since_us = None
        self.status = "waiting_glove"
        self.free_thumb = False
        self.wearing = False
        self.wearing_guide = profile.get("wearingGuide")
        self.wearing_confidence = 0.
        self.hover_reference = HoverReference()
        self.opposed_root = None

    def offer(self, role, channels, stamp_us, current, actual=None, pinch_signal=None, thumb_signal=None,
              free_thumb=False, wearing=False):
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
            if elapsed > .2 or free_thumb != self.free_thumb or wearing != self.wearing:
                self.free_thumb = free_thumb
                self.wearing = wearing
                self.hover_reference = HoverReference()
                self.opposed_root = None
                self.open_since_us = None
                self.retreat_since_us = None
                self.motion = self.progress = 0.0
            self.stamp_us = stamp_us
            if wearing:
                pinch_signal, self.wearing_confidence = (self.wearing_guide.estimate(channels, self.hover_reference, stamp_us)
                    if self.wearing_guide and self.fingertip else (0., 0.))
                thumb_signal = None
            base = self.glove.offer_angles(dict(zip(RIGHT_CHANNELS, channels, strict=True)), stamp_us / 1e6)
            self.request = None if base is None else self.retarget_request(
                base, channels, min(elapsed, .05), pinch_signal, thumb_signal)
        if self.request is None:
            self.status = "calibrating_open"
            return None
        if actual is not None:
            if self.progress < 0.05 and max(actual[2], current[2]) < np.deg2rad(15.0):
                self.index_allowance = INDEX_CLOSURE_ALLOWANCE_RAD
            else:
                lead = actual[2] - current[2] + INDEX_TRACKING_RESERVE_RAD
                self.index_allowance = max(self.index_allowance, lead)
        if self.fingertip and (self.alignment > 0 or self.free_thumb):
            # The explicit distal contact pair constrains the actual hinges.
            # Do not stop at the old air gap or freeze an earlier peak angle.
            self.target = self.request if self.on_tip_path(self.request) else self.limit_aperture(self.request, current)
        elif self.approaching:
            self.target = self.limit_approach(self.request, current)
        else:
            self.target = self.limit_aperture(self.request, current)
        self.status = "tracking"
        return self.target

    def free_opposition(self, request, delta):
        # The range fit deliberately backs off as curl increases. Preserve an
        # observed extended opposition only while the two root signals support
        # it. A curl from rest must not establish a maximum-opposition anchor.
        root = np.maximum(0., [-delta[2] / 60., delta[20] / 40.])
        yaw, bend = request[:2]
        if yaw > .85 * MAX_ANGLE_RAD and bend < math.radians(18.) and np.min(root) > .35:
            if self.opposed_root is None or yaw > self.opposed_root[0]:
                self.opposed_root = yaw, root, bend
        if self.opposed_root is not None:
            peak, reference, initial_bend = self.opposed_root
            ratio = np.mean(root / reference)
            # The roll and abduction channels can fall together during curl.
            # A continued rotation at the third root channel helps distinguish
            # this from withdrawing the entire thumb to its original position.
            support_roll = smooth_unit((-delta[3] - 5.) / 10.) * smooth_unit((-delta[0] - 30.) / 20.)
            if ratio < .20:
                self.opposed_root = None
            else:
                support = smooth_unit((ratio - .20) / (.38 - .34 * support_roll))
                request[0] = max(yaw, peak * support)
                # Near full opposition the observed curl range is compressed.
                request[1] = min(THUMB_TRAVEL_RAD[1], bend + .45 * support * max(0., bend - initial_bend))
        elif bend > math.radians(20.):
            # A saturated bend from rest often carries false root motion.
            leak = smooth_unit((-delta[0] - 43.) / 15.) * smooth_unit((-delta[1] - 28.) / 18.)
            request[0] *= 1. - .7 * leak

    def retarget_request(self, base, channels, elapsed, pinch_signal=None, thumb_signal=None):
        relative = channels[self.calibrated_columns] - self.glove.neutral
        delta = np.zeros(len(RIGHT_CHANNELS))
        shape = relative - self.profile_neutral
        delta[self.calibrated_columns] = relative if self.glove.profile.get("useLiveNeutral") else shape
        index_target = base[2]
        request = base.copy()
        if self.isolated_thumb is not None:
            distances = np.linalg.norm((self.leak_controls - shape) * self.thumb_match_scale, axis=1)
            isolated = float(np.min(distances[:len(self.isolated_thumb)]))
            combined = float(np.min(distances[len(self.isolated_thumb):]))
            near = min(isolated, combined)
            weight = smooth_unit(3.0 - near / self.thumb_match_radius)
            # Both reference sets were recorded with the index resting. A
            # compound thumb motion is not itself evidence of an index pinch.
            neighbors = distances <= near + .025
            leak = np.zeros(len(RIGHT_CHANNELS))
            leak[self.calibrated_columns] = np.min(self.leak_controls[neighbors], axis=0)
            delta[4:8] -= weight * np.minimum(0.0, leak[4:8])
            index_target = max(0.0, index_target - weight * np.max(self.leak_index_rad[neighbors]))
            # The focused protocol asks for half travel on both axes. Only
            # restore lost range where that example beats the pure bend.
            both = weight * smooth_unit((isolated - combined) / self.thumb_match_radius)
            request[:2] += both * np.maximum(0, MAX_ANGLE_RAD * .5 - request[:2])
        if thumb_signal is not None and thumb_signal[2] > 0:
            # Fade the independent thumb estimate out near the pinch guide.
            mix = thumb_signal[2] * (1 - smooth_unit((pinch_signal or 0.) / .86))
            request[:2] += mix * (THUMB_TRAVEL_RAD * thumb_signal[:2] - request[:2])
        if self.fingertip:
            request[1] = min(request[1], THUMB_TRAVEL_RAD[1])
        if self.free_thumb or self.wearing:
            self.free_opposition(request, delta)
        if self.free_thumb:
            request[2] = index_target
            self.motion = self.progress = self.alignment = 0.
            self.approaching = False
            return request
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
        if pinch_signal is not None and not self.wearing:
            measured = pinch_signal
        elif self.fingertip and self.roll_span is not None and self.roll_span > 10 and min(self.index_span) > 20:
            # On this driver r3 frequently clips at -35 degrees. Near that
            # rail use remaining root roll for the last part of the approach.
            # At tilted wrists even the neutral index can read partly curled.
            # A small *additional* MCP movement is meaningful in that case.
            rail = smooth_unit((-channels[3] - 30.) / 5.)
            roll = smooth_unit((delta[20] / self.roll_span - .34) / .08)
            resting = min(-self.glove.neutral[self.index_columns] / self.index_span)
            already_curled = smooth_unit((resting - .20) / .12)
            small_motion = smooth_unit((mcp_curl - .8) / 1.2)
            intent = max(measured, min(thumb, small_motion, already_curled))
            measured += rail * (min(intent, .86 + .14 * roll) - measured)
        if self.wearing:
            measured += self.wearing_confidence * (pinch_signal - measured)
            if self.wearing_confidence == 0:
                pinch_signal = None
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
        # Let a sustained partial reopening back off the guide, even if
        # neither digit returned all the way to its open calibration.
        if self.motion >= previous - (.025 if previous > ALIGN_PROGRESS else .12):
            self.retreat_since_us = None
        elif self.retreat_since_us is None:
            self.retreat_since_us = self.stamp_us
        retreat = self.retreat_since_us is not None and self.stamp_us - self.retreat_since_us >= RELEASE_CONFIRM_US
        if pinch_signal is not None:
            self.progress = self.motion
        elif self.fingertip and retreat:
            self.progress = max(self.motion, previous - elapsed * 4)
        elif previous >= .25 and not released:
            self.progress = max(previous, self.motion)
        else:
            self.progress = self.motion
        self.approaching = self.progress > 0.05 and self.progress >= previous
        self.alignment = smooth_unit((self.progress - ALIGN_PROGRESS) / (1 - ALIGN_PROGRESS))
        request[2] = index_target
        end = TIP_RAD if self.fingertip else GUIDE_RAD
        approach = np.maximum(request[:3], self.progress * (end if self.fingertip else APPROACH_RAD))
        if self.fingertip and pinch_signal is not None:
            # At the personal hover reference an unusually high raw thumb
            # curl must not close the gap before the final finger movement.
            blend = smooth_unit((self.progress - .55) / .30)
            approach += blend * (self.progress * end - approach)
        request[:3] = approach + self.alignment * (end - approach)
        return request

    def tip_contact_distance(self, data):
        return min((c.dist for c in data.contact if tuple(c.geom) in (self.hulls, self.hulls[::-1])),
                   default=None)

    def gaps(self, data):
        if self.fingertip and data is not self.scratch:
            # Contact.dist comes from the same solver step as the displayed
            # joints. The alternate CCD query inflates the distal hulls.
            pad = mj.mj_geomDistance(self.model, data, *self.pads, 2.0, None)
            hull = self.tip_contact_distance(data)
            if hull is None:
                hull = mj.mj_geomDistance(self.model, data, *self.hulls, 2.0, None)
                if hull == 0:
                    hull = max(0., mj.mj_geomDistance(self.hull_query_model, data, *self.hulls, 2.0, None))
            return pad, hull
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

    def on_tip_path(self, angles):
        # Allow contact only on the final bounded approach to the tip pose.
        return (self.fingertip and (self.alignment > 0 or self.free_thumb) and angles is not None and
                np.all(np.abs(angles[:3] - TIP_RAD) <= TIP_WINDOW_RAD))

    def limit_step(self, command, current):
        if self.on_tip_path(self.target) and np.all(command[:3] <= TIP_RAD + TIP_WINDOW_RAD):
            # Synchronize the slower (larger travel) yaw with the index.
            # Otherwise the index reaches the clearance boundary first and
            # bisection stalls the entire approach before yaw can catch up.
            if command[2] > current[2]:
                command[2] = min(command[2], max(current[2], command[0] * TIP_RAD[2] / TIP_RAD[0]))
            return command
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
