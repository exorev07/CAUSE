"""Metrics logging to CSV. On from the very first run, never bolted on.

The paper needs eight metrics across a comparison matrix. Retrofitting logging in
November is the standard way a semester project ends up with working code and no
publishable results, so this ships in Step 2 even though nothing reads it yet.

Files per run, at different granularities, because the paper needs different
cuts: `ticks.csv` for time series (recovery curves), `tasks.csv` for per-task
latency distributions, `drones.csv` for load balance and energy, `anomalies.csv`
for anomaly response by severity.

The discipline that matters: **no number enters the paper unless it traces to a
data/runs/<id>/ directory.** `summary.json` is what `analyze.py` reads.
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .anomalies import severity as anomaly_severity
from .types import DroneState, SimState, TaskStatus

if TYPE_CHECKING:
    from .config import SimConfig

# Ticks excluded from time-averaged metrics. Every run starts from random
# initial uncertainty and a docked fleet; averaging over that transient would
# measure the start-up, not the policy. Reporting only -- the run is unaffected.
WARMUP_TICKS = 500

TICK_FIELDS = (
    "tick",
    "tasks_open",
    "tasks_assigned",
    "tasks_done",
    "tasks_failed",
    "mean_uncertainty",
    "max_uncertainty",
    "mean_info_value",
    "mean_battery",
    "min_battery",
    "drones_idle",
    "drones_moving",
    "drones_inspecting",
    "drones_charging",
    "drones_grounded",
    "awards_this_tick",
    "wind_speed",
    "load_gini",
)

TASK_FIELDS = (
    "task_id",
    "asset_id",
    "origin",
    "priority",
    "info_value",
    "status",
    "assigned_drone_id",
    "created_tick",
    "assigned_tick",
    "completed_tick",
    "wait_ticks",
    "service_ticks",
    "total_latency_ticks",
)

DRONE_FIELDS = (
    "drone_id",
    "tasks_completed",
    "distance_travelled",
    "energy_used",
    "flight_time_s",
    "final_battery",
    "final_state",
    "trust",
)

ANOMALY_FIELDS = (
    "asset_id",
    "tick",
    "magnitude",
    "criticality",
    "severity",
    "resolved_tick",
    "response_ticks",
)


def gini(values: list[float]) -> float:
    """Inequality of work across the fleet. 0 = perfectly even, 1 = one drone does all.

    This is the load-balance/fairness metric: are some drones overworked while
    others idle? Chosen over variance because it is scale-free, so runs with
    different task volumes stay comparable.
    """
    if not values:
        return 0.0
    arr = np.sort(np.asarray(values, dtype=float))
    total = arr.sum()
    if total <= 0:
        return 0.0
    n = len(arr)
    index = np.arange(1, n + 1)
    return float((2.0 * (index * arr).sum()) / (n * total) - (n + 1.0) / n)


def tick_row(state: SimState, awards_this_tick: int) -> dict[str, Any]:
    """One row of time-series metrics. Also powers the dashboard's live strip."""
    statuses = [t.status for t in state.tasks.values()]
    batteries = [d.battery for d in state.drones.values()]
    uncertainties = [a.uncertainty for a in state.assets.values()]
    info_values = [a.criticality * a.uncertainty for a in state.assets.values()]
    states = [d.state for d in state.drones.values()]

    return {
        "tick": state.tick,
        "tasks_open": statuses.count(TaskStatus.OPEN),
        "tasks_assigned": statuses.count(TaskStatus.ASSIGNED)
        + statuses.count(TaskStatus.IN_PROGRESS),
        "tasks_done": statuses.count(TaskStatus.DONE),
        "tasks_failed": statuses.count(TaskStatus.FAILED),
        "mean_uncertainty": round(float(np.mean(uncertainties)), 6) if uncertainties else 0.0,
        "max_uncertainty": round(float(np.max(uncertainties)), 6) if uncertainties else 0.0,
        "mean_info_value": round(float(np.mean(info_values)), 6) if info_values else 0.0,
        "mean_battery": round(float(np.mean(batteries)), 4) if batteries else 0.0,
        "min_battery": round(float(np.min(batteries)), 4) if batteries else 0.0,
        "drones_idle": states.count(DroneState.IDLE),
        "drones_moving": states.count(DroneState.MOVING) + states.count(DroneState.RETURNING),
        "drones_inspecting": states.count(DroneState.INSPECTING),
        "drones_charging": states.count(DroneState.CHARGING),
        "drones_grounded": states.count(DroneState.GROUNDED),
        "awards_this_tick": awards_this_tick,
        "wind_speed": round(state.weather.wind_speed, 4),
        "load_gini": round(gini([float(d.tasks_completed) for d in state.drones.values()]), 6),
    }


