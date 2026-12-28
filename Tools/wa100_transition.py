"""Optional K mode. Short uncertainty in thumb flexion never means contact.

The only observations are the same 24 right-hand angles as the frozen G/J
controllers. One invocation per 5 ms control tick, including held packets.
"""
from wa100_temporal import AnchoredPinch


class TransitionPinch(AnchoredPinch):
    """Retain the local H reference, never the force target, during a brief dip."""

    HOVER = (80., 30.56, 56.56)

    def __init__(self, axis, *, grace_ms=400, joint_level=.6, directional=True):
        if grace_ms not in (0, 200, 400, 600):
            raise ValueError("Unknown recovery interval")
        self.budget = grace_ms // 5
        self.directional = directional
        super().__init__(axis, joint_level=joint_level)

    def reset(self):
        super().reset()
        self.pending = self.recovered = 0

    def command(self, raw):
        if self.reference is None or self.budget == 0:
            return super().command(raw)

        flex, root, prox, distal = -raw[0], -raw[2], -raw[5], -raw[6]
        f0, r0, p0, d0 = self.reference
        advance = root - r0
        # Match the two flexion-dependent exits of AnchoredPinch. Never
        # suspend the fist or excessive travel exits.
        dip = flex < min(8., .6*f0) or (flex < f0-18 and distal < d0-3)
        if self.pending or dip:
            # A flexing index can temporarily redistribute motion across
            # the two channels. Require both again before leaving hover.
            proximal_back = prox >= max(8., .5*p0)
            support = (min(raw[9], raw[13], raw[17]) >= -50 and abs(advance) <= 55
                       and distal >= max(6., .5*d0))
            # To start recovery, require the same opposition evidence as
            # strong entry. During recovery keep at least one local scale.
            if self.directional:
                support &= advance >= self.scale[0] * (1. if self.pending else self.threshold)
            if self.pending and (not support or self.pending >= self.budget):
                self.reset()
                return None
            if support:
                self.pending += 1
                self.recovered = self.recovered+1 if not dip and proximal_back else 0
                if self.recovered < 6:  # require 30 ms of consistent return
                    self.down = self.up = self.away = self.idle = 0
                    self.joint_down = self.joint_up = 0
                    self.closed = self.joint_closed = False
                    self.inhibit_joint = True
                    self.status = "H  wait for thumb"
                    return self.HOVER
                self.pending = self.recovered = 0
        # A recovered hand must pass the original dwell test from scratch.
        return super().command(raw)
