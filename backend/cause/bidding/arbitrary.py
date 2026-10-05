"""**Baseline #0**: the no-coordination lower bound.

`NearestTaskBidPolicy` already strips away information value and battery sense,
but it still bids something *meaningful* -- proximity -- so the auction still
sorts drones onto sensible tasks. That isolates the contribution of the bid
formula, not of coordinating at all.

This policy removes the last signal. Bids are arbitrary, so the auction's
matching carries no information and every drone is as likely to be sent across
the map as next door. It is the floor the other policies must clear, and it is
what makes "the auction itself helps" a measurable claim rather than an
assumption.

Determinism matters as much here as anywhere: `BidPolicy` requires a policy be
deterministic given a `BidContext`, because a run must reproduce exactly from its
seed. So the bid is a stable hash of (drone, task) rather than a draw from an
RNG -- arbitrary across pairs, identical across reruns. Drawing from `state.rng`
at score time would also perturb every later consumer of that stream, silently
changing obstacle layout and weather between policies and making the comparison
invalid.
"""

from __future__ import annotations

import hashlib

import numpy as np

from .policy import BidContext


def _stable_unit_hash(*parts: str) -> float:
    """A deterministic float in [0, 1) from the given strings.

    Python's built-in `hash()` is salted per process (PYTHONHASHSEED), so it
    would give different results on every run -- exactly the reproducibility bug
    this module is trying to avoid. blake2b is stable across processes and
    machines.
    """
    digest = hashlib.blake2b("\x00".join(parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") / float(1 << 64)


class ArbitraryBidPolicy:
    """Bids a stable pseudo-random value, ignoring every feature of the task."""

    name = "arbitrary"

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        if not ctx.reachable:
            return -np.inf, {"unreachable": 1.0}
        value = _stable_unit_hash(ctx.observation.self_id, ctx.task.task_id)
        return float(value), {"arbitrary": float(value)}
