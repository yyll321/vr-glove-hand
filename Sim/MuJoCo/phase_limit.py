"""Opt-in NL. Make the existing two-channel LIMIT warning inhibit H admission."""
import argparse

from guarded_lab import live
from phase_lab import GloveOnly, PhasePinch, PhaseSession, model_for


class LimitedPinch(PhasePinch):
    """Same N after admission. No stronger or weaker force/angle targets."""

    def calibrate(self, key, packets):
        if not super().calibrate(key, packets):
            return False
        # Match transition_lab.readiness at the actual keypress. The values
        # are observed decoder ceilings, not anatomical or actuator limits.
        if all(self.reference[2:] + self.joint_level*self.scale[1:] > (100., 80.)):
            self.reset()
            self.base.status = "LIMIT / relax index, repeat H"
            return False
        return True


class LimitedSession(PhaseSession):
    def reset(self):
        super().reset()
        self.trial.pinch = LimitedPinch(self.profile.axis)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true", required=True)
    cli.parse_args()
    live(model_for("anchored"), GloveOnly.load(), session_type=LimitedSession, mode="NL")
