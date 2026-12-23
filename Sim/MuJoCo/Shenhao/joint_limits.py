"""Joint-space limits shared by the ManipulatorUI and ROS 1 hosts (degrees)."""

from dataclasses import dataclass
import json

JOINTS = 5


def five_angles(values):
    if (isinstance(values, (list, tuple)) and len(values) == JOINTS
            and all(type(value) in (int, float) and -100000.0 < value < 100000.0 for value in values)):
        return tuple(float(value) for value in values)
    return None


def clamp(value, low, high):
    return min(high, max(low, value))


@dataclass(frozen=True)
class Limits:
    low: tuple
    high: tuple
    rate: tuple
    lead: tuple

    @classmethod
    def load(cls, path):
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        low, high, rate, lead = (five_angles(raw[key]) for key in
                                 ("min_deg", "max_deg", "max_deg_s", "max_follow_error_deg"))
        if (any(value is None for value in (low, high, rate, lead))
                or any(a >= b or r <= 0 or e <= 0 for a, b, r, e in zip(low, high, rate, lead))):
            raise ValueError("Every limit field must contain five finite values in J1–J5 order")
        return cls(low, high, rate, lead)

    def unsafe(self, positions):
        return any(not lo - 0.15 <= q <= hi + 0.15 for q, lo, hi in zip(positions, self.low, self.high))

    def bound(self, requested, actual, previous, dt, arm, gripper):
        target = []
        for i, (value, measured) in enumerate(zip(requested, actual)):
            lo, hi = self.low[i], self.high[i]
            if not (arm if i < 4 else gripper):
                target.append(clamp(measured, lo, hi))
                continue
            lead = self.lead[i]
            step = self.rate[i] * dt
            low = max(lo, measured - lead, previous[i] - step)
            high = min(hi, measured + lead, previous[i] + step)
            if low > high:
                return None
            target.append(clamp(value, low, high))
        return target

    def hold(self, actual):
        return [clamp(q, lo, hi) for q, lo, hi in zip(actual, self.low, self.high)]


SIM_LIMITS = Limits((-170, -105, -140, -180, 0), (170, 105, 140, 180, 400),
                    (5, 5, 5, 5, 24), (3, 3, 3, 3, 12))
