"""Opt-in N uses the M receiver. Importing this module never opens a socket."""
import argparse

from guarded_lab import live
from sampled_lab import SampledSession
from wa100_phase import PhasePinch
from wearable_lab import GloveOnly, model_for


class PhaseSession(SampledSession):
    def reset(self):
        super().reset()
        self.trial.pinch = PhasePinch(self.profile.axis)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true", required=True)
    cli.parse_args()
    live(model_for("anchored"), GloveOnly.load(), session_type=PhaseSession, mode="N")
