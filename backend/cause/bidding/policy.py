"""THE RL SEAM.

Everything about how a drone values a task passes through this module. The point
is that `LearnedBidPolicy` (Step 7) implements the same Protocol as
`FixedFormulaBidPolicy`, consumes the same features, and requires zero changes
anywhere else -- `auction.py` depends on the Protocol, never on an implementation.

Two rules make that work, and both are load-bearing:

1. A policy receives an `Observation`, NEVER `SimState`, so it can depend only
   on what a drone could know. The comms layer (ADR 0013) filters `peers` and
   the aggregates to the drone's component -- but no shipping policy reads
   them, so comms act through which tasks a drone may bid on, not through here.

2. The safety floor is evaluated in `auction.py` BEFORE any policy call. A policy
   is never consulted about a bid the floor forbids, so it cannot learn to
   override one. That is what makes the paper's "RL shapes bidding within hard
   safety bounds" claim structurally true rather than merely asserted.

See docs/decisions/0003-bidpolicy-protocol-as-rl-seam.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from ..types import Cell, DroneState


@dataclass(frozen=True)
class PeerSnapshot:
    """What one drone knows about another.

    Populated from telemetry heartbeats: only peers in the drone's comms
    component (ADR 0013); every live peer with comms off.
    """

    drone_id: str
    pos: tuple[float, float, int]
    state: DroneState
    battery: float
    committed_task_cell: Cell | None = None  # where this peer is already headed


@dataclass(frozen=True)
class TaskView:
    """A task as it appears in a broadcast -- what a bidder is *told*.

    Deliberately narrower than `Task`: a bidder does not see
    `assigned_drone_id`, internal status, or other drones' bids. Keeping this
    type separate from the domain `Task` is what stops a policy from quietly
    depending on information a real decentralized drone would not have.
    """

    task_id: str
    cell: Cell
    info_value: float
    priority: int
    requires_close_inspection: bool
    created_tick: int
    # TRUST SEAM (Step 8). Initial-Plan.md flags an open question: exposing this
    # may invite free-riding ("someone else will catch the error"). Visible for
    # now; revisit with an ADR when trust lands.
    redundancy_required: int = 1


@dataclass(frozen=True)
class Observation:
    """Everything a drone is ALLOWED to know when bidding.

    The comms constraint on these fields lives in `build_observation()`, not in
    policy code. The constraint that changes behaviour -- which tasks a drone
    has heard of -- lives in the auction (ADR 0013).
    """

    tick: int
    self_id: str
    self_pos: tuple[float, float, int]
    self_battery: float
    self_trust: float
    self_state: DroneState
    self_bundle_size: int
    home_base: Cell

    peers: list[PeerSnapshot] = field(default_factory=list)

    # Fleet-level context: exact with comms off, otherwise estimated from the
    # drone's component (ADR 0013).
    open_task_count: int = 0
    fleet_mean_battery: float = 100.0

    # Last grid revision this drone has seen. Stale => it may be planning against
    # an out-of-date map, which is the graceful-degradation story in the paper.
    grid_revision: int = 0

    wind_speed: float = 0.0


@dataclass(frozen=True)
class BidContext:
    """One (drone, task) candidate, with route cost already resolved.

    `path_cost` is real A* cost, not straight-line distance -- including every
    detour around an obstacle or no-fly zone. That is what makes bidding
    route-aware: a drone bids on the trip it will actually make.
    """

    observation: Observation
    task: TaskView
    path_cost: float
    path_length: int
    reachable: bool = True
    # Battery the sortie will burn (route + inspection), from the same estimate
    # the safety floor used to admit it. Lets a policy price post-sortie
    # headroom instead of the drone's current charge alone.
    sortie_energy: float = 0.0
    # Committed work ahead of this leg, in cells of level flight (ticks x
    # speed): the rest of the current task and any earlier bundle tasks (ADR
    # 0017 §2). Zero for a free drone, so `path_cost + lead_cells` is the
    # arrival time in cells and every non-bundle bid is unchanged.
    lead_cells: float = 0.0


@runtime_checkable
class BidPolicy(Protocol):
    """How much is this task worth to this drone? Higher bids win.

    Implementations must be deterministic given a BidContext (inference only --
    no exploration noise at simulation time), because a run has to reproduce
    exactly from its seed.

    Optional: a class attribute `route_monotone = True` promises the score
    never rises when `path_cost`, `path_length` or `sortie_energy` rises, all
    else equal. The greedy auction then prices a bid on the octile lower bound
    first and runs A* only where the result could matter (`resolve_lazy`); the
    awards are identical. Not part of the protocol, so a policy without it (the
    hash baseline, anything learned) is simply priced in full.
    """

    name: str

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        """Return (bid_value, component_breakdown).

        The breakdown is not optional. It drives the dashboard's explainability
        panel and the paper's interpretability section, and it costs nothing to
        produce while the components are already in hand. Keys should stay stable
        across policies so the two can be compared directly.
        """
        ...
