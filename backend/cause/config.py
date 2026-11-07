"""Every tunable in one place.

Nothing else in the codebase should hardcode a magic number that belongs here.
A run is reproducible from (SimConfig, command log) alone, so every value that
affects simulation outcome must live on SimConfig -- including the seed.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GridConfig:
    """Grid dimensions and the cell <-> lat/lon transform.

    The grid is the authority on coordinates: the backend converts to lat/lon
    before sending anything to the frontend, so the client never guesses.
    """

    width: int = 200
    height: int = 200
    # 1 is flat, every result before ADR 0016. 3 is the 2.5D world: L0 for
    # takeoff, landing and inspection, L1 and L2 for cruise. See AltitudeConfig.
    layers: int = 1

    # IIIT Naya Raipur campus, give or take -- the demo region.
    origin_lat: float = 21.1938
    origin_lon: float = 81.2849
    # ~20 m per cell at this latitude. 200 cells ~= 4 km across.
    cell_size_deg: float = 0.00018


@dataclass(frozen=True)
class DroneConfig:
    """Per-drone physical parameters. Uniform fleet for now."""

    count: int = 10
    # 2.0 cells/tick crosses the 200-cell map in ~100 ticks. At 0.8 a single
    # transit cost more battery than a sortie could afford, so the fleet spent
    # almost all its time commuting and uncertainty outran it.
    speed: float = 2.0
    battery_capacity: float = 100.0

    # Drain per tick, by activity. Tuned so one charge supports a multi-task
    # sortie rather than a single trip: with drain_move at 0.035 a drone burned
    # ~75% battery per outing, which starved throughput and let fleet-wide
    # uncertainty saturate at 1.0. Climbing is listed now so the 2.5D phase has
    # a number to use rather than inventing one later.
    drain_idle: float = 0.002
    drain_move: float = 0.012
    drain_inspect: float = 0.005
    drain_climb: float = 0.030
    # Vertical speed in cells/tick: a multirotor climbs at roughly a third of its
    # cruise speed. One 1.5-cell layer then takes 2.25 ticks (ADR 0016 §2).
    climb_speed: float = 2.0 / 3.0

    charge_rate: float = 0.9  # per tick while docked
    # A drone on the charger takes routine work only from this charge up; urgent
    # work it may take whenever the sortie floor allows. Without it a docked
    # drone re-bid after ~6 points of charge and flew home again almost at once:
    # 115 recharge round trips per run in `anomaly_scarce` (Finding 19).
    min_battery_to_leave_charger: float = 60.0


@dataclass(frozen=True)
class SafetyConfig:
    """The hard floor. Non-negotiable, non-learned, checked before any policy.

    These are not weights the RL policy can trade off -- they are predicates
    that remove a (drone, task) pair from consideration entirely. See
    docs/decisions/0003 and bidding/safety.py.
    """

    min_battery_to_bid: float = 20.0
    return_to_base_battery: float = 25.0
    max_wind_speed: float = 12.0  # m/s; above this, no bids and forced return
    # An idle drone may only reposition while its battery is this far above the
    # return threshold. Waiting somewhere better must never cost a sortie.
    reposition_margin: float = 15.0


@dataclass(frozen=True)
class AssetConfig:
    """Asset population and the active-sensing belief dynamics."""

    count: int = 60

    # Uncertainty growth per tick, sampled per asset from this range. This is
    # the active-sensing core: belief decays with time since last inspection.
    uncertainty_rate_min: float = 0.00040
    uncertainty_rate_max: float = 0.00220

    # Fraction of assets needing an altitude-locked close approach.
    close_inspection_fraction: float = 0.30

    initial_uncertainty_max: float = 0.35


@dataclass(frozen=True)
class TaskConfig:
    """When a belief gap becomes an auctionable task."""

    # info_value = criticality * uncertainty; above this, generate a task.
    generation_threshold: float = 0.35
    inspection_duration: int = 20  # ticks on-station
    # An open task nobody bid on for this long is dropped and re-scored later.
    stale_after_ticks: int = 600

    # Manager priority 1..5 -> uncertainty injected. Additive, not a multiplier:
    # a multiplier fails on a just-inspected asset (priority x ~0 ~= 0), which
    # is the failure mode Initial-Plan.md calls out.
    priority_injection: tuple[float, ...] = (0.15, 0.30, 0.50, 0.70, 0.95)

    # How long a manager cancel keeps new tasks off the asset. Dashboard only.
    cancel_snooze_ticks: int = 300

    # Spread of per-asset generation thresholds (ADR 0019 §B): each asset draws
    # its own from [threshold - w, threshold + w], so tasks are born at
    # different values instead of all at ~`generation_threshold`. 0.0 is the
    # uniform world every earlier run used, and draws nothing.
    threshold_spread: float = 0.0


@dataclass(frozen=True)
class BidWeights:
    """Hand-crafted weights for FixedFormulaBidPolicy.

    Also the baseline the RL policy is measured against, and (as a Box(4,)
    action space) a candidate action representation for Step 7.
    """

    info_value: float = 1.0
    path_cost: float = 0.45
    battery: float = 0.25
    trust: float = 0.30
    priority: float = 0.35


@dataclass(frozen=True)
class WeatherConfig:
    """Seeded scripted weather. Deliberately not a live API.

    A live per-tick feed would couple experiment results to network state and
    make paper numbers irreproducible. See docs/decisions/0006.
    """

    base_wind: float = 4.0
    gust_amplitude: float = 5.0
    gust_period_ticks: int = 900


@dataclass(frozen=True)
class AnomalyConfig:
    """Seeded uncertainty spikes: sensor alerts, storm damage, field reports.

    They make task value heterogeneous. Without them every auto task is born at
    `generation_threshold`, value carries no signal and no bid formula beats
    nearest-task (docs/decisions/0008). Off by default so the nominal world, and
    every run recorded in it, is unchanged.
    """

    rate: float = 0.0  # probability per tick of one anomaly
    magnitude_min: float = 0.4  # uncertainty injected, sampled uniformly
    magnitude_max: float = 0.9


@dataclass(frozen=True)
class IdleConfig:
    """When idle drones are asked what to do while they wait (ADR 0009)."""

    # Every idle drone is asked on this cadence, and once more on the tick it
    # becomes idle. 25 ticks is what the test 2 prototype used (Finding 10).
    decision_every: int = 25


@dataclass(frozen=True)
class CommitmentConfig:
    """When the fleet's commitment settings are re-decided (ADR 0011)."""

    decision_every: int = 25
    # Recharge trips are counted over this window: long enough to span a few
    # charge cycles, short enough to notice a regime change within a run.
    recharge_window: int = 500
    # Preempt only for an anomaly at least this severe (magnitude x criticality,
    # `anomalies.open_severity`). The dose-response sweep (roadmap buffer item 5)
    # moves it to find where pulling a drone off routine work stops paying. At
    # 0.0 every open anomaly qualifies: the behaviour every earlier run used.
    preempt_min_severity: float = 0.0
    # `opportunism` (ADR 0019): switch only when an open task bids better than
    # the current one by this fraction of the current bid's size. The
    # hysteresis any switching rule needs, or drones chatter between tasks.
    switch_margin: float = 0.2
    # Decommitment cost (roadmap item 18; Sandholm & Lesser's leveled
    # commitment): a drone taken off a task it was flying to (preempted, a
    # lost re-auction, a switch) holds this many ticks before it moves again,
    # standing for re-planning and re-clearance. Winning its own task back is
    # no switch and costs nothing. 0 = a decommit only loses the flying done,
    # the behaviour of every earlier result.
    decommit_cost_ticks: int = 0


