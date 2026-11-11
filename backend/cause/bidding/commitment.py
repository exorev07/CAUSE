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

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np

from .idle import FleetEnergy


@dataclass(frozen=True)
class Commitment:
    reserve: int = 0
    preempt: bool = False
    # Two published strategies, as baselines on the same spectrum (ADR 0019).
    # `reauction`: every unstarted assignment reopens whenever a task completes
    # (Nanjanath & Gini 2010; Heap & Pagnucco 2012). `switch_margin`: a drone
    # drops routine work for any open task that bids better by this fraction
    # (opportunism, Østergaard et al. 2001). None means off.
    reauction: bool = False
    switch_margin: float | None = None
    # Whether a re-auction may reopen a claim on urgent work. True is ADR 0019's
    # rule; False keeps it, as preemption and switching always have (Finding 47).
    reauction_urgent: bool = True
    # Price the decommit hold (`decommit_cost_ticks`) into every decommit choice:
    # preempt only when the pulled drone, hold included, beats the soonest busy
    # drone to the urgent task; re-auction bids carry the holds they would cause.
    # At k = 0 the re-auction half is exactly `preempt_reauction`'s (ADR 0023).
    price_holds: bool = False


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


class ReauctionPolicy:
    """Weak commitment: every completion reopens all unstarted assignments.

    The repeated-auction baseline (Nanjanath & Gini 2010; Heap & Pagnucco
    2012). No urgency test, on purpose: that is what separates it from
    `preempt` on the commitment spectrum (ADR 0019 §A).
    """

    name = "reauction"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(reauction=True)


class PreemptReauctionPolicy:
    """Re-auction after every completion, and preempt for urgent work.

    Finding 43: preemption wins under saturation, re-auctioning with slack.
    The two act on different things (urgent pull-off vs routine reassignment),
    so this asks whether one fleet gets both. Exploratory, not pre-registered.
    """

    name = "preempt_reauction"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(preempt=True, reauction=True)


class PreemptReauctionKeepPolicy:
    """`preempt_reauction`, but a re-auction never reopens urgent work.

    Finding 47: once a decommit costs time, re-auction takes back the urgent
    claims preemption has just made (the preempted drone is held, so it loses
    the next round) and preemption pulls another drone, a churn loop. Urgent
    work is never dropped by preemption or switching; this applies the same rule
    to re-auction. A new mode, so `preempt_reauction` (Findings 43-46) is unchanged.
    """

    name = "preempt_reauction_keep"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(preempt=True, reauction=True, reauction_urgent=False)


class PreemptReauctionCostPolicy:
    """`preempt_reauction` that decommits only when the gain beats the hold (ADR 0023).

    Finding 47: once a decommit costs k ticks, the cost-blind two-sided rule
    loses to firm from about a quarter of a task's latency. This mode keeps both
    mechanisms but charges each decommit its hold where the choice is made, so
    it should behave like `preempt_reauction` when k is small and like firm
    commitment when k is large, without being told which regime it is in.
    """

    name = "preempt_reauction_cost"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(preempt=True, reauction=True, price_holds=True)


class OpportunismPolicy:
    """Value-triggered decommitment: switch whenever another task bids clearly better.

    Østergaard et al. (2001)'s opportunism, with the margin as hysteresis. It
    differs from `preempt` only in what triggers the drop: bid value, not an
    anomaly alert (ADR 0019 §A).
    """

    name = "opportunism"

    def __init__(self, margin: float = 0.2) -> None:
        self.margin = margin

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return Commitment(switch_margin=self.margin)


# --------------------------------------------------------------------------- #
# The learned policy (ADR 0015): PPO over these six settings, run greedily.
# --------------------------------------------------------------------------- #

# Index = the learner's discrete action. Preempt stays in on purpose: a policy
# that does not learn "on" is broken (ADR 0015 2), which makes it a free check.
ACTIONS: tuple[Commitment, ...] = tuple(
    Commitment(reserve=r, preempt=p) for r in (0, 1, 2) for p in (False, True)
)

FEATURES = (
    "mean_battery",
    "min_battery",
    "charging_share",
    "since_recall",
    "drain_per_drone",
    "recharges_per_drone",
    "open_per_drone",
    "open_urgent",
    "idle_share",
    "fleet_size",
)

# Repo-relative default; CAUSE_COMMITMENT_WEIGHTS overrides it, so a campaign
# can evaluate a different training run without a code change.
DEFAULT_WEIGHTS = (
    Path(__file__).resolve().parents[3] / "experiments" / "rl" / "commitment_ppo.npz"
)


def commitment_features(ctx: CommitmentContext, drones: int) -> np.ndarray:
    """The learner's observation: the context, made independent of fleet size.

    Training randomises the fleet from 5 to 15 drones, so counts are per drone.
    Nothing here names the regime; telling scarce energy from load is the
    policy's job (ADR 0011). The fleet size is known to any ground station.
    """
    n = max(drones, 1)
    f = ctx.fleet
    return np.array(
        [
            f.mean_battery / 100.0,
            f.min_battery / 100.0,
            f.charging / n,
            min(f.ticks_since_recall, 2000) / 2000.0,
            f.drain_per_tick / n / 0.05,
            ctx.recharges_recent / n,
            math.log1p(ctx.open_tasks / n),
            math.log1p(ctx.open_urgent),
            ctx.idle_drones / n,
            n / 15.0,
        ],
        dtype=np.float32,
    )


class LearnedCommitmentPolicy:
    """The PPO actor, exported to numpy and run greedily.

    Greedy (argmax), never sampled, so a decision is a pure function of the
    context and the shared random stream is untouched (ADR 0007). Numpy only:
    evaluating the policy must not need torch, which stays an optional extra.
    """

    name = "learned"

    def __init__(self, layers: list[tuple[np.ndarray, np.ndarray]], drones: int) -> None:
        self.layers = layers
        self.drones = drones

    @classmethod
    def load(cls, drones: int, path: Path | None = None) -> LearnedCommitmentPolicy:
        path = path or Path(os.environ.get("CAUSE_COMMITMENT_WEIGHTS", DEFAULT_WEIGHTS))
        with np.load(path) as data:
            if tuple(str(f) for f in data["features"]) != FEATURES:
                # Weights trained on a different observation would run silently
                # and wrongly; refuse instead.
                raise ValueError(f"{path} was trained on different features")
            count = int(data["layers"])
            layers = [(data[f"w{i}"], data[f"b{i}"]) for i in range(count)]
        return cls(layers, drones)

    def logits(self, ctx: CommitmentContext) -> np.ndarray:
        x = commitment_features(ctx, self.drones).astype(np.float64)
        for i, (w, b) in enumerate(self.layers):
            x = w @ x + b
            if i < len(self.layers) - 1:
                x = np.tanh(x)  # SB3's default MLP activation; the last layer is linear
        return x

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return ACTIONS[int(np.argmax(self.logits(ctx)))]
