"""The navigable world: static obstacles, manager no-fly zones, coordinates.

The grid is the single authority on the cell <-> lat/lon transform. The backend
always converts before sending anything over the wire, so the frontend never
does coordinate maths and the two can never disagree.

`revision` is bumped on every mutation. Drones compare it against their own
`grid_rev_seen` to decide whether to replan -- that is the whole mechanism by
which a manager dropping a no-fly zone reroutes the fleet.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import AltitudeConfig, DroneConfig, GridConfig
from .types import Cell, NoFlyZone

DIAGONAL = 1.41421356  # one diagonal step: the constant every route cost is built from


@dataclass(frozen=True)
class Vertical:
    """What a layer change costs, and the layer preferences (ADR 0016 §2-4).

    Energies are in cells of level flight, the unit `Path.cost` has always been
    in, so `SafetyFloor.sortie_energy` prices a climb correctly without knowing
    about altitude.
    """

    ticks_per_layer: float
    up_cells: float  # energy of climbing one layer
    down_cells: float  # descending, at the level-flight drain
    low_factor: float
    heading_factor: float

    @classmethod
    def from_config(cls, altitude: AltitudeConfig, drones: DroneConfig) -> Vertical:
        ticks = altitude.layer_spacing_cells / drones.climb_speed
        per_cell = drones.drain_move / drones.speed  # energy of one cell of level flight
        return cls(
            ticks_per_layer=ticks,
            up_cells=drones.drain_climb * ticks / per_cell,
            down_cells=drones.drain_move * ticks / per_cell,
            low_factor=altitude.low_factor,
            heading_factor=altitude.heading_factor,
        )


class Grid:
    """Occupancy grid over (x, y, layer) with mutable no-fly zones."""

    def __init__(self, config: GridConfig, vertical: Vertical | None = None) -> None:
        self.config = config
        self.width = config.width
        self.height = config.height
        self.layers = config.layers
        self.vertical = vertical or Vertical.from_config(AltitudeConfig(), DroneConfig())
        # Admissible per-layer term for the A* heuristic: the cheaper way to
        # change layer. Zero when flat, where it is never used.
        self.layer_heuristic = (
            min(self.vertical.up_cells, self.vertical.down_cells) if self.layers > 1 else 0.0
        )

        # Static obstacles: buildings, terrain. Shape (layers, height, width).
        self.blocked = np.zeros((self.layers, self.height, self.width), dtype=bool)

        # Dynamic, manager-editable. Kept separate from `blocked` so a zone can
        # be removed without having to remember what was underneath it.
        self.no_fly_zones: dict[str, NoFlyZone] = {}
        self._nfz_mask = np.zeros((self.layers, self.height, self.width), dtype=bool)

        self.revision = 0
        # A* asks for the same cells' neighbours thousands of times a tick, and
        # the answer only changes when the grid does. Keyed on `revision`;
        # add_obstacle_rect, which does not bump it, clears it by hand.
        self._neighbors: dict[Cell, list[tuple[Cell, float]]] = {}
        self._neighbors_revision = 0

    # -- geometry ---------------------------------------------------------

    def in_bounds(self, cell: Cell) -> bool:
        x, y, layer = cell
        return 0 <= x < self.width and 0 <= y < self.height and 0 <= layer < self.layers

    def is_blocked(self, cell: Cell) -> bool:
        """True if this cell cannot be occupied, for any reason."""
        if not self.in_bounds(cell):
            return True
        x, y, layer = cell
        return bool(self.blocked[layer, y, x] or self._nfz_mask[layer, y, x])

    def is_free(self, cell: Cell) -> bool:
        return not self.is_blocked(cell)

    def neighbors(self, cell: Cell) -> list[tuple[Cell, float]]:
        """Valid moves from `cell`, each with its traversal cost.

        8-connected within a layer. Vertical edges (climb/descend) are the 2.5D
        extension: altitude is just another edge type with its own cost, which
        is why no separate "climb vs detour" decision logic is ever needed --
        A* picks whichever is cheaper. See Initial-Plan.md and ADR 0016.

        With layers, a cost also carries the layer preferences (low flight,
        flying against a cruise layer's direction), so it is no longer distance.
        `edge_flight` gives the physical cost of the same edge.

        Callers must not mutate the returned list: it is shared through the memo.
        """
        if self._neighbors_revision != self.revision:
            self._neighbors.clear()
            self._neighbors_revision = self.revision
        cached = self._neighbors.get(cell)
        if cached is None:
            cached = self._neighbors[cell] = self._compute_neighbors(cell)
        return cached

    def _compute_neighbors(self, cell: Cell) -> list[tuple[Cell, float]]:
        x, y, layer = cell
        out: list[tuple[Cell, float]] = []
        layered = self.layers > 1

        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nxt = (x + dx, y + dy, layer)
                if self.is_free(nxt):
                    # Diagonals cost sqrt(2) so paths look natural, not stair-stepped.
                    length = DIAGONAL if dx and dy else 1.0
                    out.append((nxt, self._layer_cost(layer, dx, length) if layered else length))

        if layered:
            v = self.vertical
            for dl, cost in ((-1, v.down_cells), (1, v.up_cells)):
                nxt = (x, y, layer + dl)
                if self.is_free(nxt):
                    out.append((nxt, cost))

        return out

    def _layer_cost(self, layer: int, dx: int, length: float) -> float:
        """A horizontal edge's search cost on `layer` (ADR 0016 §4).

        L0 is dearer, so long legs climb and short hops stay low. With three or
        more layers, odd cruise layers are eastbound and even ones westbound,
        and flying the wrong way costs extra. North-south edges are free on both.
        """
        v = self.vertical
        if layer == 0:
            return length * v.low_factor
        if self.layers >= 3 and ((layer % 2 == 1 and dx < 0) or (layer % 2 == 0 and dx > 0)):
            return length * (1.0 + v.heading_factor)
        return length

    def edge_flight(self, a: Cell, b: Cell, speed: float) -> tuple[float, float]:
        """(ticks, energy in cells) to fly one edge: the physics, without preferences."""
        dl = b[2] - a[2]
        if dl:
            v = self.vertical
            return abs(dl) * v.ticks_per_layer, abs(dl) * (v.up_cells if dl > 0 else v.down_cells)
        length = DIAGONAL if a[0] != b[0] and a[1] != b[1] else 1.0
        return length / speed, length

    def flight_cost(self, start: Cell, cells: list[Cell]) -> float:
        """Physical cost of a route, in cells of level flight: what bids and the floor read."""
        total = 0.0
        previous = start
        for cell in cells:
            if cell != previous:  # a repeated cell is a hover: no distance flown
                total += self.edge_flight(previous, cell, 1.0)[1]
            previous = cell
        return total

    # -- no-fly zones -----------------------------------------------------

    def add_no_fly_zone(self, zone: NoFlyZone) -> None:
        self.no_fly_zones[zone.id] = zone
        self._apply_zone(zone, True)
        self.revision += 1

    def remove_no_fly_zone(self, zone_id: str) -> bool:
        zone = self.no_fly_zones.pop(zone_id, None)
        if zone is None:
            return False
        # Rebuild rather than un-setting this zone's cells: zones can overlap, so
        # clearing one must not punch a hole in another.
        self._rebuild_nfz_mask()
        self.revision += 1
        return True

    def escape_cells(self, cell: Cell) -> frozenset[Cell]:
        """Cells a drone caught inside no-fly zones at `cell` may cross to get out.

        A zone can appear on top of a drone, and A* expands only free cells, so
        one more than a cell deep would have no legal first move at all, not
        even home (ADR 0018 §3). The way out is through the zones it is inside,
        never through a static obstacle or a zone it is not inside. Empty when
        `cell` is not in a zone, which is the only case that costs nothing.
        """
        if not self.in_bounds(cell):
            return frozenset()
        x, y, layer = cell
        if not self._nfz_mask[layer, y, x]:
            return frozenset()
        inside, others = [], []
        for zone in self.no_fly_zones.values():
            if layer in zone.blocked_layers and (x, y) in zone.polygon_cells:
                inside.append(zone)
            else:
                others.append(zone)
        cells = {
            (zx, zy, zl)
            for zone in inside
            for zl in zone.blocked_layers
            if 0 <= zl < self.layers
            for zx, zy in zone.polygon_cells
            if 0 <= zx < self.width and 0 <= zy < self.height and not self.blocked[zl, zy, zx]
        }
        for zone in others:
            for zl in zone.blocked_layers:
                for zx, zy in zone.polygon_cells:
                    cells.discard((zx, zy, zl))
        return frozenset(cells)

    def _apply_zone(self, zone: NoFlyZone, value: bool) -> None:
        for layer in zone.blocked_layers:
            if not 0 <= layer < self.layers:
                continue
            for x, y in zone.polygon_cells:
                if 0 <= x < self.width and 0 <= y < self.height:
                    self._nfz_mask[layer, y, x] = value

    def _rebuild_nfz_mask(self) -> None:
        self._nfz_mask[:] = False
        for zone in self.no_fly_zones.values():
            self._apply_zone(zone, True)

    def add_obstacle_rect(
        self, x0: int, y0: int, x1: int, y1: int, layer: int | None = None
    ) -> None:
        """Mark a static rectangular obstacle on one layer or, with None, on all.

        All is the default because a building or a hill is a volume: one on L0
        only would let 2.5D traffic fly straight over it (ADR 0016 §6).
        """
        x0, x1 = max(0, min(x0, x1)), min(self.width - 1, max(x0, x1))
        y0, y1 = max(0, min(y0, y1)), min(self.height - 1, max(y0, y1))
        layers = slice(None) if layer is None else slice(layer, layer + 1)
        self.blocked[layers, y0 : y1 + 1, x0 : x1 + 1] = True
        self._neighbors.clear()

    # -- coordinate transform ---------------------------------------------

    def cell_to_latlon(self, cell: Cell) -> tuple[float, float]:
        x, y, _ = cell
        return self.xy_to_latlon(float(x), float(y))

    def xy_to_latlon(self, x: float, y: float) -> tuple[float, float]:
        """Continuous grid position -> (lat, lon).

        Takes floats, not a Cell, because drones sit between cells and the map
        needs their smooth position, not a snapped one.
        """
        c = self.config
        return (c.origin_lat + y * c.cell_size_deg, c.origin_lon + x * c.cell_size_deg)

    def latlon_to_cell(self, lat: float, lon: float, layer: int = 0) -> Cell:
        c = self.config
        x = int(round((lon - c.origin_lon) / c.cell_size_deg))
        y = int(round((lat - c.origin_lat) / c.cell_size_deg))
        return (x, y, layer)

    def clamp(self, cell: Cell) -> Cell:
        x, y, layer = cell
        return (
            max(0, min(self.width - 1, x)),
            max(0, min(self.height - 1, y)),
            max(0, min(self.layers - 1, layer)),
        )

    def obstacle_cells(self) -> list[tuple[int, int]]:
        """Static obstacles on layer 0, for the one-time `init` frame."""
        ys, xs = np.nonzero(self.blocked[0])
        return [(int(x), int(y)) for x, y in zip(xs, ys, strict=True)]


class ReservationTable:
    """Space-time reservations: (cell, tick slot) -> drones that claimed it (ADR 0014).

    Slot `k` is the time interval [k, k + 1). Kept out of the Grid on purpose:
    reservations expire constantly, while the grid persists. Baking time into the
    graph would need one copy of it per timestep, which is why A* checks this
    table during search instead.

    A slot can have several holders. With comms on, two drones that cannot hear
    each other can both claim it, and that is exactly the conflict the separation
    metric should then see. `visible` limits whose claims a drone can see.
    """

    def __init__(self) -> None:
        # Bucketed by slot, so expiring the past is a pop rather than a rebuild.
        self._slots: dict[int, dict[Cell, set[str]]] = {}
        self._by_drone: dict[str, set[tuple[Cell, int]]] = {}

    def is_free(
        self,
        cell: Cell,
        time: int,
        drone_id: str,
        visible: frozenset[str] | None = None,
    ) -> bool:
        """Whether no *other* drone that `drone_id` can see holds this slot."""
        bucket = self._slots.get(time)
        if bucket is None:
            return True
        holders = bucket.get(cell)
        if not holders:
            return True
        return all(
            h == drone_id or (visible is not None and h not in visible) for h in holders
        )

    def reserve(self, cell: Cell, time: int, drone_id: str) -> None:
        self._slots.setdefault(time, {}).setdefault(cell, set()).add(drone_id)
        self._by_drone.setdefault(drone_id, set()).add((cell, time))

    def release_drone(self, drone_id: str) -> None:
        for cell, time in self._by_drone.pop(drone_id, ()):
            bucket = self._slots.get(time)
            if bucket is None:
                continue
            holders = bucket.get(cell)
            if holders is not None:
                holders.discard(drone_id)
                if not holders:
                    del bucket[cell]

    def cells_of(self, drone_id: str) -> set[Cell]:
        """Every cell this drone holds a slot on, halo included. For the dashboard."""
        return {cell for cell, _ in self._by_drone.get(drone_id, ())}

    def expire_before(self, time: int) -> None:
        for slot in [k for k in self._slots if k < time]:
            for cell, holders in self._slots.pop(slot).items():
                for h in holders:
                    keys = self._by_drone.get(h)
                    if keys is not None:
                        keys.discard((cell, slot))

    def __len__(self) -> int:
        return sum(len(keys) for keys in self._by_drone.values())
