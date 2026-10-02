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


class FixedFormulaBidPolicy:
    """Weighted sum of info value, route cost, battery headroom, trust, priority."""

    name = "fixed"

    def __init__(self, weights: BidWeights) -> None:
        self.weights = weights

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
        # priced in rather than hidden behind straight-line distance.
        path_penalty = -w.path_cost * min(1.0, ctx.path_cost / _PATH_COST_SCALE)

        # Battery headroom. Squared so the penalty stays mild while a drone is
        # comfortable and climbs sharply as it nears the safety floor -- which it
        # never crosses, because SafetyFloor already removed those candidates.
        depletion = 1.0 - (obs.self_battery / 100.0)
        battery_penalty = -w.battery * (depletion**2)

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


class NearestTaskBidPolicy:
    """**Baseline #1**: proximity only -- no information value, no battery sense.

    Stands in for "no real coordination": a drone grabs whatever is closest. Used
    with the greedy auction it still avoids double-assignment, so it isolates the
    contribution of *what* is bid rather than of having an auction at all.
    """

    name = "nearest"

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        if not ctx.reachable:
            return -np.inf, {"unreachable": 1.0}
        value = -ctx.path_cost / _PATH_COST_SCALE
        return float(value), {"path_cost": float(value)}
