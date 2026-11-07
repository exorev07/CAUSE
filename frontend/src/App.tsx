/**
 * Dashboard shell: run controls across the top; the map with the manager toolbar and
 * the shock-recovery card on the left; fleet and activity on the right.
 */

import { useCallback, useState } from 'react';
import { useSimSocket } from './hooks/useSimSocket';
import { SimMap } from './components/SimMap';
import { FleetPanel } from './components/FleetPanel';
import { TaskPanel } from './components/TaskPanel';
import { ShockPanel } from './components/ShockPanel';
import { MetricsStrip } from './components/MetricsStrip';
import { ControlBar } from './components/ControlBar';
import { MapToolbar, ViewToggles, type DrawMode } from './components/MapToolbar';
import { MapLegend } from './components/MapLegend';
import type { LatLon } from './types';
import './App.css';

export default function App() {
  const { status, init, state, trails, history, lastAwards, lastAck, send, clearTrails } =
    useSimSocket();

  const [selectedDrone, setSelectedDrone] = useState<string | null>(null);
  const [drawMode, setDrawMode] = useState<DrawMode>('none');
  const [priority, setPriority] = useState(3);
  // null: every layer, whatever the world has. Kept as null rather than a number
  // so a reset into a world with different layers cannot leave a stale ceiling.
  const [zoneCeiling, setZoneCeiling] = useState<number | null>(null);
  const layers = init?.config.grid.layers ?? 1;
  const ceiling = zoneCeiling === null ? layers - 1 : Math.min(zoneCeiling, layers - 1);
  const [speed, setSpeed] = useState(1);
  const [showTrails, setShowTrails] = useState(true);
  const [showPaths, setShowPaths] = useState(true);
  const [showObstacles, setShowObstacles] = useState(true);

  const handleRegion = useCallback(
    (bounds: { sw: LatLon; ne: LatLon }) => {
      if (drawMode === 'nofly') {
        send('add_no_fly_zone', {
          polygon: [
            bounds.sw,
            [bounds.sw[0], bounds.ne[1]],
            bounds.ne,
            [bounds.ne[0], bounds.sw[1]],
          ],
          // Omitted, the zone blocks every altitude layer (ADR 0016 §6).
          ...(ceiling < layers - 1 && {
            blocked_layers: Array.from({ length: ceiling + 1 }, (_, l) => l),
          }),
          label: 'manager zone',
        });
      } else {
        send('select_region', { bounds, priority });
      }
      setDrawMode('none');
    },
    [drawMode, priority, send, ceiling, layers],
  );

  const handleReset = useCallback(() => {
    clearTrails();
    send('reset', {});
  }, [clearTrails, send]);

  if (!init) {
    return (
      <div className="loading">
        <div className="loading-inner">
          <div className="brand-mark">CAUSE</div>
          <p className="muted">
            {status === 'closed'
              ? 'backend unreachable — start it with: PYTHONPATH=backend python -m uvicorn cause.server:app'
              : 'connecting to simulation…'}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="app">
      <ControlBar
        state={state} status={status} send={send}
        speed={speed} setSpeed={setSpeed}
        onReset={handleReset}
      />

      {state && <MetricsStrip state={state} init={init} />}

      <div className="body">
        <div className="map-wrap">
          <SimMap
            init={init} state={state} trails={trails}
            selectedDrone={selectedDrone} onSelectDrone={setSelectedDrone}
            drawMode={drawMode} onRegion={handleRegion}
            showTrails={showTrails} showPaths={showPaths}
            showObstacles={showObstacles}
          />
          <MapToolbar
            state={state} send={send}
            drawMode={drawMode} setDrawMode={setDrawMode}
            priority={priority} setPriority={setPriority}
            layers={layers} zoneCeiling={ceiling}
            setZoneCeiling={(l) => setZoneCeiling(l === layers - 1 ? null : l)}
          />
          <ViewToggles
            showTrails={showTrails} setShowTrails={setShowTrails}
            showPaths={showPaths} setShowPaths={setShowPaths}
            showObstacles={showObstacles} setShowObstacles={setShowObstacles}
          />
          <MapLegend />
          {state && (
            <ShockPanel
              history={history}
              shocks={state.shocks}
              anomaliesOpen={state.metrics.anomalies_open}
            />
          )}
          {drawMode !== 'none' && (
            <div className="draw-hint">
              Drag on the map to{' '}
              {drawMode === 'nofly' ? 'draw a no-fly zone' : `flag a region at priority ${priority}`}
              <button className="btn ghost" onClick={() => setDrawMode('none')}>Cancel</button>
            </div>
          )}
          {lastAck && !lastAck.ok && (
            <div className="toast error">{lastAck.error?.message}</div>
          )}
        </div>

        <aside className="sidebar">
          {state && (
            <>
              <FleetPanel
                state={state}
                lastAwards={lastAwards}
                selectedDrone={selectedDrone}
                onSelectDrone={setSelectedDrone}
                minBatteryToBid={init.config.min_battery_to_bid}
                trustEnabled={init.config.trust_enabled}
                trustAlertThreshold={init.config.trust_alert_threshold}
                layerSpacingM={init.config.grid.layer_spacing_m}
              />
              <TaskPanel state={state} send={send} />
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
