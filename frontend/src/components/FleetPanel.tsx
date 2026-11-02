/**
 * Per-drone status, with the bid-explainability breakdown.
 *
 * The explainability row is the payoff of keeping `components` on every Bid: the
 * numbers were already computed for the auction, so showing *why* a drone won is
 * free. It is also the interpretability story for an otherwise opaque policy.
 */

import type { AwardFrame, DroneFrame, MaintenanceStateName, StateFrame } from '../types';
import { batteryColor, STATE_COLORS } from '../lib/colors';

interface Props {
  state: StateFrame;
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

/** Same shape as the battery bar, with the alert threshold where the floor sits. */
function TrustBar({ trust, threshold }: { trust: number; threshold: number }) {
  const color = trust < threshold ? '#f87171' : trust < (1 + threshold) / 2 ? '#fbbf24' : '#a78bfa';
  return (
    <div className="battery trust">
      <div className="battery-track">
        <div className="battery-fill" style={{ width: `${trust * 100}%`, background: color }} />
        <div className="battery-floor" style={{ left: `${threshold * 100}%` }} />
      </div>
      <span className="battery-label" style={{ color }}>
        {trust.toFixed(2)}
      </span>
    </div>
  );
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

  return (
    <div className={`drone-row ${selected ? 'selected' : ''}`} onClick={onSelect}>
      <div className="drone-row-head">
        <span className="dot" style={{ background: STATE_COLORS[drone.state] }} />
        <strong>{drone.id}</strong>
        <span className="muted">{drone.state}</span>
        <MaintenanceBadge state={drone.maintenance} />
        {!drone.in_contact && <span className="maint-badge no-link">no link</span>}
        <span className="spacer" />
        <span className="muted small">{drone.tasks_completed} done</span>
      </div>

      <div className="battery">
        <div className="battery-track">
          <div
            className="battery-fill"
            style={{
              width: `${drone.battery}%`,
              background: batteryColor(drone.battery),
            }}
          />
          {/* Where the hard floor sits: below this the drone cannot bid at all. */}
          <div className="battery-floor" style={{ left: `${minBatteryToBid}%` }} />
        </div>
        <span className="battery-label" style={{ color: batteryColor(drone.battery) }}>
          {drone.battery.toFixed(0)}%
        </span>
      </div>

      {trustEnabled && <TrustBar trust={drone.trust} threshold={trustAlertThreshold} />}

      {belowFloor && <div className="floor-note">below bid floor</div>}

      {selected && (
        <div className="drone-detail">
          <div>
            task <strong>{drone.task_id ?? '—'}</strong>
            {drone.eta_ticks !== null && ` · eta ${drone.eta_ticks}t`}
          </div>
          {drone.bundle.length > 1 && (
            // Queued after the current task (ADR 0017); numbered the same on the map.
            <div>
              then <strong>{drone.bundle.slice(1).join(' → ')}</strong>
            </div>
          )}
          <div>
            trust {drone.trust.toFixed(2)} · flight {drone.flight_time_s.toFixed(0)}s
          </div>
          <div>
            heading {drone.heading.toFixed(0)}&deg; · {drone.speed.toFixed(1)} c/t
          </div>
          {layerSpacingM > 0 && (
            // L0 flies one spacing above ground: 30 / 60 / 90 m at the default.
            <div>
              alt {((drone.alt + 1) * layerSpacingM).toFixed(0)} m · L{drone.layer}
              {drone.alt !== drone.layer && ' (changing)'}
            </div>
          )}
          {award && <BidBreakdown award={award} />}
        </div>
      )}
    </div>
  );
}

export function FleetPanel({
  state,
  selectedDrone,
  onSelectDrone,
  minBatteryToBid,
  trustEnabled,
  trustAlertThreshold,
  layerSpacingM,
}: Props) {
  // Awards arrive only on ticks where the auction cleared, so hold the most
  // recent one per drone rather than clearing the panel between rounds.
  const awardByDrone = new Map<string, AwardFrame>();
  for (const award of state.awards) awardByDrone.set(award.drone_id, award);

  return (
    <div className="panel">
      <div className="panel-title">
        Fleet
        <span className="muted small">
          {state.drones.length - state.metrics.drones_idle} active
        </span>
      </div>
      <div className="scroll">
        {state.drones.map((drone) => (
          <DroneRow
            key={drone.id}
            drone={drone}
            award={awardByDrone.get(drone.id)}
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
  );
}
