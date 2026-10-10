"""The hard safety floor: non-learned, non-overridable, checked before bidding.

These are predicates, not weights. A failing condition removes a (drone, task)
pair from consideration entirely -- there is no bid value high enough to trade
against it, because the policy is never asked.

That ordering is the whole point. `auction.py` calls `allows()` before
`policy.score()`, so a learned policy cannot discover a way around a floor
condition even in principle. Real fleets need constraints that hold independently
of learned behaviour, and the paper gets to claim this structurally rather than
by assertion.

To add a condition: add a predicate here. Do not add a penalty term to the bid
formula -- that would make it negotiable, which is exactly what this module exists
to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import DroneConfig, SafetyConfig
from .policy import Observation, TaskView


@dataclass(frozen=True)
class FloorVerdict:
    """Why a bid was refused. The reason is logged, surfaced and counted."""

    allowed: bool
    reason: str | None = None

    @classmethod
    def ok(cls) -> FloorVerdict:
        return cls(allowed=True)

    @classmethod
    def refuse(cls, reason: str) -> FloorVerdict:
        return cls(allowed=False, reason=reason)


class SafetyFloor:
    """Hard operational limits. Grows as new non-negotiable constraints appear."""

    def __init__(self, config: SafetyConfig, drones: DroneConfig | None = None) -> None:
        self.config = config
        self.drones = drones or DroneConfig()

    def sortie_energy(self, path_cost: float, inspect_ticks: int) -> float:
        """Battery a sortie will burn: fly the planned route, then inspect.

        `path_cost` is A* cost in cells, which upper-bounds the distance actually
        flown (detour penalties only inflate it), so the estimate errs safe.
        """
        flight_ticks = path_cost / self.drones.speed
        return flight_ticks * self.drones.drain_move + inspect_ticks * self.drones.drain_inspect

    def check(self, obs: Observation, task: TaskView) -> FloorVerdict:
        """Evaluate every floor condition for this (drone, task) pair."""
        if obs.self_battery < self.config.min_battery_to_bid:
            return FloorVerdict.refuse(
                f"battery<{self.config.min_battery_to_bid:.0f}"
            )

        # Environmental hazard: same mechanism as the battery floor, one more
        # predicate. Severe weather grounds the fleet regardless of task value.
        if obs.wind_speed > self.config.max_wind_speed:
            return FloorVerdict.refuse(f"wind>{self.config.max_wind_speed:.0f}")

        return FloorVerdict.ok()

    def check_sortie(self, battery: float, sortie_energy: float) -> FloorVerdict:
        """Whether the drone can finish this sortie without being recalled mid-way.

        The route-level half of the floor, evaluated once A* has priced the trip
        and still before the policy. Without it the battery floor sits *below*
        the return threshold: a drone docked at 24% passes `check()`, wins a
        task, is recalled on the next tick and re-docks, forever. Requiring the
        whole sortie to end above `return_to_base_battery` closes that gap and
        means a forced return is only ever caused by something unplanned.
        """
        if battery - sortie_energy <= self.config.return_to_base_battery:
            return FloorVerdict.refuse("sortie>battery")
        return FloorVerdict.ok()

    def may_reposition(self, battery: float, wind_speed: float) -> FloorVerdict:
        """Whether an idle drone may fly somewhere to wait (ADR 0009).

        Checked before the idle policy is asked, like `check()` before a bid.
        The margin keeps repositioning from eating the battery a sortie needs:
        waiting in a better spot is never worth being unable to take the task.
        """
        floor = self.config.return_to_base_battery + self.config.reposition_margin
        if battery <= floor:
            return FloorVerdict.refuse(f"battery<={floor:.0f}")
        if wind_speed > self.config.max_wind_speed:
            return FloorVerdict.refuse(f"wind>{self.config.max_wind_speed:.0f}")
        return FloorVerdict.ok()

    def allows(self, obs: Observation, task: TaskView) -> bool:
        """Convenience predicate for the auction's hot loop."""
        return self.check(obs, task).allowed

    def must_return_to_base(self, battery: float, wind_speed: float) -> str | None:
        """Whether a drone must abandon its work and come home now.

        The in-flight counterpart to the bidding floor: the same constraints, but
        applied to a drone already committed rather than one considering a task.
        Returns a reason string, or None to continue.
        """
        if battery <= self.config.return_to_base_battery:
            return "low_battery"
        if wind_speed > self.config.max_wind_speed:
            return "severe_weather"
        return None
