/**
 * Per-drone status, with the bid-explainability breakdown.
 *
 * The explainability row is the payoff of keeping `components` on every Bid: the
 * numbers were already computed for the auction, so showing *why* a drone won is
 * free. It is also the interpretability story for an otherwise opaque policy.
 */

import { useEffect, useRef } from 'react';
import type { AwardFrame, DroneFrame, MaintenanceStateName, StateFrame } from '../types';
import { batteryColor, STATE_COLORS } from '../lib/colors';
import { Chevron, Collapse } from './Collapse';

interface Props {
  open: boolean;
  onToggle: () => void;
  state: StateFrame;
  /** Each drone's most recent award, held across frames by the socket hook. */
  lastAwards: Map<string, AwardFrame>;
  selectedDrone: string | null;
  onSelectDrone: (id: string | null) => void;
  minBatteryToBid: number;
  trustEnabled: boolean;
  trustAlertThreshold: number;
  /** 0 in a flat world, where there is no altitude to show. */
  layerSpacingM: number;
}

const MAINTENANCE_LABELS: Record<Exclude<MaintenanceStateName, 'ok'>, string> = {
  alerted: 'service due',
  in_service: 'in service',
};

/** Shown only when it says something: a healthy drone carries no badge. */
function MaintenanceBadge({ state }: { state: MaintenanceStateName }) {
  if (state === 'ok') return null;
  return <span className={`maint-badge ${state}`}>{MAINTENANCE_LABELS[state]}</span>;
}

/** Trust, drawn under the battery bar with the alert threshold where the floor sits. */
function trustColor(trust: number, threshold: number): string {
  return trust < threshold ? '#f87171' : trust < (1 + threshold) / 2 ? '#fbbf24' : '#a78bfa';
}

/** Signed contributions, largest magnitude first — biggest driver on top. */
function BidBreakdown({ award }: { award: AwardFrame }) {
  const entries = Object.entries(award.components)
    .filter(([, v]) => Math.abs(v) > 1e-6)
    .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));

  if (entries.length === 0) return null;
  const scale = Math.max(...entries.map(([, v]) => Math.abs(v)), 1e-6);

  return (
    <div className="breakdown">
      <div className="breakdown-head">
        won at {award.value.toFixed(3)}
        {award.runner_up_drone_id && (
          <span className="muted">
            {' '}
            · runner-up {award.runner_up_drone_id} @{' '}
            {award.runner_up_value?.toFixed(3)}
          </span>
        )}
      </div>
      {entries.map(([key, value]) => (
        <div key={key} className="breakdown-row">
          <span className="breakdown-label">{key}</span>
          <span className="breakdown-bar">
            <span
              className="breakdown-fill"
              style={{
                width: `${(Math.abs(value) / scale) * 100}%`,
                background: value >= 0 ? '#4ade80' : '#f87171',
              }}
            />
          </span>
          <span className={`breakdown-value ${value >= 0 ? 'pos' : 'neg'}`}>
            {value >= 0 ? '+' : ''}
            {value.toFixed(3)}
          </span>
        </div>
      ))}
    </div>
  );
}

