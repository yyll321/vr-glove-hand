"""Default Shenhao planner behavior in simulation, without a ROS dependency.

Reference: planner/src/main.cpp, planner/config/config.yaml and
utils/{src/Arm5Ik.cpp,include/arm5_ik.hpp} in shenhao_new_ws/src.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import (
    acos, atan2, cos, degrees, fmod, hypot, isfinite, pi, radians, remainder, sin, sqrt, tau,
)


JOINT_VELOCITY = 1
END_EFFECTOR_VELOCITY = 2
PRESET_TRAJECTORY = 4

_JOINT_INPUT_COUNTS = {JOINT_VELOCITY: 5, END_EFFECTOR_VELOCITY: 5, PRESET_TRAJECTORY: 4}
_MAX_JOINT_VELOCITY = radians(30.0)
_RESYNC_ERROR = radians(30.0)
_CARTESIAN_STEP_GAIN = 10.0

_BASE_HEIGHT = 0.128
_UPPER_LINK = 0.414
_LOWER_LINK = 0.2667
_WRIST_LATERAL_OFFSET = 0.001


@dataclass(frozen=True)
class DriveCommand:
    """The mixed-mode drive setpoint, ordered as in the ROS JointState messages."""

    velocity_degrees: tuple[float, float, float]  # Joint1..3, deg/s
    position_degrees: tuple[float, float]  # Joint4..5, deg


def forward_position(joint_radians: Sequence[float]) -> tuple[float, float, float]:
    """Return the link4 origin in the URDF base frame, in metres."""
    yaw, shoulder, elbow = joint_radians[:3]
    forearm = elbow - shoulder
    reach = -_UPPER_LINK * sin(shoulder) + _LOWER_LINK * sin(forearm)
    return (
        reach * cos(yaw) - _WRIST_LATERAL_OFFSET * sin(yaw),
        reach * sin(yaw) + _WRIST_LATERAL_OFFSET * cos(yaw),
        _BASE_HEIGHT + _UPPER_LINK * cos(shoulder) + _LOWER_LINK * cos(forearm),
    )


def _wrap_ik_delta(angle: float) -> float:
    # Match Arm5Ik::wrapToPi, including its branch cut at +pi.
    wrapped = fmod(angle + pi, tau)
    return (wrapped if wrapped >= 0.0 else wrapped + tau) - pi


def _position_ik(
    position: tuple[float, float, float], seed: Sequence[float]
) -> tuple[float, float, float] | None:
    x, y, z = position
    radius = hypot(x, y)
    if radius < _WRIST_LATERAL_OFFSET - 1e-9:
        return None

    height = z - _BASE_HEIGHT
    reach = sqrt(max(0.0, radius * radius - _WRIST_LATERAL_OFFSET**2))
    cos_elbow = (reach * reach + height * height - _UPPER_LINK**2 - _LOWER_LINK**2) / (
        2.0 * _UPPER_LINK * _LOWER_LINK
    )
    if abs(cos_elbow) > 1.0 + 1e-4:
        return None

    azimuth = atan2(y, x)
    elbow_magnitude = acos(max(-1.0, min(1.0, cos_elbow)))
    best_distance = float("inf")
    best = None
    for signed_reach in (reach, -reach):
        yaw = azimuth - atan2(_WRIST_LATERAL_OFFSET, signed_reach)
        for elbow in (elbow_magnitude, -elbow_magnitude):
            shoulder = atan2(
                _LOWER_LINK * sin(elbow), _UPPER_LINK + _LOWER_LINK * cos(elbow)
            ) - atan2(signed_reach, height)
            yaw_delta = _wrap_ik_delta(yaw - seed[0])
            shoulder_delta = _wrap_ik_delta(shoulder - seed[1])
            elbow_delta = _wrap_ik_delta(elbow - seed[2])
            distance = yaw_delta**2 + shoulder_delta**2 + elbow_delta**2
            if distance < best_distance:
                best_distance = distance
                best = (seed[0] + yaw_delta, seed[1] + shoulder_delta, seed[2] + elbow_delta)
    return best


class Planner:
    """Plan at the source node's 100 Hz rate using the latest received order."""

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self._mode: int | None = None
        self._last_motion_mode: int | None = None
        self._values: tuple[float, ...] = ()
        self._fresh = False
        self._desired: list[float] = []

    def accept(self, mode: int, values: Sequence[float]) -> bool:
        """Replace the order if it has the expected shape and finite values."""
        if mode not in _JOINT_INPUT_COUNTS or len(values) not in (0, _JOINT_INPUT_COUNTS[mode]):
            return False
        if not all(isfinite(value) for value in values):
            return False
        self._mode = mode
        self._values = tuple(values)
        self._fresh = bool(self._values)
        return True

    def step(self, dt: float, feedback_degrees: Sequence[float]) -> DriveCommand | None:
        """Advance one controller tick and return its new setpoint, if any."""
        if self._mode is None:
            return None
        if not isfinite(dt) or dt < 0.0:
            raise ValueError("Planner dt must be finite and nonnegative")
        if len(feedback_degrees) != 5 or not all(isfinite(angle) for angle in feedback_degrees):
            raise ValueError("Planner feedback must contain five finite joint angles in degrees")

        feedback = [radians(angle) for angle in feedback_degrees]
        if not any(self._values):
            self._desired = feedback
            self._fresh = False
            return DriveCommand((0.0, 0.0, 0.0), (feedback_degrees[3], feedback_degrees[4]))
        if self._mode == PRESET_TRAJECTORY:
            # The UDP bridge accepts mode 4, but the configured C++ planner does not execute it.
            return None
        if self._mode != self._last_motion_mode:
            self._desired = feedback.copy()
            self._last_motion_mode = self._mode

        if self._mode == JOINT_VELOCITY:
            velocity = tuple(radians(value) for value in self._values)
            for index in range(4):
                self._desired[index] += velocity[index] * dt
            self._desired[4] = feedback[4] + velocity[4] * dt
        elif self._fresh:
            self._apply_cartesian_order(dt, feedback)
        self._fresh = False

        error = [remainder(self._desired[index] - feedback[index], tau) for index in range(3)]
        if any(abs(value) > _RESYNC_ERROR for value in error):
            self._desired = feedback
            error = [0.0, 0.0, 0.0]

        # The configured IK velocity tracker uses kp=1 and kd=0.
        requested = velocity[:3] if self._mode == JOINT_VELOCITY else error
        bounded = [
            degrees(max(-_MAX_JOINT_VELOCITY, min(_MAX_JOINT_VELOCITY, value)))
            for value in requested
        ]
        return DriveCommand(
            (bounded[0], bounded[1], bounded[2]),
            (degrees(self._desired[3]), degrees(self._desired[4])),
        )

    def _apply_cartesian_order(self, dt: float, feedback: Sequence[float]) -> None:
        world_x, world_y, world_z, wrist, grip = self._values
        x, y, z = forward_position(self._desired)
        advance = dt * _CARTESIAN_STEP_GAIN
        # The source uses R_world2base.transpose() * (world_x, world_y, world_z).
        target = (x - world_z * advance, y + world_y * advance, z + world_x * advance)
        solution = _position_ik(target, self._desired)
        if solution is not None:
            self._desired[:3] = solution

        # Match the active C++ statements: unwrapped wrist value is integrated per
        # received command; the gripper increment is added to the latest feedback.
        roll = self._desired[3] + remainder(radians(wrist) - self._desired[3], tau)
        self._desired[3] += roll * advance
        self._desired[4] = feedback[4] + radians(grip)
