"""Causal, optional contact guidance for a 5 ms WA100 control loop.

Only right-hand angles reach this module. A virtual contact is a target, not
a measurement of fingertip force. Times are control ticks, not UDP packets.
"""
from collections import deque
import math

import numpy as np


class OppositionMemory:
    """Distinguish opposition-first from isolated flexion at 200 Hz."""

    def __init__(self, profile, *, flex_first=True):
        self.neutral = float(profile.open[2])
        self.flex_first = flex_first
        self.reset()

    def reset(self):
        self.root_ticks = self.rest_ticks = self.bend_ticks = 0
        self.opposed = self.bent = False
        self.status = "Free"

    def track(self, x):
        # r2 can retreat while r0 bends. Isolated flexion cannot acquire memory.
        root, flex = self.neutral-x[2], -x[0]
        if root >= 44 and flex < 42:
            self.root_ticks += 1
            if self.root_ticks >= 20:
                self.opposed = True
        else:
            self.root_ticks = 0
        if root < 32 and flex < 20:
            self.opposed = False
        return self.opposed

    def update(self, x, q):
        """Free mode variant. Change only opposition, never request a pinch."""
        if min(-x[5], -x[9], -x[13], -x[17]) > 55:
            self.reset()
            return
        root, flex, distal = self.neutral-x[2], -x[0], -x[6]
        # An already bent thumb at startup provides no ordering information.
        if root < 32 and flex < 20:
            self.rest_ticks = min(20, self.rest_ticks+1)
        elif self.rest_ticks < 20:
            self.rest_ticks = 0
        if flex < 20 or distal >= 30:
            self.bent = False
        if not self.bent:
            self.track(x)
        if self.opposed or distal >= 30:
            self.rest_ticks = 0
        lead = (self.flex_first and self.rest_ticks >= 20 and root < 20
                and flex >= 42 and distal < 25 and not self.opposed)
        self.bend_ticks = self.bend_ticks+1 if lead else 0
        if self.bend_ticks >= 20:
            self.bent = True
        # Fade before the pinch range. Index engagement cancels isolated flex earlier.
        self.status = "Free"
        if self.opposed:
            weight = max(0., min(1., (48.-q[2])/12.))
            q[0] += weight*(80.-q[0])
            if weight:
                self.status = "Opposition"
        elif self.bent:
            weight = max(0., min(1., (30.-q[2])/12., (30.-distal)/10.))
            q[0] *= 1.-weight
            if weight:
                self.status = "Flexion"


