/** Live headline metrics. The same numbers the experiment harness writes to CSV. */

import type { InitFrame, StateFrame } from '../types';
import { batteryColor, uncertaintyColor } from '../lib/colors';

function Stat({
  label, value, unit, color, title,
}: { label: string; value: string; unit?: string; color?: string; title?: string }) {
  return (
    <div className="stat" title={title}>
      <span className="stat-label">{label}</span>
      <span className="stat-value" style={color ? { color } : undefined}>
        {value}
        {unit && <span className="stat-unit">{unit}</span>}
      </span>
    </div>
  );
}

export function MetricsStrip({ state, init }: { state: StateFrame; init: InitFrame }) {
  const m = state.metrics;
  const severe = m.wind_speed > init.config.max_wind_speed;

  return (
    <div className="metrics-strip">
      <div className="stat-group">
        <Stat label="Tick" value={String(state.tick)} />
      </div>
      <div className="stat-group">
        <Stat label="Open" value={String(m.tasks_open)} />
        <Stat label="Active" value={String(m.tasks_assigned)} />
        <Stat label="Done" value={String(m.tasks_done)} />
      </div>
      <div className="stat-group">
        <Stat
          label="Completion"
          value={(m.completion_rate * 100).toFixed(1)}
          unit="%"
          color={m.completion_rate > 0.9 ? '#4ade80' : '#facc15'}
        />
        <Stat
          label="Mean uncertainty"
          value={m.mean_uncertainty.toFixed(3)}
          color={uncertaintyColor(m.mean_uncertainty)}
        />
      </div>
      <div className="stat-group">
        <Stat
          label="Mean battery"
          value={m.mean_battery.toFixed(0)}
          unit="%"
          color={batteryColor(m.mean_battery)}
        />
        <Stat
          label="Load gini"
          value={m.load_gini.toFixed(3)}
          title="0 = work shared evenly, 1 = one drone doing everything"
        />
        {m.drones_grounded > 0 && (
          <Stat label="Grounded" value={String(m.drones_grounded)} color="#ef4444" />
        )}
      </div>
      <div className="stat-group">
        <Stat
          label="Wind"
          value={m.wind_speed.toFixed(1)}
          unit="m/s"
          color={severe ? '#ef4444' : undefined}
        />
        {severe && <span className="badge-critical">weather hold</span>}
      </div>
    </div>
  );
}
