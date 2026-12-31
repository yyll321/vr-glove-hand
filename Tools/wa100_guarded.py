"""Experimental L mode. Only calibrated angles reach this 200 Hz controller."""
import numpy as np

from wa100_transition import TransitionPinch


class GuardedTransitionPinch(TransitionPinch):
    """Hold a gap on conflicting thumb cues. Never extend a loaded grasp.

    The H window, strong threshold, recovery budget and fresh closure dwell
    are inherited from K. The alternatives are for offline ablation.
    """

    def __init__(self, axis, *, gate="combined", veto=True, grace_ms=400):
        if gate not in ("combined", "absolute", "relative", "off"):
            raise ValueError("Unknown flexion guard")
        self.gate = gate
        self.veto = veto
        self.starts = self.aborts = self.vetoes = 0  # lifetime diagnostics only
        super().__init__(axis, grace_ms=grace_ms)

    def reset(self):
        super().reset()
        self.checking = self.latched = False
        self.noise = None

    def calibrate(self, key, packets):
        if not super().calibrate(key, packets):
            return False
        motion = -np.asarray(packets, dtype=float)[:, [2, 5, 6]]
        self.noise = np.percentile(abs(motion-self.reference[1:]), 90, axis=0)
        return True

    def command(self, raw):
        if self.reference is None:
            return None
        f, r, p, d = self.reference
        flex = -raw[0]
        dr = -raw[2]-r
        waiting = self.pending
        # K uses 18 degrees for coupled retreat, and one auxiliary scale
        # (at least 24 degrees) for thumb travel. Do not re-zero a bent finger.
        floor = min(8., .6*f)
        relative = flex < f-self.aux_scale[0]
        absolute = flex < floor and flex < f-18.
        suspect = ((self.gate in ("combined", "absolute") and absolute)
                   or (self.gate in ("combined", "relative") and relative))
        if self.checking or (suspect and self.budget and not self.latched and not waiting):
            # A root trend is only a reason to wait. Both index readings must
            # independently clear their H noise, but count as one digit.
            evidence = (self.noise[0] < dr <= 55 and -raw[5]-p > self.noise[1]
                        and -raw[6]-d > self.noise[2]
                        and min(raw[9], raw[13], raw[17]) >= -50)
            if self.checking and (not evidence or waiting >= self.budget):
                self.aborts += 1
                self.reset()
                return None
            if evidence:
                if not self.checking:
                    self.starts += 1
                    self.checking = True
                self.pending += 1
                # Even the relative-only ablation must respect the absolute
                # floor at exit. No weaker entry threshold during recovery.
                ok = flex >= floor and not suspect and dr >= self.scale[0]*self.threshold
                self.recovered = self.recovered+1 if ok else 0
                if self.recovered < 6:
                    self.down = self.up = self.away = self.idle = 0
                    self.joint_down = self.joint_up = 0
                    self.closed = self.joint_closed = False
                    self.inhibit_joint = True
                    self.status = "H  wait for return"
                    return self.HOVER
                self.checking = False
                self.pending = self.recovered = 0

        target = super().command(raw)
        # Previously studied K-veto. A returning thumb with a withdrawing
        # index must not restart a second closure after recovery.
        if self.veto and waiting and not self.pending and self.reference is not None:
            if -raw[5] < p-self.scale[1] and -raw[6] < d-self.scale[2]:
                self.vetoes += 1
                self.reset()
                return None
        self.latched |= self.closed or self.joint_closed
        return target
