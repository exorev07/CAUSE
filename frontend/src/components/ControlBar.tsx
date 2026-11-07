/**
 * The header: simulation control and record/replay. Manager actions on the world
 * live on the map (MapToolbar), so this bar only ever changes how the run plays.
 */

import { useRef, useState } from 'react';
import type { CommandAction, Recording, StateFrame } from '../types';
import { API_BASE } from '../lib/api';
import { Icon } from '../lib/icons';

interface Props {
  state: StateFrame | null;
  status: string;
  send: (action: CommandAction, payload?: Record<string, unknown>) => string;
  speed: number;
  setSpeed: (s: number) => void;
  onReset: () => void;
  metricsOpen: boolean;
  setMetricsOpen: (v: boolean) => void;
  sidebarOpen: boolean;
  setSidebarOpen: (v: boolean) => void;
}

const STATUS_LABELS: Record<string, string> = {
  open: 'live',
  connecting: 'connecting',
  closed: 'offline',
};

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
    <div className="cluster">
      {error && <span className="run-error">{error}</span>}
      {replay ? (
        <span className="chip chip-replay" title="world controls unlock when the replay reaches its last tick">
          <Icon name="play" size={10} />
          replay t{state?.tick}/{replay.end_tick} · cmd {replay.commands_applied}/
          {replay.commands_total}
        </span>
      ) : (
        <span className="chip" title="world commands recorded in this run">
          <span className="rec-dot" />
          {state?.recorded_commands ?? 0} recorded
        </span>
      )}
      <button className="btn ghost" onClick={save} title="download this run as seed + command log">
        <Icon name="download" /> Save run
      </button>
      <button
        className="btn ghost"
        onClick={() => fileInput.current?.click()}
        title="re-simulate a saved run"
      >
        <Icon name="upload" /> Replay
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
    </div>
  );
}

/** Show or hide one part of the screen; pressed while it is showing. */
function PanelToggle({
  icon, label, open, setOpen,
}: { icon: 'chart' | 'sidebar'; label: string; open: boolean; setOpen: (v: boolean) => void }) {
  return (
    <button
      className={`btn icon-btn ghost panel-toggle ${open ? 'shown' : ''}`}
      aria-pressed={open}
      title={`${open ? 'hide' : 'show'} ${label}`}
      aria-label={label}
      onClick={() => setOpen(!open)}
    >
      <Icon name={icon} />
    </button>
  );
}

export function ControlBar({
  state, status, send, speed, setSpeed, onReset,
  metricsOpen, setMetricsOpen, sidebarOpen, setSidebarOpen,
}: Props) {
  const paused = state?.paused ?? false;

  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand-mark">CAUSE</span>
        <span className="brand-sub">UAV inspection fleet</span>
      </div>

      <span className={`conn conn-${status}`}>
        <span className="conn-dot" />
        {STATUS_LABELS[status] ?? status}
      </span>

      <div className="divider" />

      <div className="cluster">
        <button
          className="btn icon-btn"
          onClick={() => send('set_pause', { paused: !paused })}
          title={paused ? 'resume' : 'pause'}
          aria-label={paused ? 'resume' : 'pause'}
        >
          <Icon name={paused ? 'play' : 'pause'} />
        </button>
        <button
          className="btn icon-btn"
          disabled={!paused}
          onClick={() => send('step', { ticks: 10 })}
          title="advance 10 ticks (while paused)"
          aria-label="step 10 ticks"
        >
          <Icon name="step" />
        </button>

        {/* 0.5x is for talking through what the fleet is doing; the high
            multipliers are for fast-forwarding to an interesting state. */}
        <div className="segmented" role="group" aria-label="simulation speed">
          {[0.5, 1, 2, 4, 8].map((m) => (
            <button
              key={m}
              className={speed === m ? 'on' : ''}
              onClick={() => {
                setSpeed(m);
                send('set_speed', { multiplier: m });
              }}
            >
              {m}×
            </button>
          ))}
        </div>

        <button className="btn ghost" onClick={onReset} title="restart the world from its seed">
          <Icon name="reset" /> Reset
        </button>
      </div>

      <span className="spacer" />

      <RunControls state={state} />

      <div className="divider" />

      <div className="cluster tight" role="group" aria-label="panels">
        <PanelToggle icon="chart" label="metrics" open={metricsOpen} setOpen={setMetricsOpen} />
        <PanelToggle icon="sidebar" label="fleet and tasks" open={sidebarOpen} setOpen={setSidebarOpen} />
      </div>
    </header>
  );
}
