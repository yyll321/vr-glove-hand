"""M: explicit-H pinch with corroboration across distinct receiver timestamps."""
import math

from wa100_guarded import GuardedTransitionPinch


class SampledPinch(GuardedTransitionPinch):
    """One observe/command pair per 5 ms tick, including zero-order holds.

    Arrival times are not device generation times. Multiple packets drained
    within a tick contribute at most one observation, the latest valid one.
    """

    MAX_AGE_US = 100000

    def __init__(self, axis, *, withdraw=True, hysteresis=True, forget_on_gap=False,
                 packet_return=True):
        self.sample = None
        self.withdraw = withdraw
        self.hysteresis = hysteresis
        self.forget_on_gap = forget_on_gap
        self.packet_return = packet_return
        self.expired = self.withdrawals = 0
        super().__init__(axis, gate="absolute")

    def reset(self):
        super().reset()
        self.previous = None
        self.stale = False
        self.since = {}
        self.proof = {}

    def observe(self, tick, arrival, raw):
        if arrival > tick or (self.previous is not None and arrival < self.previous):
            raise ValueError("Noncausal packet time")
        self.sample = (tick, arrival, raw)

    def _record(self, key, valid, arrival):
        if not valid:
            self.since.pop(key, None)
        first = self.since.setdefault(key, arrival) if valid else arrival
        self.proof[key] = arrival-first

    def _update(self, a, t):
        f, r, p, d = self.reference
        flex, prox, distal = -a[0], -a[5], -a[6]
        dr = -a[2]-r
        thumb = dr/self.scale[0]
        index = min((prox-p)/self.scale[1], (distal-d)/self.scale[2])
        score = max(thumb, index, (thumb+index)*math.sqrt(.5))
        floor = min(8., .6*f)
        posture = min(a[9], a[13], a[17]) >= -50 and abs(dr) <= 55
        safe = (posture and flex >= floor and
                not (flex < f-18 and (distal < d-3 or dr < -.5*self.span)))
        if self.checking:
            back = (flex >= floor and thumb >= self.threshold
                    and prox-p > self.noise[1] and distal-d > self.noise[2])
        else:
            back = (safe and thumb >= 1. and prox >= max(8., .5*p)
                    and distal >= max(6., .5*d))
        self._record("back", self.pending and posture and back, t)
        if self.packet_return and self.checking and self.proof["back"] >= 30000:
            # This fresh arrival completes the 30 ms return. Let L test
            # the filtered posture on this tick too. A failed check clears
            # the counter. Never add the filter lag to the recovery budget.
            self.recovered = 5
        # A new raw approach may start during confirmed return. The
        # filtered controller still starts its 100 ms dwell after recovery.
        entry = safe and (not self.pending or back)
        holding = self.hysteresis and "strong" in self.since
        self._record("strong", entry and score >= (.75 if holding else self.threshold), t)
        motion = max(abs(a[k]-v)/s for k, v, s in zip((0, 1, 3), self.aux_h, self.aux_scale))
        self._record("joint", entry and not self.inhibit_joint and thumb >= 0
                     and min(index, motion) >= self.joint_level, t)
        self._record("retreat", self.latched and prox < p-self.scale[1]
                     and distal < d-self.scale[2], t)
        self.previous = t

    def command(self, raw):
        sample, self.sample = self.sample, None
        if self.reference is None:
            return None
        if sample is None:
            self.reset()
            raise RuntimeError("M needs the current observation timestamp")
        tick, arrival, packet = sample
        gap = arrival-self.previous if self.previous is not None else 0
        if max(tick-arrival, gap) >= 200000:
            self.reset()
            return None
        # A single missed sample at 16 Hz can exceed 100 ms. Invalidate
        # admission evidence, never start a new grasp on stale data. Keep
        # K's existing release logic and 200 ms hard disconnect for H.
        if max(tick-arrival, gap) > self.MAX_AGE_US:
            if not self.stale:
                self.expired += 1
            if self.forget_on_gap:
                self.reset()
                return None
            self.since.clear()
            self.proof = dict(strong=0, joint=0, back=0, retreat=0)
            self.recovered = 0
            if not self.closed:
                self.down = 0
            if not self.joint_closed:
                self.joint_down = 0
        self.stale = tick-arrival > self.MAX_AGE_US
        if not self.stale and self.previous != arrival:
            self._update(packet, arrival)
        if self.withdraw and self.proof["retreat"] >= 30000:
            self.withdrawals += 1
            self.reset()
            return None

        # K/L check the next increment against 6, 20 and 60 ticks. Keep
        # the last increment unavailable until independent arrivals span
        # the same dwell. No suspension of timeout, release or fist exits.
        if self.proof["back"] < 30000:
            self.recovered = min(self.recovered, 4)
        if self.proof["strong"] < 100000 and not self.closed:
            self.down = min(self.down, 18)
        if self.proof["joint"] < 300000 and not self.joint_closed:
            self.joint_down = min(self.joint_down, 58)
        before = self.pending
        result = super().command(raw)
        if self.pending and not before:
            # A pre-dip approach cannot pay for post-recovery closure.
            for key in ("strong", "joint", "back"):
                self._record(key, False, arrival)
        return result
