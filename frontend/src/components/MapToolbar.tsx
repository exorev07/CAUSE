/**
 * Everything that acts on the world, floating over the map it acts on: flag a
 * region, draw a no-fly zone, inject a stressor, switch preemption. The view
 * toggles sit apart in the opposite corner, because they change only what this
 * screen draws, never the run.
 *
 * The toolbar folds to a single button to give the map back; folding does not
 * cancel a drawing in progress (the draw hint has its own Cancel).
 */

import type { CommandAction, StateFrame } from '../types';
import { Icon } from '../lib/icons';
import { usePersistentState, usePresence } from '../lib/motion';

export type DrawMode = 'none' | 'region' | 'nofly';

interface ActionProps {
  state: StateFrame | null;
  send: (action: CommandAction, payload?: Record<string, unknown>) => string;
  drawMode: DrawMode;
  setDrawMode: (m: DrawMode) => void;
  priority: number;
  setPriority: (p: number) => void;
  /** Altitude layers in the world; the zone-ceiling picker shows only above 1. */
  layers: number;
  /** Highest layer a new no-fly zone blocks; layers - 1 means every layer. */
  zoneCeiling: number;
  setZoneCeiling: (l: number) => void;
}

export function MapToolbar({
  state, send, drawMode, setDrawMode, priority, setPriority, layers, zoneCeiling, setZoneCeiling,
}: ActionProps) {
  // A replay owns the world until it plays out; the server refuses these anyway.
  const locked = state?.replay != null;
  // Read back from the server, so the switch shows what the fleet is really doing.
  const preempt = state?.commitment === 'preempt';
  const [open, setOpen] = usePersistentState('toolbar', true);
  const mounted = usePresence(open, 160);

  return (
    <div className="map-toolbar-wrap">
      <button
        className={`toolbar-toggle ${open ? 'open' : ''}`}
        aria-expanded={open}
        aria-label={open ? 'fold the actions' : 'show the actions'}
        title={open ? 'fold the actions' : 'show the actions'}
        onClick={() => setOpen(!open)}
      >
        <Icon name="sliders" />
        {/* Preemption is the one setting worth seeing while folded. */}
        {!open && preempt && <span className="toggle-flag">preempt</span>}
      </button>
      {mounted && (
        <div
          className="map-toolbar"
          data-state={open ? 'open' : 'closed'}
          role="toolbar"
          aria-label="manager actions"
        >
          <div className="tool-group">
            <button
              className={`btn tool ${drawMode === 'region' ? 'on' : ''}`}
              disabled={locked}
              onClick={() => setDrawMode(drawMode === 'region' ? 'none' : 'region')}
              title="drag on the map to flag every asset in a region"
            >
              <Icon name="flag" /> Flag region
            </button>
            <select
              className="tool-select"
              title="priority for the next flagged region"
              value={priority}
              disabled={locked}
              onChange={(e) => setPriority(Number(e.target.value))}
            >
              {[1, 2, 3, 4, 5].map((p) => (
                <option key={p} value={p}>P{p}</option>
              ))}
            </select>
          </div>

          <div className="tool-group">
            <button
              className={`btn tool ${drawMode === 'nofly' ? 'on' : ''}`}
              disabled={locked}
              onClick={() => setDrawMode(drawMode === 'nofly' ? 'none' : 'nofly')}
              title="drag on the map to close an area to flight"
            >
              <Icon name="ban" /> No-fly zone
            </button>
            {layers > 1 && (
              // A restriction with a ceiling: cruise layers above it fly over the zone
              // (ADR 0016 §6). Every layer is the default, as a zone is a volume.
              <select
                className="tool-select"
                title="highest altitude layer the next no-fly zone blocks"
                value={zoneCeiling}
                disabled={locked}
                onChange={(e) => setZoneCeiling(Number(e.target.value))}
              >
                {Array.from({ length: layers }, (_, l) => (
                  <option key={l} value={l}>
                    {l === layers - 1 ? 'all layers' : l === 0 ? 'L0 only' : `L0–L${l}`}
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="tool-sep" />

          <button
            className="btn tool warn"
            disabled={locked}
            onClick={() => send('inject_stress', { priority: 5 })}
            title="flag every asset at priority 5"
          >
            <Icon name="zap" /> Stress
          </button>
          {/* Anomalies, not a priority bump: only an open anomaly makes work
              urgent, and urgency is what preemption acts on. */}
          <button
            className="btn tool warn"
            disabled={locked}
            onClick={() => send('inject_anomalies', {})}
            title="raise an anomaly alert on every asset in one quadrant"
          >
            <Icon name="alert" /> Regional shock
          </button>

          <div className="tool-sep" />

          <label
            className={`switch ${preempt ? 'on' : ''} ${!state || locked ? 'disabled' : ''}`}
            title="pull a drone off routine work for an urgent task no idle drone took"
          >
            <input
              type="checkbox"
              checked={preempt}
              disabled={!state || locked}
              onChange={(e) =>
                send('set_commitment', { policy: e.target.checked ? 'preempt' : 'none' })
              }
            />
            <span className="switch-track"><span className="switch-thumb" /></span>
            Preempt
          </label>
        </div>
      )}
    </div>
  );
}

interface ViewProps {
  showTrails: boolean;
  setShowTrails: (v: boolean) => void;
  showPaths: boolean;
  setShowPaths: (v: boolean) => void;
  showObstacles: boolean;
  setShowObstacles: (v: boolean) => void;
}

export function ViewToggles({
  showTrails, setShowTrails, showPaths, setShowPaths, showObstacles, setShowObstacles,
}: ViewProps) {
  const items: [string, string, boolean, (v: boolean) => void][] = [
    // Named "trail" singular: only the selected drone's history is drawn.
    ['Trail', "the selected drone's travelled path", showTrails, setShowTrails],
    ['Plans', 'planned routes', showPaths, setShowPaths],
    ['Buildings', 'obstacle cells', showObstacles, setShowObstacles],
  ];
  return (
    <div className="view-toggles" role="group" aria-label="map layers">
      <Icon name="layers" />
      {items.map(([label, title, on, set]) => (
        <button
          key={label}
          className={`chip-toggle ${on ? 'on' : ''}`}
          aria-pressed={on}
          title={title}
          onClick={() => set(!on)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
