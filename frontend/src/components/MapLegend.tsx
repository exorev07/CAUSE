/**
 * What the map's colours mean. Drones are coloured by state and assets by belief
 * uncertainty; without a key, a viewer reads the green asset and the green
 * inspecting drone as the same thing.
 */

import type { DroneStateName } from '../types';
import { STATE_COLORS, UNCERTAINTY_STOPS } from '../lib/colors';
import { usePersistentState } from '../lib/motion';
import { Chevron, Collapse } from './Collapse';

const STATES = Object.keys(STATE_COLORS) as DroneStateName[];

export function MapLegend() {
  const [open, setOpen] = usePersistentState('legend', true);

  return (
    <div className="legend">
      <button className="legend-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        Legend <Chevron />
      </button>
      <Collapse open={open}>
        <div className="legend-body">
          <div className="legend-title">Drones, by state</div>
          <div className="legend-states">
            {STATES.map((s) => (
              // A small quad, the shape they have on the map: the asset ramp
              // shares hues with the states, and shape is what separates them.
              <span key={s} className="legend-item">
                <svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true">
                  <g fill={STATE_COLORS[s]}>
                    <circle cx="2.5" cy="2.5" r="2.2" />
                    <circle cx="9.5" cy="2.5" r="2.2" />
                    <circle cx="2.5" cy="9.5" r="2.2" />
                    <circle cx="9.5" cy="9.5" r="2.2" />
                    <rect x="4" y="4" width="4" height="4" rx="1" />
                  </g>
                </svg>
                {s}
              </span>
            ))}
          </div>
          <div className="legend-title">Assets, by uncertainty</div>
          <div className="legend-ramp">
            {UNCERTAINTY_STOPS.map((s) => (
              <span key={s.color} style={{ background: s.color }} />
            ))}
          </div>
          <div className="legend-ramp-labels">
            <span>known</span>
            <span>stale</span>
          </div>
        </div>
      </Collapse>
    </div>
  );
}
