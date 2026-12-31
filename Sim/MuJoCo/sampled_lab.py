"""M simulation and causal replay clock. Socket and display require explicit --live."""
import argparse

import numpy as np

from guarded_lab import GuardedSession, live
from wa100_sampled import SampledPinch
from wearable_lab import GloveOnly, Trial, model_for


class SampledTrial(Trial):
    def __init__(self, model, profile, history):
        super().__init__(model, "anchored", profile)
        self.pinch = SampledPinch(profile.axis)
        self.history = history
        self.origin = None

    def step(self, raw):
        if self.origin is None:
            self.origin = self.history[0][0]
        arrival = self.history[-1][0]
        self.pinch.observe(self.origin+self.steps*5000, arrival, raw)
        super().step(raw)


class SampledSession(GuardedSession):
    """Use the original advance, receive, calibration and 200 ms reconnect policy."""

    def reset(self):
        self.history.clear()
        self.sender = self.next_tick = None
        self.trial = SampledTrial(self.model, self.profile, self.history)

    def receive(self, packet, sender, stamp):
        if not super().receive(packet, sender, stamp):
            return False
        # A group drained at one timestamp cannot inflate H's sample count.
        if len(self.history) > 1 and self.history[-2][0] == stamp:
            del self.history[-2]
        return True


class ReplayClock:
    """Supply the next tick's previous packet in the frozen runner's post-step hook."""

    def __init__(self, rec, controller):
        self.rec = rec
        self.controller = controller
        self.ticks = np.arange(rec.t[0], rec.t[-1], 5000)
        self.index = np.searchsorted(rec.t, self.ticks, side="right")-1
        if np.max(np.diff(rec.t)) >= 200000:
            raise ValueError("Session disconnect. Use a fresh trial and H after reconnect.")

    def __call__(self, state):
        if state.steps == 1:
            state.pinch = self.controller  # preroll only
        if state.steps < len(self.ticks):
            i = state.steps
            j = self.index[i]
            self.controller.observe(int(self.ticks[i]), int(self.rec.t[j]), self.rec.raw[j])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true", required=True)
    cli.parse_args()
    live(model_for("anchored"), GloveOnly.load(), session_type=SampledSession, mode="M")
