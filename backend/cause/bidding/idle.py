"""THE SECOND RL SEAM: what an idle drone does while it waits (ADR 0009).

`BidPolicy` decides which task a drone takes. `IdlePolicy` decides what a drone
with no task does in between: hold where it is, or reposition toward where work
is likely to appear. Test 2 showed this decision matters more than bid scoring
and that no fixed rule gets it right in every energy regime (Findings 10-11),
which is why the learned policy's primary action lives here.

The same rules as `BidPolicy`, for the same reasons:

1. A policy receives an `IdleContext` built from an `Observation`, never
   `SimState`.
2. The safety check runs first. A drone too close to the return threshold to
   reposition is never asked, so a policy cannot learn to spend that reserve.
3. Decisions are deterministic: no draws from `state.rng` (ADR 0007).

A policy chooses an *option*; the simulation executes it. That keeps the action
space small enough for PPO on a laptop and every decision explainable.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from .policy import Observation


class IdleAction(StrEnum):
    # Stay put. Today's behaviour, and the default, so every result recorded
    # before ADR 0009 is a HOLD result.
    HOLD = "hold"
    # Fly toward the asset expected to need inspection soonest, net of travel
    # time. The simulation picks the asset and keeps two drones off one target.
    ANTICIPATE = "anticipate"


@dataclass(frozen=True)
class FleetEnergy:
    """Fleet-wide energy context: what lets a policy tell the regimes apart.

    Finding 11: a drone's own battery says nothing about whether the *fleet* can
    afford to reposition, so a policy needs this view. The drain rate is the
    important one, because it lets a policy infer the energy regime instead of
    being told it.
    """

    mean_battery: float
    min_battery: float
    charging: int  # drones docked or flying home to dock
    ticks_since_recall: int  # since a drone was last sent home to charge
    drain_per_tick: float  # fleet energy used per tick, recent window
    recharges_recent: int = 0  # drones sent home to charge, recent window


@dataclass(frozen=True)
class IdleContext:
    """One idle drone at one decision point."""

    observation: Observation
    fleet: FleetEnergy
    repositioning: bool  # already flying to a staging cell


@runtime_checkable
class IdlePolicy(Protocol):
    """What should this idle drone do until it next wins a task?"""

    name: str

    def decide(self, ctx: IdleContext) -> IdleAction: ...


class HoldIdlePolicy:
    """Never reposition. The reference every other idle policy is compared to."""

    name = "hold"

    def decide(self, ctx: IdleContext) -> IdleAction:
        return IdleAction.HOLD


class AnticipateIdlePolicy:
    """Always reposition when allowed.

    The best fixed rule with spare energy and the worst when energy is scarce
    (Finding 10): the two ends a learned policy has to choose between.
    """

    name = "anticipate"

    def decide(self, ctx: IdleContext) -> IdleAction:
        return IdleAction.ANTICIPATE
