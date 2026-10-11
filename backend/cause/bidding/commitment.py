"""THE THIRD RL SEAM: how firmly the fleet commits to routine work (ADR 0011).

Bid scoring decides which task a drone takes; commitment decides whether it
should take routine work at all, and whether it may drop routine work for an
urgent task. The ceiling test showed these decisions move anomaly response by
10-33% where every scoring change moved it by 0-5% (Findings 15-17).

Two settings, chosen together every few ticks from fleet-level signals:

- `reserve`: keep this many idle drones free for urgent work. Routine awards
  that would eat into the reserve are refused; urgent work never is.
- `preempt`: a drone flying to routine work may be pulled to an urgent task
  nobody idle could take. Its routine task is reopened, never lost.

The policy chooses settings; the simulation executes them, with the sortie floor
checked before any preemption. Same rules as the other seams: fleet aggregates
in, no `SimState`, no randomness at decision time (ADR 0007).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .idle import FleetEnergy


@dataclass(frozen=True)
class Commitment:
    reserve: int = 0
    preempt: bool = False


# No reserve, no preemption: the behaviour every result before ADR 0011 used.
NO_COMMITMENT = Commitment()


@dataclass(frozen=True)
class CommitmentContext:
    """Fleet-level signals a ground station has."""

    tick: int
    fleet: FleetEnergy
    open_tasks: int
    open_urgent: int  # open tasks on assets with an unresolved anomaly alert
    idle_drones: int  # idle with no task: the drones a reserve is made of
    recharges_recent: int  # drones sent home to charge in the recent window


@runtime_checkable
class CommitmentPolicy(Protocol):
    name: str

    def decide(self, ctx: CommitmentContext) -> Commitment: ...


class NoCommitmentPolicy:
    """Take any work, never drop it. The default and the scoring-only baseline."""

    name = "none"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return NO_COMMITMENT


class PreemptPolicy:
    """Preemption always on. Right in every regime tried (Finding 16)."""

    name = "preempt"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(reserve=0, preempt=True)


class PreemptReservePolicy:
    """Preemption plus one drone always held back.

    Best when energy is scarce, worst under load (Finding 16): the fixed setting
    that shows why the reserve decision has to depend on the regime.
    """

    name = "preempt_reserve"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(reserve=1, preempt=True)


class EnergySwitchPolicy:
    """The strong hand baseline: hold a reserve while recharge trips are frequent.

    Frequent recharge trips are the visible signature of the energy-scarce
    regime, where a reserve pays (Findings 16-17). This is the rule a reviewer
    would propose; the learned policy has to beat it, not just the fixed ones.
    """

    name = "energy_switch"

    def __init__(self, recharges: int = 3) -> None:
        self.recharges = recharges

    def decide(self, ctx: CommitmentContext) -> Commitment:
        scarce = ctx.recharges_recent >= self.recharges
        return Commitment(reserve=1 if scarce else 0, preempt=True)
