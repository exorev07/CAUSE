"""Hand-crafted bid formula.

Not scaffolding. This is **baseline #2** from the evaluation plan (static-weight
bidding, no learning), so it ships permanently and the RL policy is measured
against it. Keeping it honest and reasonably tuned matters: beating a deliberately
weak baseline would prove nothing in the paper.

The formula is a weighted sum of interpretable terms, which is also why the
`Box(4,)` variant of the RL action space is attractive -- a learned policy that
outputs *these weights* is directly comparable to this one.
"""

from __future__ import annotations

import numpy as np

from ..config import BidWeights
from .policy import BidContext

_PATH_COST_SCALE = 120.0  # cells; a route this long contributes ~1.0 of penalty


def arrival_cells(ctx: BidContext) -> float:
    """When the drone reaches the task, in cells of flight: route plus queued work.

    Equal to `path_cost` for a free drone (`lead_cells` is 0.0, and x + 0.0 is
    x exactly), so no bid recorded before bundles changes by a bit.
    """
    return ctx.path_cost + ctx.lead_cells


class FixedFormulaBidPolicy:
    """Weighted sum of info value, route cost, battery headroom, trust, priority."""

    name = "fixed"

    def __init__(self, weights: BidWeights) -> None:
        self.weights = weights

    @property
    def route_monotone(self) -> bool:
        """Whether resolve_lazy may bound it: a negative weight would reward a longer route."""
        return self.weights.path_cost >= 0 and self.weights.battery >= 0

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        w = self.weights
        obs = ctx.observation
        task = ctx.task

        if not ctx.reachable:
            return -np.inf, {"unreachable": 1.0}

        # What we gain: how much there is to learn here, plus any urgency the
        # manager injected. Priority is a separate additive term rather than a
        # multiplier on info_value -- the same reasoning as inject_information.
        value = w.info_value * task.info_value
        priority = w.priority * (task.priority / 5.0)

        # What it costs: the real A* route, so detours around no-fly zones are
        # priced in rather than hidden behind straight-line distance. Plus any
        # work queued ahead of it (ADR 0017 §2): a bundle bid is priced on when
        # the drone gets there, not on how far the last hop is.
        path_penalty = -w.path_cost * min(1.0, arrival_cells(ctx) / _PATH_COST_SCALE)

        # Battery headroom *after* the sortie, linear. The original term squared
        # current depletion, which assumed drones live near the floor; they do
        # not, so it contributed ~-0.003 and the formula collapsed to `nearest`
        # (docs/paper/notes.md, 2026-10-05). Pricing what is left once the trip
        # is flown is what separates a full drone from one that would come back
        # needing a recharge -- SafetyFloor has already removed any sortie that
        # would end below the return threshold.
        headroom = max(0.0, obs.self_battery - ctx.sortie_energy) / 100.0
        battery_penalty = -w.battery * (1.0 - headroom)

        # TRUST SEAM (Step 8): trust is pinned at 1.0, so this term is currently
        # a constant. It is wired in now so enabling trust changes no call sites.
        trust_bonus = w.trust * (obs.self_trust - 1.0)

        components = {
            "info_value": float(value),
            "priority": float(priority),
            "path_cost": float(path_penalty),
            "battery": float(battery_penalty),
            "trust": float(trust_bonus),
        }
        return float(sum(components.values())), components


class UrgencyBidPolicy:
    """Nearest-task, plus a bonus for value *above* the generation threshold.

    Routine tasks are all born at the threshold, so for them this is exactly
    `nearest`; only the excess an anomaly creates is priced. That one change
    answers anomalies as fast as `fixed` without `fixed`'s routine-latency cost
    (Finding 14), so it is the scoring baseline commitment policies build on.
    """

    name = "urgency"
    route_monotone = True  # resolve_lazy may bound it on the octile distance

    def __init__(self, threshold: float, weight: float = 1.0, trust_weight: float = 0.5) -> None:
        self.threshold = threshold
        self.weight = weight
        self.trust_weight = trust_weight

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        if not ctx.reachable:
            return -np.inf, {"unreachable": 1.0}
        path = -arrival_cells(ctx) / _PATH_COST_SCALE
        urgency = self.weight * max(0.0, ctx.task.info_value - self.threshold)
        # A drone whose inspections keep being outvoted bids lower, so verified
        # drones take the work (ADR 0012). Exactly 0 while trust is pinned at 1.
        trust = self.trust_weight * (ctx.observation.self_trust - 1.0)
        return float(path + urgency + trust), {
            "path_cost": float(path),
            "urgency": float(urgency),
            "trust": float(trust),
        }


class NearestTaskBidPolicy:
    """**Baseline #1**: proximity only -- no information value, no battery sense.

    Stands in for "no real coordination": a drone grabs whatever is closest. Used
    with the greedy auction it still avoids double-assignment, so it isolates the
    contribution of *what* is bid rather than of having an auction at all.
    """

    name = "nearest"
    route_monotone = True  # resolve_lazy may bound it on the octile distance

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        if not ctx.reachable:
            return -np.inf, {"unreachable": 1.0}
        value = -arrival_cells(ctx) / _PATH_COST_SCALE
        return float(value), {"path_cost": float(value)}