function DroneRow({
  drone,
  award,
  selected,
  onSelect,
  minBatteryToBid,
  trustEnabled,
  trustAlertThreshold,
  layerSpacingM,
}: {
  drone: DroneFrame;
  award: AwardFrame | undefined;
  selected: boolean;
  onSelect: () => void;
  minBatteryToBid: number;
  trustEnabled: boolean;
  trustAlertThreshold: number;
  layerSpacingM: number;
}) {
  const belowFloor = drone.battery < minBatteryToBid;
  const tColor = trustColor(drone.trust, trustAlertThreshold);

  // Selecting from the map can pick a drone scrolled out of the list, and the
  // detail card opens below the row; bring both into view once it has unfolded.
  const rowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!selected) return;
    const t = setTimeout(
      () => rowRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }),
      260,
    );
    return () => clearTimeout(t);
  }, [selected]);

  return (
    <div ref={rowRef} className={`drone-row ${selected ? 'selected' : ''}`}>
      <button className="drone-line" onClick={onSelect} aria-expanded={selected}>
        <span className="dot" style={{ background: STATE_COLORS[drone.state] }} />
        <span className="drone-id">{drone.id}</span>
        <span className="drone-state">{drone.state}</span>
        <span className="drone-badges">
          <MaintenanceBadge state={drone.maintenance} />
          {!drone.in_contact && <span className="maint-badge no-link">no link</span>}
          {belowFloor && (
            <span className="maint-badge low" title="below the bid floor: cannot take work">
              low
            </span>
          )}
        </span>
        <span
          className="bars"
          title={`battery ${drone.battery.toFixed(0)}%${trustEnabled ? ` · trust ${drone.trust.toFixed(2)}` : ''}`}
        >
          <span className="bar">
            <span
              className="bar-fill"
              style={{ width: `${drone.battery}%`, background: batteryColor(drone.battery) }}
            />
            {/* Where the hard floor sits: below this the drone cannot bid at all. */}
            <span className="bar-floor" style={{ left: `${minBatteryToBid}%` }} />
          </span>
          {trustEnabled && (
            <span className="bar thin">
              <span className="bar-fill" style={{ width: `${drone.trust * 100}%`, background: tColor }} />
              <span className="bar-floor" style={{ left: `${trustAlertThreshold * 100}%` }} />
            </span>
          )}
        </span>
        <span className="drone-pct" style={{ color: batteryColor(drone.battery) }}>
          {drone.battery.toFixed(0)}%
        </span>
        <span className="drone-done" title="tasks completed">{drone.tasks_completed}</span>
      </button>

      <Collapse open={selected}>
        <div className="drone-detail">
          <dl>
            <dt>task</dt>
            <dd className="wide">
              {drone.task_id ?? '—'}
              {drone.eta_ticks !== null && <span className="muted"> · eta {drone.eta_ticks}t</span>}
            </dd>
            {drone.bundle.length > 1 && (
              // Queued after the current task (ADR 0017); numbered the same on the map.
              <>
                <dt>then</dt>
                <dd className="wide">{drone.bundle.slice(1).join(' → ')}</dd>
              </>
            )}
            <dt>trust</dt>
            <dd style={trustEnabled ? { color: tColor } : undefined}>{drone.trust.toFixed(2)}</dd>
            <dt>flight</dt>
            <dd>{drone.flight_time_s.toFixed(0)} s</dd>
            <dt>heading</dt>
            <dd>
              {drone.heading.toFixed(0)}&deg; · {drone.speed.toFixed(1)} c/t
            </dd>
            {layerSpacingM > 0 && (
              // L0 flies one spacing above ground: 30 / 60 / 90 m at the default.
              <>
                <dt>alt</dt>
                <dd>
                  {((drone.alt + 1) * layerSpacingM).toFixed(0)} m · L{drone.layer}
                  {drone.alt !== drone.layer && ' (changing)'}
                </dd>
              </>
            )}
          </dl>
          {award && <BidBreakdown award={award} />}
        </div>
      </Collapse>
    </div>
  );
}

export function FleetPanel({
  open,
  onToggle,
  state,
  lastAwards,
  selectedDrone,
  onSelectDrone,
  minBatteryToBid,
  trustEnabled,
  trustAlertThreshold,
  layerSpacingM,
}: Props) {
  // Only while it explains the task the drone is on: a finished task's bid is history.
  const awardFor = (drone: DroneFrame) => {
    const award = lastAwards.get(drone.id);
    return award && award.task_id === drone.task_id ? award : undefined;
  };

  return (
    <section className={`panel panel-fleet ${open ? '' : 'collapsed'}`}>
      <button className="panel-head" onClick={onToggle} aria-expanded={open}>
        Fleet
        <span className="spacer" />
        <span className="panel-meta">
          {state.drones.length - state.metrics.drones_idle} of {state.drones.length} active
        </span>
        <Chevron />
      </button>
      <div className="panel-body" inert={!open}>
        <div className="fleet-cols" aria-hidden="true">
          <span>drone</span>
          <span className="spacer" />
          <span>{trustEnabled ? 'battery / trust' : 'battery'}</span>
          <span className="col-done">done</span>
        </div>
        <div className="scroll">
          {state.drones.map((drone) => (
            <DroneRow
              key={drone.id}
              drone={drone}
              award={awardFor(drone)}
              selected={selectedDrone === drone.id}
              onSelect={() => onSelectDrone(selectedDrone === drone.id ? null : drone.id)}
              minBatteryToBid={minBatteryToBid}
              trustEnabled={trustEnabled}
              trustAlertThreshold={trustAlertThreshold}
              layerSpacingM={layerSpacingM}
            />
          ))}
        </div>
      </div>
    </section>
  );
}
