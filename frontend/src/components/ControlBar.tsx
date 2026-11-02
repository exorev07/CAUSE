/** Simulation controls and map layer toggles. */

import { useRef, useState } from 'react';
import type { CommandAction, Recording, StateFrame } from '../types';
import { API_BASE } from '../lib/api';

export type DrawMode = 'none' | 'region' | 'nofly';

interface Props {
  state: StateFrame | null;
  status: string;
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

/**
 * Save the run as (seed, command log), or load one and watch it re-simulate.
 *
 * Insurance for a live demo: a run that went well can be saved and replayed
 * exactly, because the simulation is deterministic given its seed and the
 * commands it received. World controls are locked while a replay plays; once
 * it reaches its last tick the run carries on live and they unlock.
 */
function RunControls({ state }: { state: StateFrame | null }) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const replay = state?.replay ?? null;

  const save = async () => {
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/recording`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const recording = (await res.json()) as Recording;
      const blob = new Blob([JSON.stringify(recording, null, 2)], { type: 'application/json' });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = `cause-seed${recording.seed}-${recording.preset}-t${recording.end_tick}.json`;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (e) {
      setError(`save failed: ${(e as Error).message}`);
    }
  };

  const load = async (file: File) => {
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/replay`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: await file.text(),
      });
      if (!res.ok) {
        // FastAPI puts the reason in `detail`: a string for our 400s, a list for 422s.
        const body = await res.json().catch(() => null);
        const detail = body?.detail;
        throw new Error(typeof detail === 'string' ? detail : 'not a CAUSE recording');
      }
    } catch (e) {
      setError(`replay failed: ${(e as Error).message}`);
    }
  };

  return (
    <div className="group">
      {replay ? (
        <span
          className="pill replay-pill"
          title="world controls unlock when the replay reaches its last tick"
        >
          ▶ replay t{state?.tick}/{replay.end_tick} · cmd {replay.commands_applied}/
          {replay.commands_total}
        </span>
      ) : (
        <span className="muted small" title="world commands recorded in this run">
          ● rec {state?.recorded_commands ?? 0}
        </span>
      )}
      <button onClick={save} title="download this run as seed + command log">
        save run
      </button>
      <button onClick={() => fileInput.current?.click()} title="re-simulate a saved run">
        replay…
      </button>
      <input
        ref={fileInput}
        type="file"
        accept="application/json,.json"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void load(file);
          e.target.value = ''; // so picking the same file again still fires
        }}
      />
      {error && <span className="run-error small">{error}</span>}
    </div>
  );
}

export function ControlBar({
  state, status, send, drawMode, setDrawMode, priority, setPriority,
  layers, zoneCeiling, setZoneCeiling, speed, setSpeed, showTrails, setShowTrails, showPaths, setShowPaths,
  showObstacles, setShowObstacles, onReset,
}: Props) {
  const paused = state?.paused ?? false;
  // A replay owns the world until it plays out; the server refuses these anyway.
  const locked = state?.replay != null;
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
          disabled={locked}
          onClick={() => setDrawMode(drawMode === 'region' ? 'none' : 'region')}
        >
          select region
        </button>
        <button
          className={drawMode === 'nofly' ? 'active' : ''}
          disabled={locked}
          onClick={() => setDrawMode(drawMode === 'nofly' ? 'none' : 'nofly')}
        >
          draw no-fly
        </button>
        {layers > 1 && (
          // A restriction with a ceiling: cruise layers above it fly over the zone
          // (ADR 0016 §6). Every layer is the default, as a zone is a volume.
          <select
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

      <div className="group">
        <button
          className="danger"
          disabled={locked}
          onClick={() => send('inject_stress', { priority: 5 })}
        >
          ⚡ inject stress
        </button>
        {/* Anomalies, not a priority bump: only an open anomaly makes work
            urgent, and urgency is what preemption acts on. */}
        <button
          className="danger"
          title="raise an anomaly alert on every asset in one quadrant"
          disabled={locked}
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
            disabled={!state || locked}
            onChange={(e) =>
              send('set_commitment', { policy: e.target.checked ? 'preempt' : 'none' })
            }
          />{' '}
          preempt
        </label>
        <button onClick={onReset}>reset</button>
      </div>

      <RunControls state={state} />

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
