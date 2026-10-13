"""The comms graph: who can hear whom this tick (ADR 0013).

Nodes are the live drones plus GROUND, the base stations joined by an assumed
wired link. Two nodes are linked when they are within `range_cells` of each
other and the link survives dropout. A message reaches every node in its
sender's connected component within the tick (multi-hop relay, no per-hop
latency); with `relay=False` only drone-to-ground links exist, so a drone out of
direct base range is alone.

This module only answers "who is connected". What travels over the links (task
knowledge, claims, reports) is the simulation's business, because acting on it
means touching tasks and drones -- see `Simulation._step_comms`.

Dropout is a hash, never a draw. Drone positions depend on the policy, but
whether a given link fails at a given tick must not, or each policy would face
different comms weather at the same seed (the ADR 0007 argument, again).
"""

from __future__ import annotations

import hashlib
import math
from collections import deque
from dataclasses import dataclass

from .config import CommsConfig
from .types import Drone, DroneState, SimState

GROUND = "ground"

# A drone this close to a base is docked or about to be: synced over the
# station's own link, never subject to range or dropout. This is what bounds
# staleness to the time since the last base visit (Initial-Plan.md).
DOCK_RADIUS = 1.0


def link_up(seed: int, tick: int, a: str, b: str, dropout: float) -> bool:
    """Whether the a-b link survives this tick. Symmetric and draw-free."""
    if dropout <= 0.0:
        return True
    lo, hi = sorted((a, b))
    digest = hashlib.blake2b(f"{seed}|{tick}|{lo}|{hi}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big") / 2**64 >= dropout


@dataclass(frozen=True)
class Topology:
    """One tick's connectivity. Component 0 always contains GROUND."""

    components: tuple[frozenset[str], ...]
    index: dict[str, int]  # node -> component
    hops: dict[str, int]  # drone in the ground component -> hops to GROUND
    relay: bool

    def ground_knows(self, drone_id: str) -> bool:
        return self.index.get(drone_id) == 0

    def members(self, node: str) -> frozenset[str]:
        idx = self.index.get(node)
        return self.components[idx] if idx is not None else frozenset((node,))

    def broadcast_cost(self, node: str) -> int:
        """Transmissions to flood one message through `node`'s component.

        Every node relays it once. Without relay a single transmission reaches
        everything in range, which in the star topology is the whole component.
        """
        return len(self.members(node)) if self.relay else 1


def _docked(drone: Drone, state: SimState) -> bool:
    if drone.state == DroneState.CHARGING:
        return True
    return any(
        math.hypot(drone.pos[0] - b.cell[0], drone.pos[1] - b.cell[1]) <= DOCK_RADIUS
        for b in state.base_stations
    )


def connect(state: SimState, config: CommsConfig, seed: int) -> Topology:
    """Build this tick's graph and split it into connected components."""
    tick = state.tick
    live = sorted(
        (d for d in state.drones.values() if d.state != DroneState.GROUNDED),
        key=lambda d: d.id,
    )
    r = config.range_cells
    adjacency: dict[str, list[str]] = {GROUND: []}
    for d in live:
        adjacency[d.id] = []

    for d in live:
        reaches_ground = _docked(d, state) or (
            any(math.hypot(d.pos[0] - b.cell[0], d.pos[1] - b.cell[1]) <= r
                for b in state.base_stations)
            and link_up(seed, tick, d.id, GROUND, config.dropout)
        )
        if reaches_ground:
            adjacency[GROUND].append(d.id)
            adjacency[d.id].append(GROUND)

    if config.relay:
        for i, a in enumerate(live):
            for b in live[i + 1:]:
                if math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1]) > r:
                    continue
                if link_up(seed, tick, a.id, b.id, config.dropout):
                    adjacency[a.id].append(b.id)
                    adjacency[b.id].append(a.id)

    # Ground first (with hop counts), then the rest in id order, so component
    # numbering -- and therefore auction order -- is deterministic.
    components: list[frozenset[str]] = []
    index: dict[str, int] = {}
    hops: dict[str, int] = {}
    for start in [GROUND] + [d.id for d in live]:
        if start in index:
            continue
        seen = {start: 0}
        queue = deque([start])
        while queue:
            node = queue.popleft()
            for nxt in adjacency[node]:
                if nxt not in seen:
                    seen[nxt] = seen[node] + 1
                    queue.append(nxt)
        idx = len(components)
        components.append(frozenset(seen))
        for node in seen:
            index[node] = idx
        if start == GROUND:
            hops = {n: h for n, h in seen.items() if n != GROUND}

    return Topology(components=tuple(components), index=index, hops=hops, relay=config.relay)
