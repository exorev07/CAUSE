/**
 * Dashboard shell: run controls across the top; the map with the manager toolbar and
 * the shock-recovery card on the left; fleet and activity on the right. Every panel
 * folds away, and the map takes the room.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useSimSocket } from './hooks/useSimSocket';
import { SimMap } from './components/SimMap';
import { FleetPanel } from './components/FleetPanel';
import { TaskPanel } from './components/TaskPanel';
import { ShockPanel } from './components/ShockPanel';
import { MetricsStrip } from './components/MetricsStrip';
import { ControlBar } from './components/ControlBar';
import { MapToolbar, ViewToggles, type DrawMode } from './components/MapToolbar';
import { MapLegend } from './components/MapLegend';
import { Collapse } from './components/Collapse';
import { ErrorToast } from './components/Toast';
import { usePersistentState } from './lib/motion';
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
  // Set locally on click so the button responds at once (no frames arrive while
  // paused), then followed from the server, which owns the pace: after a reload,
  // or a change from another tab, the button shows the real multiplier.
  const [speed, setSpeed] = useState(1);
  const serverSpeed = state?.speed;
  useEffect(() => {
    if (serverSpeed !== undefined) setSpeed(serverSpeed);
  }, [serverSpeed]);
  const [showTrails, setShowTrails] = useState(true);
  const [showPaths, setShowPaths] = useState(true);
  const [showObstacles, setShowObstacles] = useState(true);

  const [sidebarOpen, setSidebarOpen] = usePersistentState('sidebar', true);
  const [metricsOpen, setMetricsOpen] = usePersistentState('metrics', true);
  const [fleetOpen, setFleetOpen] = usePersistentState('fleet', true);
  const [activityOpen, setActivityOpen] = usePersistentState('activity', true);

  // Drones glide from one frame's position to the next (see .drone-divicon). The
  // glide has to last one frame interval: shorter and they still stutter, longer
  // and they trail behind their own planned path. The interval depends on the
  // server's tick rate and speed multiplier, so it is measured, not computed.
  const mapWrap = useRef<HTMLDivElement>(null);
  const lastFrameAt = useRef(0);
  const frameMs = useRef(333);
  const tick = state?.tick;
  useEffect(() => {
    const now = performance.now();
    const dt = now - lastFrameAt.current;
    lastFrameAt.current = now;
    // A gap over a second is a pause or a step, not the frame rate.
    if (dt > 0 && dt < 1000) {
      frameMs.current = 0.8 * frameMs.current + 0.2 * dt;
      mapWrap.current?.style.setProperty('--frame-ms', `${Math.round(frameMs.current)}ms`);
    }
  }, [tick]);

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
        metricsOpen={metricsOpen} setMetricsOpen={setMetricsOpen}
        sidebarOpen={sidebarOpen} setSidebarOpen={setSidebarOpen}
      />

      <Collapse open={metricsOpen}>
        {state && <MetricsStrip state={state} init={init} />}
      </Collapse>

      <div className="body">
        <div className="map-wrap" ref={mapWrap}>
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
            <ErrorToast key={lastAck.cmd_id} message={lastAck.error?.message ?? 'refused'} />
          )}
        </div>

        {/* Closed, it narrows to nothing; the inner column keeps its width so the
            rows clip as it slides instead of re-wrapping on every frame. */}
        <aside
          className={`sidebar ${sidebarOpen ? '' : 'closed'} ${fleetOpen ? '' : 'fleet-collapsed'}`}
          inert={!sidebarOpen}
        >
          {state && (
            <div className="sidebar-inner">
              <FleetPanel
                open={fleetOpen}
                onToggle={() => setFleetOpen(!fleetOpen)}
                state={state}
                lastAwards={lastAwards}
                selectedDrone={selectedDrone}
                onSelectDrone={setSelectedDrone}
                minBatteryToBid={init.config.min_battery_to_bid}
                trustEnabled={init.config.trust_enabled}
                trustAlertThreshold={init.config.trust_alert_threshold}
                layerSpacingM={init.config.grid.layer_spacing_m}
              />
              <TaskPanel
                state={state} send={send}
                open={activityOpen} setOpen={setActivityOpen}
              />
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