@dataclass(frozen=True)
class TrustConfig:
    """Latent defects, faulty drones and cross-checked inspections (ADR 0012).

    Everything is off by default, so every earlier result is unchanged. The
    experiment conditions are combinations of these flags.
    """

    defect_rate: float = 0.0  # probability per tick of a new hidden defect
    # "binary": a drone reports defect yes/no (Finding 23: too sparse to identify
    # faulty drones). "reading": it reports a measured condition value, so a
    # degraded sensor is wrong on every inspection, not only on defective assets
    # (ADR 0012 section 9, Finding 24).
    sensing: str = "binary"
    detect_healthy: float = 0.95  # binary sensing only
    detect_faulty: float = 0.20  # binary only: a degraded sensor misses most defects
    reading_sd_healthy: float = 0.03  # reading sensing only, from here down
    reading_bias_faulty: float = -0.25  # a degraded sensor under-reads
    reading_sd_faulty: float = 0.15
    report_above: float = 0.2  # a reading above this reports a defect
    agree_within: float = 0.1  # two readings this close agree
    faulty_drones: int = 0
    fault_onset_min: int = 500  # faults begin at a seeded tick in this range
    fault_onset_max: int = 1500
    crosscheck_share: float = 0.0  # inspections given an independent second opinion
    # Targeted checks (ADR 0012 section 11): a drone whose trust is below
    # `suspect_below` has this share of its inspections checked instead. 0 is
    # off, which reproduces the uniform share bit for bit.
    suspect_share: float = 0.0
    suspect_below: float = 0.9  # one disagreement (1.0 -> 0.8) makes a suspect
    # Ceiling only: check every inspection by a drone that is actually faulty.
    crosscheck_oracle: bool = False
    update_trust: bool = False  # cross-checks move trust scores (and can alert)
    ewma_alpha: float = 0.2
    alert_threshold: float = 0.7
    maintenance_pull: bool = False  # an alert withdraws the drone for servicing
    service_ticks: int = 300


