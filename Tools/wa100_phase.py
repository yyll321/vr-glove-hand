"""N: experimental angle-only evidence for settling and redistribution during a pinch."""
from collections import deque
from typing import NamedTuple

from wa100_sampled import SampledPinch


class Motion(NamedTuple):
    t: int
    root: float
    prox: float
    distal: float
    aux: float
    second: float


class PhasePinch:
    """Run M unchanged. Never feed supplemental contact back into its latches."""

    TOUCH = (80., 34.75, 60.75)
    WINDOW_US = 750000

    def __init__(self, axis, *, settle=True, exchange=True, corroborate=True,
                 margin=.25, dwell_ms=300):
        if margin not in (.2, .25, .3) or dwell_ms not in (200, 300, 400):
            raise ValueError("Unknown stability setting")
        self.base = SampledPinch(axis)
        self.settle = settle
        self.exchange = exchange
        self.corroborate = corroborate
        self.margin = margin
        self.dwell = dwell_ms*1000
        self.history = deque(maxlen=160)
        self.entries = []
        self.reset()

    def __getattr__(self, name):
        # Expose the original diagnostics used by the unmodified replay and viewer.
        return getattr(self.base, name)

    @property
    def closed(self):
        return self.base.closed or bool(self.assisting)

    @property
    def status(self):
        return ("H  "+self.assisting) if self.assisting else self.base.status

    def _cancel(self):
        if self.assisting:
            self.ended = True
        self.assisting = False
        self.since = self.transfer = self.anchor = self.entry = None

    def _clear(self):
        self.history.clear()
        self.ended = self.assisting = False
        self._cancel()

    def reset(self):
        self.base.reset()
        self._clear()

    def calibrate(self, key, packets):
        if key == "H":
            self._clear()
        return self.base.calibrate(key, packets)

    def _motion(self, t, a):
        m = self.base
        _, r, p, d = m.reference
        aux = sorted(abs(a[k]-v)/z for k, v, z in zip((0, 1, 3), m.aux_h, m.aux_scale))
        return Motion(t, (-a[2]-r)/m.scale[0], (-a[5]-p)/m.scale[1],
                      (-a[6]-d)/m.scale[2], aux[2], aux[1])

    def _settled(self, s, noise):
        """New entry needs a coherent approach and a subsequent stationary interval."""
        level = self.base.joint_level
        if (s.root < .75 or s.aux < level or min(s.prox, s.distal) < -.5
                or (self.corroborate and s.second < .25)):
            self.since = None
            return False
        if self.since is None or s.t-self.since > self.WINDOW_US:
            self.since = None
            peaks = [v for v in self.history if v.root >= 1. and v.aux >= level]
            low = min(self.history, key=lambda v: v.prox+v.distal)
            # Both readings must advance from the same observed posture.
            if (len(peaks) < 2 or s.prox-low.prox < self.margin
                    or s.distal-low.distal < self.margin or s.prox-low.prox <= noise[1]
                    or s.distal-low.distal <= noise[2]):
                return False
            self.since = s.t
            self.anchor = low
        if s.prox-self.anchor.prox <= noise[1] or s.distal-self.anchor.distal <= noise[2]:
            self.since = None
            return False
        if s.t-self.since < self.dwell:
            return False
        # Include the packet bracketing the left endpoint. Sparse observations
        # cannot make a moving hand look steady by shortening the window.
        window = []
        for v in reversed(self.history):
            window.append(v)
            if v.t <= s.t-self.dwell:
                break
        return (len(window) >= 4 and window[-1].t <= s.t-self.dwell
                and all(max(col)-min(col) <= self.margin for col in list(zip(*window))[1:5]))

    def _exchanged(self, s, noise):
        """Already closed: look for advancing index and auxiliary thumb as r2 recedes."""
        # Compare with an observed earlier posture, not the instantaneous
        # r2 maximum which may already include most of the index movement.
        old = self.history[0]
        if (s.t-old.t < 300000 or old.root < self.base.threshold or old.root-s.root < .75
                or s.aux-old.aux < .25 or s.aux < self.base.joint_level
                or s.root <= noise[0] or s.prox-max(0., old.prox) <= noise[1]
                or s.distal-max(0., old.distal) <= noise[2]):
            self.transfer = None
            return False
        if self.transfer is None:
            self.transfer = s.t
        return s.t-self.transfer >= 100000 and self.history[-2].t > self.transfer

    def _supported(self, s, noise):
        # Retreat from the actual entry posture can precede return to H.
        if min(self.entry.prox-s.prox, self.entry.distal-s.distal) >= .25:
            return False
        if self.assisting == "exchange":
            return (s.root > noise[0] and s.aux >= self.base.joint_level
                    and s.prox > noise[1] and s.distal > noise[2])
        return (s.root > .38 and s.aux > .38 and min(s.prox, s.distal) > -.5
                and s.prox > self.anchor.prox and s.distal > self.anchor.distal)

    def command(self, filtered):
        m = self.base
        sample, prior, closed = m.sample, m.previous, m.closed
        target = m.command(filtered)
        if m.reference is None:
            self._clear()
            return target
        _, t, a = sample
        if m.stale or (prior is not None and t-prior > m.MAX_AGE_US):
            self._cancel()
            self.history.clear()
            return target
        if t != prior:
            while self.history and self.history[0].t < t-self.WINDOW_US:
                self.history.popleft()
            self.history.append(self._motion(t, a))
        if self.ended:
            return target
        f, r, _, d = m.reference
        if (m.pending or m.away or min(a[9], a[13], a[17]) < -50
                or -a[0] < min(8., .6*f) or abs(a[2]+r) > 55
                or (-a[0] < f-18 and (-a[6] < d-3 or -a[2]-r < -.5*m.span))):
            self._cancel()
            return target
        if t == prior or not self.history:
            return self.TOUCH if self.assisting else target
        s = self.history[-1]
        noise = m.noise/m.scale
        if not closed:
            self.transfer = None
        if self.assisting:
            if not self._supported(s, noise):
                self._cancel()
        elif self.exchange and closed and self._exchanged(s, noise):
            self.assisting = "exchange"
        elif self.settle and not m.latched and self._settled(s, noise):
            self.assisting = "settled"
        if self.assisting:
            if self.entry is None:
                self.entry = s
                self.entries.append((t, self.assisting))
            return self.TOUCH
        return target