class TemporalAssist:
    """Use a local hover and a separate post-grasp turning point as references."""

    def __init__(self, profile, *, secondary=True, regrasp=True, retain=True, confirm=True):
        axis = profile.axis
        if (not axis or axis["channel"] != 2 or not math.isfinite(axis["delta_deg"])
                or not -90 <= axis["delta_deg"] < -5 or axis["pairs"] < 2):
            raise ValueError("Temporal mode needs two verified pairs with negative r2 travel")
        self.span = -axis["delta_deg"]
        self.secondary = secondary
        self.regrasp = regrasp
        self.retain = retain
        self.confirm = confirm
        self.index_open = -profile.open[[5, 6]]
        self.thumb = OppositionMemory(profile)
        self.reset()

    def reset(self):
        self.grasp_ticks = self.recent_grasp = 0
        self.thumb.reset()
        self.turn = None
        self._release()

    def _release(self):
        self.reference = None
        self.window = deque(maxlen=18)
        self.age = self.down = self.up = self.away = 0
        self.closed = self.direct = False
        self.status = "Free"

    def update(self, x, q):
        """Modify the first three continuous commands in place, never other fingers."""
        flex, root, prox, distal = -x[0], -x[2], -x[5], -x[6]
        if self.thumb.track(x) and self.retain:
            q[0] = 80.
            q[1] = min(35., max(0., (flex-12.) * 35./48.))
        others = max(-x[9], -x[13], -x[17])
        grasp = min(prox, -x[9], -x[13], -x[17]) > 55.
        self.grasp_ticks = self.grasp_ticks+1 if grasp else 0
        if self.grasp_ticks >= 40:
            self.recent_grasp = 240
            self.turn = None
            self.thumb.opposed = False
        else:
            self.recent_grasp = max(0, self.recent_grasp-1)
        if flex < 12 or not self.recent_grasp:
            self.turn = None
            self.recent_grasp = 0

        candidate = (flex >= 14 and others < 43 and distal >= 10 and
                     (distal >= 30 or (root <= 32 and distal >= .60*prox)))
        if self.reference is not None:
            # The candidate gate is only an entry condition. Do not undo a
            # valid approach because the static classifier changed labels.
            outside = flex < 12 or others > 49 or distal < 6
            self.away = self.away+1 if outside else 0
            opening = flex < 10 and (distal < 10 or (root < 0 and distal < self.reference[3]+4))
            if self.away >= 28 or (opening and self.away >= 5):
                self._release()
                return
        elif not candidate:
            self.age = 0
            self.status = "Free"
            self.window.clear()
            return

        if self.reference is None:
            self.age += 1
            self.status = "Hold gap"
            if self.age >= 80:
                q[:3] = (80., 30.56, 56.56)
            if self.regrasp and self.recent_grasp:
                # A fist alone cannot assert touch. Wait for reopening and
                # then a distinct reversal on the camera-verified axis.
                if self.turn is None or root < self.turn:
                    self.turn = root
                if root-self.turn >= .65*self.span:
                    self.reference = (flex, self.turn, prox, distal)
                    self.direct = True
            if self.reference is None:
                if self.age % 10:
                    return
                self.window.append((flex, root, prox, distal))
                if self.age < 350 or len(self.window) < self.window.maxlen:
                    return
                samples = np.asarray(self.window)
                if np.any(np.ptp(samples, axis=0) > [9., 6., 10., 8.]):
                    return
                self.reference = np.median(samples, axis=0)
            self.recent_grasp = 0
            self.turn = None

        f0, r0, p0, d0 = self.reference
        progress = (root-r0) / (.45*self.span)
        # Only follow small changes near the opening plateau. Absorbing an
        # unrestricted retreat here can turn its return into a false pinch.
        if (not self.direct and not self.closed and self.down == 0 and abs(progress) < .45
                and prox-p0 < 10 and distal-d0 < 8 and flex-f0 < 12):
            self.reference += .006 * (np.array((flex, root, prox, distal))-self.reference)
        if not self.direct:
            # r5 and r6 are correlated. Require agreement for forward travel.
            index = min((prox-p0)/18., (distal-d0)/12.)
            if self.secondary:
                progress = max(progress, index, (flex-f0)/24. if distal >= d0-2 else 0.)
            # A plateau early in the approach can still be an open hand.
            # Do not infer contact from r2 alone there. Require an active index
            # and, for a relaxed starting thumb, corroborating movement.
            active = prox-self.index_open[0] >= 18 or distal-self.index_open[1] >= 12
            if self.confirm and (not active or (f0 < 20 and flex-f0 < 24 and index < .5)):
                self.closed = False
                progress = 0.
        self.down = self.down+1 if progress >= 1 else 0
        self.up = self.up+1 if progress <= .38 else 0
        if self.down >= 20:
            self.closed = True
        if self.up >= (8 if self.direct else 25):
            self.closed = False
        # Keep pre-contact goals clear of the model's contact margin until
        # the dwell test succeeds. Nominal hover and touch are 10 and 0.3 mm.
        amount = 1. if self.closed else min(.70, max(0., (progress-.35)*1.1))
        bend = 30.56 + 4.19*amount
        q[:3] = (80., bend, bend+26.)
        self.status = ("Turn " if self.direct else "Local ") + ("contact" if self.closed else "gap")