@dataclass(frozen=True)
class CommsConfig:
    """Range-limited links between drones and ground (ADR 0013). Off by default.

    Off, every drone knows everything instantly and every earlier result
    reproduces bit-for-bit. On with an infinite range and no dropout it must
    reproduce them too; that is the test of the code path.
    """

    enabled: bool = False
    # One symmetric range for drone-drone and drone-base links. A base that
    # out-reaches its drones (120 cells) covers the whole 200-cell map and no
    # drone is ever out of contact (Finding 28), which would hide the effect.
    range_cells: float = 60.0
    dropout: float = 0.0  # per link per tick, decided by hash (comms.link_up)
    relay: bool = True  # False: drones talk to a base directly or not at all


@dataclass(frozen=True)
class ReservationConfig:
    """Space-time reservations (ADR 0014). Off by default.

    Off, every earlier result reproduces bit-for-bit. On with `window_ticks = 0`
    it must reproduce them too; that is the test of the code path. The
    separation metric is measured either way: it only reads positions.
    """

    enabled: bool = False
    # Look-ahead that is reserved and searched in (cell, tick) space. 20 ticks is
    # 40 cells at speed 2; routes live a median 35-77 ticks (Finding 31), so the
    # window is not reserving routes that will not be flown.
    window_ticks: int = 20
    max_wait_ticks: int = 5  # per plan; waiting drains at the moving rate
    wait_cost: float = 1.0  # search cost of one tick of hovering, in cells
    # Loss of separation: closest approach within a tick below this. One cell is
    # the planning resolution, so a finer threshold would score what the table
    # cannot see (ADR 0014, "Thresholds and why").
    separation_cells: float = 1.0
    # Also claim the 8 cells around every claimed cell. A one-cell table lets
    # drones pass one cell apart (Finding 32); the halo cuts that residue 98% at
    # no measurable cost (Finding 38), so it is the default. Campaigns before
    # 2026-10-20 ran without it and pin `reservations.halo: false`.
    halo: bool = True