def comms_summary(state: SimState) -> dict[str, Any]:
    """What range-limited comms cost the fleet (ADR 0013). Zeros with comms off."""
    tx = state.comms_tx
    total = sum(tx.values())
    delays = state.report_delays
    return {
        "comms_out_of_contact_share": (
            round(state.out_of_contact_ticks / state.drone_ticks, 6) if state.drone_ticks else 0.0
        ),
        "comms_tx_heartbeat": tx["heartbeat"],
        "comms_tx_event": tx["event"],
        "comms_tx_request": tx["request"],
        "comms_tx_per_drone_tick": (
            round(total / state.drone_ticks, 4) if state.drone_ticks else 0.0
        ),
        "conflicting_awards": state.conflicting_awards,
        "duplicate_inspections": state.duplicate_inspections,
        "wasted_flight_distance": round(state.wasted_flight_distance, 4),
        # Only inspections that were late: one ground heard at once is not a delay.
        "late_reports": len(delays),
        "mean_report_delay_ticks": round(float(np.mean(delays)), 3) if delays else None,
        # Done but never reported: the run ended with the drone still out of contact.
        "reports_undelivered": sum(len(d.pending_reports) for d in state.drones.values()),
    }


def separation_summary(state: SimState) -> dict[str, Any]:
    """Loss of separation and what reservations cost (ADR 0014)."""
    airborne = state.airborne_ticks
    where = state.separation_where
    return {
        "separation_events": state.separation_events,
        "separation_events_per_1k": (
            round(1000 * state.separation_events / airborne, 4) if airborne else 0.0
        ),
        "separation_events_tight": state.separation_events_tight,
        "separation_events_loose": state.separation_events_loose,
        "separation_pair_ticks": state.separation_pair_ticks,
        "separation_base_zone": where["base_zone"],
        "separation_asset": where["asset"],
        "separation_en_route": where["en_route"],
        "separation_invisible": state.separation_invisible,
        "vertex_conflicts": state.vertex_conflicts,
        "swap_conflicts": state.swap_conflicts,
        "airborne_drone_ticks": airborne,
        "reservation_failures": state.reservation_failures,
        "reservation_replans": state.reservation_replans,
        "reservation_waits": state.reservation_waits,
        "reservation_detour": round(state.reservation_detour, 4),
        # Heartbeat payload: (cell, slot) entries a flying drone carries per tick.
        "reservation_entries_per_drone_tick": (
            round(state.reservation_entries / airborne, 4) if airborne else 0.0
        ),
        # 2.5D (ADR 0016); zero in a flat world.
        "separation_vertical": state.separation_vertical,
        "climb_ticks": round(state.climb_ticks, 4),
        "cruise_distance": round(state.cruise_distance, 4),
        "against_rule_share": (
            round(state.against_rule_distance / state.cruise_distance, 4)
            if state.cruise_distance
            else 0.0
        ),
    }


def trust_summary(state: SimState) -> dict[str, Any]:
    """Defects, false clears and maintenance alerts (ADR 0012).

    Primary: false clears, time to flag a faulty drone, false alerts. Defect
    exposure is secondary; it is dominated by how often assets are revisited at
    all (Finding 22). None, not 0, where there is nothing to measure.
    """
    defects = state.defects
    exposure = np.array(
        [(d.found_tick if d.found_tick is not None else state.tick) - d.tick for d in defects],
        dtype=float,
    )
    weights = np.array([d.criticality for d in defects], dtype=float)
    first_true_alert: dict[str, int] = {}
    for alert in state.maintenance_alerts:
        if alert.faulty:
            first_true_alert.setdefault(alert.drone_id, alert.tick)
    flag_times = [
        first_true_alert[d] - onset
        for d, onset in state.fault_onsets.items()
        if d in first_true_alert
    ]
    began = [d for d, onset in state.fault_onsets.items() if onset <= state.tick]
    return {
        "defects": len(defects),
        "defects_found": sum(1 for d in defects if d.found_tick is not None),
        "false_clears": sum(d.false_clears for d in defects),
        "weighted_defect_exposure_ticks": (
            round(float((exposure * weights).sum() / weights.sum()), 3)
            if defects and weights.sum() > 0
            else None
        ),
        "maintenance_alerts": len(state.maintenance_alerts),
        "false_alerts": sum(1 for a in state.maintenance_alerts if not a.faulty),
        "faulty_drones": len(began),
        "faulty_flagged": len(flag_times),
        "mean_time_to_flag_ticks": round(float(np.mean(flag_times)), 3) if flag_times else None,
        "verification_tasks": state.verification_tasks,
    }