class AnchoredPinch:
    """Dedicated fine pinch with an explicit, session-local gap reference (H)."""

    def __init__(self, axis, *, entry_fraction=.65, joint_level=None, require_thumb=True):
        if (not axis or axis["channel"] != 2 or not -90 <= axis["delta_deg"] < -5
                or axis["pairs"] < 2):
            raise ValueError("Anchored mode requires at least two reviewed negative r2 pairs")
        if not .35 <= entry_fraction <= 1 or (joint_level is not None and not 0 < joint_level <= 1):
            raise ValueError("Invalid closure threshold")
        self.joint_level = joint_level
        self.require_thumb = require_thumb
        self.span = -axis["delta_deg"]
        # Keep the original displacement scale for release and pre-contact.
        # Only crossing into contact requires stronger evidence.
        self.threshold = entry_fraction/.45
        self.reset()

    def reset(self):
        self.reference = None
        self.closed = False
        self.joint_closed = self.inhibit_joint = False
        self.joint_down = self.joint_up = self.idle = 0
        self.down = self.up = self.away = 0
        self.status = "Hold 1 cm gap, press H"

    def calibrate(self, key, packets):
        if key != "H":
            return False
        self.reset()
        samples = np.asarray(packets, dtype=float)
        if (samples.ndim != 2 or samples.shape[1] != 24 or len(samples) < 12
                or not np.isfinite(samples).all() or abs(samples).max() > 360):
            self.status = "Hold steady, repeat H"
            return False
        values = -samples[:, [0, 2, 5, 6]]
        h = np.median(values, axis=0)
        noise = np.percentile(abs(values-h), 90, axis=0)
        if np.any(noise > [6, 4, 6, 5]) or np.min(np.median(samples[:, [9, 13, 17]], axis=0)) < -50:
            self.status = "Unstable gap or curled fingers, repeat H"
            return False
        self.reference = h
        # Estimate resolution at this donning, never learn from a subsequent test hold.
        self.scale = np.maximum([.45*self.span, 18., 12.], 4*noise[1:])
        if self.joint_level is not None:
            # Direction varies for these channels. Treat excursion as supporting
            # motion of one digit, never as an independent closure direction.
            aux = samples[:, [0, 1, 3]]
            self.aux_h = np.median(aux, axis=0)
            jitter = np.percentile(abs(aux-self.aux_h), 90, axis=0)
            self.aux_scale = np.maximum([24., 18., 24.], 4*jitter)
        self.status = "Local gap set"
        return True

    def _joint(self, raw, thumb, index, leaving):
        # Strong closure takes precedence. Do not let a weak gesture prolong
        # the release or retrigger before both digits return to the H posture.
        if self.closed:
            self.inhibit_joint = True
            self.joint_closed = False
            self.joint_down = self.joint_up = self.idle = 0
            return
        motion = float(np.max(abs(np.asarray(raw)[[0, 1, 3]]-self.aux_h)/self.aux_scale))
        if self.inhibit_joint:
            self.idle = self.idle+1 if max(abs(thumb), abs(index), motion) < .25 else 0
            if self.idle >= 20:
                self.inhibit_joint = False
            return
        # Both index channels must advance and r2 must not retreat. In the
        # index-only ablation remove just the independent thumb-motion check.
        score = min(index, motion) if self.require_thumb else index
        closing = score >= self.joint_level and thumb >= 0 and not leaving
        opening = score < .5*self.joint_level or thumb < -.38 or leaving
        self.joint_down = self.joint_down+1 if closing else 0
        self.joint_up = self.joint_up+1 if opening else 0
        if self.joint_down >= 60:  # 300 ms, compared with 100 ms for strong evidence
            self.joint_closed = True
        if self.joint_up >= 12:
            self.joint_closed = False

    def command(self, raw):
        if self.reference is None:
            return None
        x = -np.asarray(raw)[[0, 2, 5, 6]]
        d = x-self.reference
        # Retreat of both thumb and index, gross posture change or a full
        # grasp invalidates H. No estimate is carried across a new gesture.
        leaving = ((d[0] < -18 and (d[3] < -3 or d[1] < -.5*self.span))
                   or x[0] < min(8., .6*self.reference[0])
                   or min(raw[9], raw[13], raw[17]) < -50 or abs(d[1]) > 55)
        self.away = self.away+1 if leaving else 0
        if self.away >= 16:
            self.reset()
            return None
        thumb, proximal, distal = d[1:]/self.scale
        index = min(proximal, distal)
        # Project on the thumb, index, and unit diagonal. Correlated
        # index readings count as one digit. Never infer pressure.
        score = max(thumb, index, (thumb+index)*math.sqrt(.5))
        self.down = self.down+1 if score >= self.threshold and not leaving else 0
        self.up = self.up+1 if score < .75 else 0
        if self.down >= 20:
            self.closed = True
        if self.up >= 12:
            self.closed = False
        if self.joint_level is not None:
            self._joint(raw, thumb, index, leaving)
        amount = 1. if self.closed or self.joint_closed else min(.65, max(0., (score-.6)*1.6))
        self.status = "H  joint contact" if self.joint_closed else f"H  closure {amount:.0%}"
        bend = 30.56 + 4.19*amount
        return [80., bend, bend+26.]
