/** Live headline metrics. The same numbers the experiment harness writes to CSV. */

import type { InitFrame, StateFrame } from '../types';
import { batteryColor, uncertaintyColor } from '../lib/colors';

function Stat({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value" style={color ? { color } : undefined}>{value}</span>
    </div>
  );
}

export function MetricsStrip({ state, init }: { state: StateFrame; init: InitFrame }) {
  const m = state.metrics;
  const severe = m.wind_speed > init.config.max_wind_speed;

  return (
    <div className="metrics-strip">
      <Stat label="tick" value={String(state.tick)} />
      <Stat label="open" value={String(m.tasks_open)} />
      <Stat label="active" value={String(m.tasks_assigned)} />
      <Stat label="done" value={String(m.tasks_done)} />
      <Stat
        label="completion"
        value={`${(m.completion_rate * 100).toFixed(1)}%`}
        color={m.completion_rate > 0.9 ? '#4ade80' : '#facc15'}
      />
      <Stat
        label="mean uncertainty"
        value={m.mean_uncertainty.toFixed(3)}
        color={uncertaintyColor(m.mean_uncertainty)}
      />
      <Stat
        label="mean battery"
        value={`${m.mean_battery.toFixed(0)}%`}
        color={batteryColor(m.mean_battery)}
      />
      {/* Gini: 0 = work shared evenly, 1 = one drone doing everything. */}
      <Stat label="load gini" value={m.load_gini.toFixed(3)} />
      <Stat
        label="wind"
        value={`${m.wind_speed.toFixed(1)} m/s`}
        color={severe ? '#ef4444' : undefined}
      />
      {m.drones_grounded > 0 && (
        <Stat label="grounded" value={String(m.drones_grounded)} color="#ef4444" />
      )}
      {severe && <span className="badge-critical">weather hold</span>}
    </div>
  );
}
