"""WA100 per-motor admittance in the supplied controller units."""

from dataclasses import dataclass
import math


COMMAND_MAX = 2000.0
OFFSET_MAX = 1800.0
FILTER_ALPHA = 0.25
ENTER_MA = 500.0
EXIT_MA = 300.0
ATTENUATION_MA = 550.0
PROTECT_MA = 680.0
ATTENUATED_SCALE = 0.2
CURRENT_GAIN = 7.0
MASS = 0.18
LOAD_DAMPING = 3.5
RETURN_DAMPING = 21.0
STIFFNESS = 6.0


def radians_to_units(q_rad):
    return q_rad * (COMMAND_MAX / (math.pi / 2))


def units_to_radians(units):
    return units * ((math.pi / 2) / COMMAND_MAX)


def radians_to_device_units(q_rad, *, positive_opens=True):
    flexion_units = radians_to_units(q_rad)
    return COMMAND_MAX - flexion_units if positive_opens else flexion_units


def device_units_to_radians(device_units, *, positive_opens=True):
    flexion_units = COMMAND_MAX - device_units if positive_opens else device_units
    return units_to_radians(flexion_units)


@dataclass(frozen=True)
class AdmittanceSample:
    current_filtered_mA: float
    loaded: bool
    protected: bool
    scale: float
    input_u: float
    damping: float
    offset_units: float
    offset_velocity_units_s: float
    command_units: float


class Admittance:
    """Filter one motor's mA, update the load latch, and integrate its offset."""

    def __init__(self, protection_mA=PROTECT_MA):
        if not math.isfinite(protection_mA) or protection_mA <= ATTENUATION_MA:
            raise ValueError("Soft protection must be above the attenuation current")
        self.protection_mA = protection_mA
        self.current_filtered_mA = 0.0
        self.loaded = False
        self.offset_units = 0.0
        self.velocity_units_s = 0.0

    def step(self, current_mA, desired_units, dt):
        if not all(math.isfinite(value) for value in (current_mA, desired_units, dt)) or dt <= 0 or current_mA < 0:
            raise ValueError("Admittance requires finite commands, nonnegative mA and a positive step")
        self.current_filtered_mA += FILTER_ALPHA * (current_mA - self.current_filtered_mA)
        current = self.current_filtered_mA
        if current >= ENTER_MA:
            self.loaded = True
        elif current <= EXIT_MA:
            self.loaded = False
        scale = ATTENUATED_SCALE if current > ATTENUATION_MA else 1.0
        damping = LOAD_DAMPING if self.loaded else RETURN_DAMPING
        protected = current >= self.protection_mA
        drive = CURRENT_GAIN * (current - EXIT_MA) * scale if self.loaded and not protected else 0.0
        if protected:
            self.offset_units = 0.0
            self.velocity_units_s = 0.0
        else:
            accel = (drive - damping * self.velocity_units_s - STIFFNESS * self.offset_units) / MASS
            self.velocity_units_s += dt * accel
            offset = self.offset_units + dt * self.velocity_units_s
            self.offset_units = min(OFFSET_MAX, max(0.0, offset))
            if offset != self.offset_units:
                self.velocity_units_s = 0.0
        command = min(COMMAND_MAX, max(0.0, desired_units + self.offset_units))
        return AdmittanceSample(current, self.loaded, protected, scale, drive, damping,
                                self.offset_units, self.velocity_units_s, command)