@dataclass(frozen=True)
class AltitudeConfig:
    """2.5D layers: what a layer is, and the preferences A* flies them by (ADR 0016).

    Only read when `grid.layers > 1`, so a flat world is untouched. The
    preferences are costs, never rules: A* still picks climb, wait or detour by
    total cost, as Initial-Plan.md asks. They shape *where* traffic flies, and
    are kept out of everything physical (bids, the sortie floor) by
    `Path.flight_cost`.
    """

    # 30 m between layers at ~20 m per cell. Two drones level on adjacent layers
    # are then 1.5 cells apart: separated at the 1-cell threshold.
    layer_spacing_cells: float = 1.5
    # A horizontal cell on L0 costs this much. Climbing to L1 and back costs ~16
    # cells and to L2 ~32, so eastbound legs climb above ~8 cells and westbound
    # above ~16. The gate found nothing more is reached below a 16-cell break-even
    # (Finding 37); 3.0 is what brings the two-layer westbound climb down to it.
    low_factor: float = 3.0
    # Cruising against your layer's direction costs (1 + this) per cell: L1 is
    # for eastbound (dx > 0), L2 westbound, the semicircular rule as a cost. At
    # 1.0 a westbound leg long enough to climb prefers L2 to breaking the rule
    # on L1. Only with three or more layers: with two there is one cruise layer.
    heading_factor: float = 1.0
    # A close-inspection asset is approached level: no vertical edges within
    # this many cells of it, so the drone is down on L0 before the last stretch.
    approach_cells: int = 3
    # Share of scattered obstacles that block L0 only, so traffic can climb over
    # them. 0 keeps the horizontal geometry identical to the flat world, so a
    # campaign difference comes from separation, not from shorter routes.
    low_obstacle_fraction: float = 0.0


@dataclass(frozen=True)
class AuctionConfig:
    """How one round's bids become awards.

    "greedy" is the system under study and the resolver of every result before
    this field existed. "optimal" (Hungarian, max total bid value) is a
    reference: it answers "is greedy winner determination what limits the
    fleet?", not a proposal to replace it (ADR 0001).

    "cbba" and "cbba_firm" build task bundles (ADR 0017): CBBA's converged
    allocation, computed as sequential greedy over bundles. "cbba" rebuilds
    every unstarted tail each tick; "cbba_firm" holds a tail until reached.
    """

    resolver: str = "greedy"
    # Most tasks one drone may hold, the one it is on included. Read only by
    # the bundle resolvers; at 1 they reduce to greedy exactly.
    bundle_max: int = 3
    # Error in each drone's estimate of its route (roadmap item 16, after
    # Matarić et al. 2003): the policy sees the cost times exp(sigma * z),
    # z ~ N(0, 1) redrawn per (drone, task, tick). Only the bid is wrong; the
    # floor and the route flown use the true cost. 0 is off and bit-identical.
    bid_noise: float = 0.0


@dataclass(frozen=True)
class SimConfig:
    """Root config. One of these fully determines a run, given a command log."""

    seed: int = 42
    # Wall-clock pace of the LIVE server only. A tick is an arbitrary time unit,
    # so this changes how fast a human watches the simulation unfold, not the
    # dynamics: every metric is measured in ticks and is unaffected. The
    # experiment harness runs headless with no sleep at all, so results do not
    # depend on this value. 10 Hz was too fast to follow on the dashboard.
    tick_rate_hz: float = 3.0
    # Broadcast every tick at this pace: 3 Hz of updates is already modest, and
    # halving it again makes drone motion look steppy rather than smooth.
    broadcast_every: int = 1
    dt: float = 1.0  # sim time units per tick

    grid: GridConfig = field(default_factory=GridConfig)
    drones: DroneConfig = field(default_factory=DroneConfig)
    assets: AssetConfig = field(default_factory=AssetConfig)
    tasks: TaskConfig = field(default_factory=TaskConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    weights: BidWeights = field(default_factory=BidWeights)
    weather: WeatherConfig = field(default_factory=WeatherConfig)
    anomalies: AnomalyConfig = field(default_factory=AnomalyConfig)
    idle: IdleConfig = field(default_factory=IdleConfig)
    commitment: CommitmentConfig = field(default_factory=CommitmentConfig)
    trust: TrustConfig = field(default_factory=TrustConfig)
    comms: CommsConfig = field(default_factory=CommsConfig)
    reservations: ReservationConfig = field(default_factory=ReservationConfig)
    altitude: AltitudeConfig = field(default_factory=AltitudeConfig)
    auction: AuctionConfig = field(default_factory=AuctionConfig)

    base_station_count: int = 2
    event_log_size: int = 200