class MetricsLogger:
    """Writes per-tick, per-task and per-drone CSVs plus a summary.

    `run_dir=None` keeps everything in memory, which is what the live server and
    the test suite want -- only the experiment harness needs files on disk.
    """

    def __init__(self, run_dir: Path | None = None, run_id: str | None = None) -> None:
        self.run_id = run_id or datetime.now(UTC).strftime("run-%Y%m%d-%H%M%S")
        self.run_dir = run_dir
        self.rows: list[dict[str, Any]] = []
        self._tick_file = None
        self._tick_writer: csv.DictWriter | None = None

        if run_dir is not None:
            run_dir.mkdir(parents=True, exist_ok=True)
            self._tick_file = (run_dir / "ticks.csv").open("w", newline="", encoding="utf-8")
            self._tick_writer = csv.DictWriter(self._tick_file, fieldnames=TICK_FIELDS)
            self._tick_writer.writeheader()

    def log_tick(self, state: SimState, awards_this_tick: int = 0) -> dict[str, Any]:
        row = tick_row(state, awards_this_tick)
        self.rows.append(row)
        if self._tick_writer is not None:
            self._tick_writer.writerow(row)
        return row

    @property
    def latest(self) -> dict[str, Any]:
        return self.rows[-1] if self.rows else {}

    def write_tasks(self, state: SimState) -> None:
        """Per-task latency breakdown.

        Wait vs. service time are separated deliberately: a slow system might be
        slow because nobody bid (wait) or because the trip was long (service), and
        those have different fixes. The paper needs to tell them apart.
        """
        if self.run_dir is None:
            return
        path = self.run_dir / "tasks.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=TASK_FIELDS)
            writer.writeheader()
            for task in state.tasks.values():
                wait = (
                    task.assigned_tick - task.created_tick
                    if task.assigned_tick is not None
                    else None
                )
                service = (
                    task.completed_tick - task.assigned_tick
                    if task.completed_tick is not None and task.assigned_tick is not None
                    else None
                )
                total = (
                    task.completed_tick - task.created_tick
                    if task.completed_tick is not None
                    else None
                )
                writer.writerow(
                    {
                        "task_id": task.id,
                        "asset_id": task.asset_id,
                        "origin": task.origin,
                        "priority": task.priority,
                        "info_value": round(task.info_value, 6),
                        "status": task.status.value,
                        "assigned_drone_id": task.assigned_drone_id or "",
                        "created_tick": task.created_tick,
                        "assigned_tick": task.assigned_tick
                        if task.assigned_tick is not None
                        else "",
                        "completed_tick": task.completed_tick
                        if task.completed_tick is not None
                        else "",
                        "wait_ticks": wait if wait is not None else "",
                        "service_ticks": service if service is not None else "",
                        "total_latency_ticks": total if total is not None else "",
                    }
                )

    def write_drones(self, state: SimState) -> None:
        if self.run_dir is None:
            return
        path = self.run_dir / "drones.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=DRONE_FIELDS)
            writer.writeheader()
            for drone in state.drones.values():
                writer.writerow(
                    {
                        "drone_id": drone.id,
                        "tasks_completed": drone.tasks_completed,
                        "distance_travelled": round(drone.distance_travelled, 4),
                        "energy_used": round(drone.energy_used, 4),
                        "flight_time_s": round(drone.flight_time_s, 2),
                        "final_battery": round(drone.battery, 4),
                        "final_state": drone.state.value,
                        "trust": round(drone.trust, 4),
                    }
                )

    def write_anomalies(self, state: SimState) -> None:
        """One row per anomaly, so response can be cut by severity.

        The summary's single mean cannot show whether a preemption threshold
        trades slow answers on mild alerts for fast ones on severe alerts.
        """
        if self.run_dir is None:
            return
        path = self.run_dir / "anomalies.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=ANOMALY_FIELDS)
            writer.writeheader()
            for record in state.anomalies:
                resolved = record.resolved_tick
                writer.writerow(
                    {
                        "asset_id": record.asset_id,
                        "tick": record.tick,
                        "magnitude": round(record.magnitude, 6),
                        "criticality": round(record.criticality, 6),
                        "severity": round(anomaly_severity(record), 6),
                        "resolved_tick": "" if resolved is None else resolved,
                        "response_ticks": "" if resolved is None else resolved - record.tick,
                    }
                )

    def summarise(self, state: SimState, config: SimConfig, policy_name: str) -> dict[str, Any]:
        """Headline numbers for one run -- the unit `analyze.py` aggregates."""
        # A manager-cancelled task is neither done nor missed. Experiments never
        # cancel, so every recorded summary is unchanged.
        tasks = [t for t in state.tasks.values() if t.status != TaskStatus.CANCELLED]
        done = [t for t in tasks if t.status == TaskStatus.DONE]
        latencies = [
            t.completed_tick - t.created_tick
            for t in done
            if t.completed_tick is not None
        ]
        waits = [
            t.assigned_tick - t.created_tick for t in done if t.assigned_tick is not None
        ]
        completed_counts = [float(d.tasks_completed) for d in state.drones.values()]
        steady = self.rows[WARMUP_TICKS:]
        answered = [a for a in state.anomalies if a.resolved_tick is not None]
        responses = np.array([a.resolved_tick - a.tick for a in answered], dtype=float)
        weights = np.array([a.criticality for a in answered], dtype=float)
        total_distance = sum(d.distance_travelled for d in state.drones.values())

        return {
            "run_id": self.run_id,
            "policy": policy_name,
            "seed": config.seed,
            "ticks": state.tick,
            "tasks_created": len(tasks),
            "tasks_completed": len(done),
            # Of the work the system generated, how much did it actually finish?
            "completion_rate": round(len(done) / len(tasks), 6) if tasks else 0.0,
            "mean_latency_ticks": round(float(np.mean(latencies)), 3) if latencies else None,
            "p95_latency_ticks": (
                round(float(np.percentile(latencies, 95)), 3) if latencies else None
            ),
            "mean_wait_ticks": round(float(np.mean(waits)), 3) if waits else None,
            "total_energy": round(sum(d.energy_used for d in state.drones.values()), 4),
            "total_distance": round(sum(d.distance_travelled for d in state.drones.values()), 4),
            "load_gini": round(gini(completed_counts), 6),
            # Mean criticality x uncertainty over assets and steady-state ticks:
            # how much the fleet does not know, weighted by what it costs not to
            # know it. The primary metric for idle policies (ADR 0009), because a
            # drone already parked at an asset makes that task's latency ~0 by
            # construction and so flatters repositioning (Finding 10).
            "mean_risk_exposure": (
                round(float(np.mean([r["mean_info_value"] for r in steady])), 6)
                if steady
                else None
            ),
            "preemptions": state.preemptions,
            # Churn from any commitment mode (ADR 0019 §D), per completed task so
            # runs that finish different amounts of work compare fairly.
            "reallocations": state.reallocations,
            "reallocations_per_task": (
                round(state.reallocations / len(done), 6) if done else None
            ),
            # Cells flown towards tasks later taken away, as a share of all flying.
            "wasted_distance_share": (
                round(state.wasted_distance / total_distance, 6) if total_distance else None
            ),
            "decommit_held_ticks": state.decommit_held_ticks,
            "bundle_appends": state.bundle_appends,
            "bundle_promotions": state.bundle_promotions,
            **trust_summary(state),
            "total_reposition_distance": round(
                sum(d.reposition_distance for d in state.drones.values()), 4
            ),
            # None, not 0, when no anomaly was answered: "instant" would be a lie.
            "anomalies": len(state.anomalies),
            "anomalies_unresolved": len(state.anomalies) - len(answered),
            "mean_anomaly_response_ticks": (
                round(float(responses.mean()), 3) if answered else None
            ),
            # Criticality-weighted: answering a spike on a substation fast should
            # count for more than answering one on a lamp post.
            "weighted_anomaly_response_ticks": (
                round(float((responses * weights).sum() / weights.sum()), 3)
                if answered and weights.sum() > 0
                else None
            ),
            "drones_grounded": sum(
                1 for d in state.drones.values() if d.state == DroneState.GROUNDED
            ),
            "final_mean_uncertainty": round(
                float(np.mean([a.uncertainty for a in state.assets.values()])), 6
            )
            if state.assets
            else 0.0,
            **comms_summary(state),
            **separation_summary(state),
        }

    def finalise(self, state: SimState, config: SimConfig, policy_name: str) -> dict[str, Any]:
        """Close files and write tasks.csv, drones.csv, config.json, summary.json.

        The config snapshot is what makes a run reproducible months later: seed
        plus config plus command log fully determines it.
        """
        summary = self.summarise(state, config, policy_name)

        if self._tick_file is not None:
            self._tick_file.close()
            self._tick_file = None
            self._tick_writer = None

        if self.run_dir is not None:
            self.write_tasks(state)
            self.write_drones(state)
            self.write_anomalies(state)
            (self.run_dir / "config.json").write_text(
                json.dumps(asdict(config), indent=2), encoding="utf-8"
            )
            (self.run_dir / "summary.json").write_text(
                json.dumps(summary, indent=2), encoding="utf-8"
            )

        return summary
