"""Reserved input to the existing tactile status and force feedback fields."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class TactileFeedback:
    status: int = 0
    force: float = 0.0


class TactileProvider(Protocol):
    def sample(self) -> TactileFeedback:
        ...


class DisabledTactile:
    def sample(self) -> TactileFeedback:
        return TactileFeedback()
