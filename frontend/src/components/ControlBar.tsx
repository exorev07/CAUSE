/** Simulation controls and map layer toggles. */

import type { CommandAction, StateFrame } from '../types';

export type DrawMode = 'none' | 'region' | 'nofly';

interface Props {
  state: StateFrame | null;
  status: string;
  send: (action: CommandAction, payload?: Record<string, unknown>) => string;
  drawMode: DrawMode;
  setDrawMode: (m: DrawMode) => void;
  priority: number;
  setPriority: (p: number) => void;
  speed: number;
  setSpeed: (s: number) => void;
  showTrails: boolean;
  setShowTrails: (v: boolean) => void;
  showPaths: boolean;
  setShowPaths: (v: boolean) => void;
  showObstacles: boolean;
  setShowObstacles: (v: boolean) => void;
  onReset: () => void;
}

export function ControlBar({
  state, status, send, drawMode, setDrawMode, priority, setPriority,
  speed, setSpeed, showTrails, setShowTrails, showPaths, setShowPaths,
  showObstacles, setShowObstacles, onReset,
}: Props) {
  const paused = state?.paused ?? false;
  // Read back from the server, so the box shows what the fleet is really doing.
  const preempt = state?.commitment === 'preempt';

  return (
    <div className="controlbar">
      <div className="brand">
        CAUSE
        <span className="muted small">auction-based UAV inspection</span>
      </div>

      <span className={`status status-${status}`}>{status}</span>

      <div className="group">
        <button onClick={() => send('set_pause', { paused: !paused })}>
          {paused ? '▶ resume' : '⏸ pause'}
        </button>
        <button disabled={!paused} onClick={() => send('step', { ticks: 10 })}>
          step 10
        </button>
      </div>

      <div className="group">
        <label className="muted small">speed</label>
        {/* 0.5x is for talking through what the fleet is doing; the high
            multipliers are for fast-forwarding to an interesting state. */}
        {[0.5, 1, 2, 4, 8].map((m) => (
          <button
            key={m}
            className={speed === m ? 'active' : ''}
            onClick={() => {
              setSpeed(m);
              send('set_speed', { multiplier: m });
            }}
          >
            {m}x
          </button>
        ))}
      </div>

      <div className="group">
        <label className="muted small">priority</label>
        <input
          type="range" min={1} max={5} value={priority}
          onChange={(e) => setPriority(Number(e.target.value))}
        />
        <span className="pill">{priority}</span>
        <button
          className={drawMode === 'region' ? 'active' : ''}
          onClick={() => setDrawMode(drawMode === 'region' ? 'none' : 'region')}
        >
          select region
        </button>
        <button
          className={drawMode === 'nofly' ? 'active' : ''}
          onClick={() => setDrawMode(drawMode === 'nofly' ? 'none' : 'nofly')}
        >
          draw no-fly
        </button>
      </div>

      <div className="group">
        <button
          className="danger"
          onClick={() => send('inject_stress', { priority: 5 })}
        >
          ⚡ inject stress
        </button>
        {/* Anomalies, not a priority bump: only an open anomaly makes work
            urgent, and urgency is what preemption acts on. */}
        <button
          className="danger"
          title="raise an anomaly alert on every asset in one quadrant"
          onClick={() => send('inject_anomalies', {})}
        >
          ⚠ regional shock
        </button>
        <label
          className="toggle-preempt"
          title="pull a drone off routine work for an urgent task no idle drone took"
        >
          <input
            type="checkbox"
            checked={preempt}
            disabled={!state}
            onChange={(e) =>
              send('set_commitment', { policy: e.target.checked ? 'preempt' : 'none' })
            }
          />{' '}
          preempt
        </label>
        <button onClick={onReset}>reset</button>
      </div>

      <span className="spacer" />

      <div className="group toggles">
        {/* Named "trail" singular: only the selected drone's history is drawn. */}
        <label title="shows the selected drone's travelled path">
          <input type="checkbox" checked={showTrails}
            onChange={(e) => setShowTrails(e.target.checked)} /> trail</label>
        <label><input type="checkbox" checked={showPaths}
          onChange={(e) => setShowPaths(e.target.checked)} /> plans</label>
        <label><input type="checkbox" checked={showObstacles}
          onChange={(e) => setShowObstacles(e.target.checked)} /> buildings</label>
      </div>
    </div>
  );
}
