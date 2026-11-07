/**
 * Recovery after a regional shock: claim #1 shown live rather than in a table.
 *
 * The chart is open anomaly alerts over time, with a marker at each shock. The
 * table under it is per shock, tagged with whether preemption was on when it
 * hit, so firing one shock with the toggle off and one with it on puts the two
 * recoveries side by side. Numbers use the definitions of
 * experiments/recovery.py (an asset is answered at its first inspection after
 * the shock), so what the demo shows is what the paper measures.
 *
 * A single live run is an illustration, not evidence: the cited comparison is
 * the 20-seed campaign. Same seed + same shock tick (reset, then shock) is the
 * closest the live view gets to a controlled pair.
 */

import { useState } from 'react';
import type { HistoryPoint } from '../hooks/useSimSocket';
import type { ShockFrame } from '../types';
import { usePersistentState } from '../lib/motion';
import { Chevron, Collapse } from './Collapse';

const W = 300;
const H = 66;
const PAD = { top: 8, right: 6, bottom: 14, left: 22 };
const LINE = '#38bdf8';

function RecoveryChart({ history, shocks }: { history: HistoryPoint[]; shocks: ShockFrame[] }) {
  const [hover, setHover] = useState<HistoryPoint | null>(null);
  if (history.length < 2) {
    return <div className="muted shock-empty">collecting history…</div>;
  }

  const t0 = history[0].tick;
  const t1 = history[history.length - 1].tick;
  const peak = Math.max(1, ...history.map((p) => p.anomaliesOpen));
  // Round the y-axis up to a readable top so the gridline label is a clean number.
  const top = peak <= 5 ? 5 : Math.ceil(peak / 5) * 5;
  const x = (tick: number) =>
    PAD.left + ((tick - t0) / Math.max(1, t1 - t0)) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + (1 - v / top) * (H - PAD.top - PAD.bottom);

  const line = history.map((p, i) => `${i ? 'L' : 'M'}${x(p.tick)},${y(p.anomaliesOpen)}`).join('');

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * W;
    const tick = t0 + ((px - PAD.left) / (W - PAD.left - PAD.right)) * (t1 - t0);
    let best = history[0];
    for (const p of history) if (Math.abs(p.tick - tick) < Math.abs(best.tick - tick)) best = p;
    setHover(best);
  };

  return (
    <div className="shock-chart">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        width="100%"
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
        role="img"
        aria-label="open anomaly alerts over time"
      >
        {[0, top / 2, top].map((v) => (
          <g key={v}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(v)} y2={y(v)} className="grid" />
            <text x={PAD.left - 4} y={y(v) + 3} className="axis" textAnchor="end">
              {v}
            </text>
          </g>
        ))}
        {shocks
          .filter((s) => s.tick >= t0)
          .map((s, i) => (
            <g key={s.tick}>
              <line x1={x(s.tick)} x2={x(s.tick)} y1={PAD.top} y2={H - PAD.bottom} className="shock-mark" />
              {/* Flip the label to the left of a recent shock so it stays inside the plot. */}
              <text
                x={x(s.tick) > W * 0.6 ? x(s.tick) - 3 : x(s.tick) + 3}
                // Alternate two lines, so labels of close shocks do not overprint.
                y={PAD.top + 7 + (i % 2) * 9}
                className="axis"
                textAnchor={x(s.tick) > W * 0.6 ? 'end' : 'start'}
              >
                {s.commitment === 'preempt' ? 'shock · preempt' : 'shock'}
              </text>
            </g>
          ))}
        <path d={line} fill="none" stroke={LINE} strokeWidth={2} strokeLinejoin="round" />
        {hover && (
          <g>
            <line x1={x(hover.tick)} x2={x(hover.tick)} y1={PAD.top} y2={H - PAD.bottom} className="crosshair" />
            <circle cx={x(hover.tick)} cy={y(hover.anomaliesOpen)} r={4} fill={LINE} className="hover-dot" />
          </g>
        )}
        <text x={PAD.left} y={H - 2} className="axis">
          t{t0}
        </text>
        <text x={W - PAD.right} y={H - 2} className="axis" textAnchor="end">
          t{t1}
        </text>
      </svg>
      <div className="shock-readout">
        {hover ? (
          <>
            tick {hover.tick} · <strong>{hover.anomaliesOpen}</strong> open
          </>
        ) : (
          <span className="muted">hover for values</span>
        )}
      </div>
    </div>
  );
}

export function ShockPanel({
  history,
  shocks,
  anomaliesOpen,
}: {
  history: HistoryPoint[];
  shocks: ShockFrame[];
  anomaliesOpen: number;
}) {
  const [open, setOpen] = usePersistentState('recovery', true);
  return (
    // On the map, beside the shock button that feeds it; collapsible, as it
    // covers part of the grid.
    <section className="recovery-card">
      <button className="card-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        Anomaly recovery
        <span className="panel-meta">
          <strong className={anomaliesOpen > 0 ? 'alert-count' : ''}>{anomaliesOpen}</strong> open
        </span>
        <Chevron />
      </button>
      <Collapse open={open}>
        <RecoveryChart history={history} shocks={shocks} />
        {shocks.length > 0 && (
          // Capped and scrolled: every shock adds a row, and the card covers the map.
          <div className="shock-table-wrap">
            <table className="shock-table">
              <thead>
                <tr>
                  <th>shock</th>
                  <th>preempt</th>
                  <th>answered</th>
                  <th title="mean ticks from the shock to each asset's first inspection">mean resp.</th>
                  <th title="ticks until the last shocked asset was inspected">cleared in</th>
                </tr>
              </thead>
              <tbody>
                {[...shocks].reverse().map((s) => (
                  <tr key={s.tick}>
                    <td>t{s.tick}</td>
                    <td>{s.commitment === 'preempt' ? 'on' : 'off'}</td>
                    <td>
                      {s.answered}/{s.assets}
                    </td>
                    <td>{s.mean_response_ticks === null ? '—' : `${s.mean_response_ticks.toFixed(0)}t`}</td>
                    <td>{s.clearance_ticks === null ? '…' : `${s.clearance_ticks}t`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Collapse>
    </section>
  );
}
