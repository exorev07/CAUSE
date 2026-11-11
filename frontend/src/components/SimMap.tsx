/**
 * The Leaflet map and every overlay on it.
 *
 * Layer order matters — later layers draw on top:
 *   obstacles → no-fly zones → base stations → assets → trails → paths → drones
 *
 * Drones are drawn last so they are never hidden behind an asset marker.
 */

import { useEffect, useMemo } from 'react';
import {
  Circle,
  CircleMarker,
  MapContainer,
  Polygon,
  Polyline,
  Rectangle,
  TileLayer,
  Tooltip,
  ZoomControl,
  useMap,
} from 'react-leaflet';
import type { AssetFrame, InitFrame, LatLon, StateFrame } from '../types';
import { RegionSelect } from './RegionSelect';
import { DroneMarker } from './DroneMarker';
import {
  NO_FLY_FILL, NO_FLY_STROKE, SEPARATION_COLOR, uncertaintyColor,
} from '../lib/colors';

/** Re-frames the view on the whole grid. Panning away is easy; getting back is not. */
function FitGridButton({ bounds }: { bounds: [LatLon, LatLon] }) {
  const map = useMap();
  return (
    <button
      className="fit-grid"
      title="fit the view to the simulation grid"
      onClick={() => map.fitBounds(bounds, { padding: [24, 24] })}
    >
      Fit grid
    </button>
  );
}

/**
 * Keeps Leaflet in step with its container. Leaflet only listens for window
 * resizes, so a sidebar sliding shut would otherwise leave a grey band where the
 * map has not drawn tiles. Keeps the centre fixed while the width changes.
 */
function SizeWatcher() {
  const map = useMap();
  useEffect(() => {
    let raf = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => map.invalidateSize({ animate: false }));
    });
    observer.observe(map.getContainer());
    return () => {
      observer.disconnect();
      cancelAnimationFrame(raf);
    };
  }, [map]);
  return null;
}

/**
 * Drones glide between frames with a CSS transition on their marker transform.
 * Leaflet also moves markers through that transform when the zoom changes: an
 * animated zoom brings its own transition (.leaflet-zoom-anim), but a snapped one
 * would let every drone slide across the screen to its new pixel position. This
 * turns the glide off from zoomstart to just after zoomend, except during the
 * animated part.
 */
function MotionGuard() {
  const map = useMap();
  useEffect(() => {
    const el = map.getContainer();
    let raf = 0;
    const hold = () => {
      cancelAnimationFrame(raf);
      el.classList.add('no-drone-motion');
    };
    const animated = () => el.classList.remove('no-drone-motion');
    const release = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => el.classList.remove('no-drone-motion'));
    };
    map.on('zoomstart', hold);
    map.on('zoomanim', animated);
    map.on('zoomend', release);
    return () => {
      map.off('zoomstart', hold);
      map.off('zoomanim', animated);
      map.off('zoomend', release);
      cancelAnimationFrame(raf);
    };
  }, [map]);
  return null;
}

interface Props {
  init: InitFrame;
  state: StateFrame | null;
  trails: Map<string, LatLon[]>;
  selectedDrone: string | null;
  onSelectDrone: (id: string | null) => void;
  drawMode: 'none' | 'region' | 'nofly';
  onRegion: (bounds: { sw: LatLon; ne: LatLon }) => void;
  showTrails: boolean;
  showPaths: boolean;
  showObstacles: boolean;
}

export function SimMap({
  init,
  state,
  trails,
  selectedDrone,
  onSelectDrone,
  drawMode,
  onRegion,
  showTrails,
  showPaths,
  showObstacles,
}: Props) {
  const { origin, cell_size_deg, width, height } = init.config.grid;
  // Fit the view to the grid's real extent. A hardcoded zoom leaves the
  // simulation as a small island in the middle of a large empty map, because
  // the right zoom depends on grid size and cell_size_deg, both configurable.
  const gridBounds: [LatLon, LatLon] = [
    [origin[0], origin[1]],
    [origin[0] + height * cell_size_deg, origin[1] + width * cell_size_deg],
  ];

  // Where the selected drone's bundle goes, in order. A task that has already
  // left the frame (done, or released) is skipped rather than drawn stale.
  const bundleStops = useMemo(() => {
    const drone = state?.drones.find((d) => d.id === selectedDrone);
    if (!drone || drone.bundle.length < 2) return [];
    const byId = new Map((state?.tasks ?? []).map((t) => [t.id, t]));
    return drone.bundle.flatMap((id) => {
      const task = byId.get(id);
      return task ? [{ id, pos: task.pos }] : [];
    });
  }, [state?.drones, state?.tasks, selectedDrone]);

  // The selected drone's reserved cells (ADR 0014), as cell rectangles. Only
  // the selected one: ten drones' halos would cover the map like the trails would.
  const reservedRects = useMemo(() => {
    const drone = state?.drones.find((d) => d.id === selectedDrone);
    if (!drone) return [];
    return drone.reserved_cells.map(
      ([x, y]): [LatLon, LatLon] => [
        [origin[0] + y * cell_size_deg, origin[1] + x * cell_size_deg],
        [origin[0] + (y + 1) * cell_size_deg, origin[1] + (x + 1) * cell_size_deg],
      ],
    );
  }, [state?.drones, selectedDrone, origin, cell_size_deg]);

  const assetState = useMemo(() => {
    const map = new Map<string, AssetFrame>();
    for (const a of state?.assets ?? []) map.set(a.id, a);
    return map;
  }, [state?.assets]);

  /**
   * Obstacles are ~1500 individual cells. Rendering each as its own Rectangle
   * is far too slow, so merge horizontal runs into strips first — roughly an
   * order of magnitude fewer SVG nodes, same picture.
   */
  const obstacleStrips = useMemo(() => {
    const byRow = new Map<number, number[]>();
    for (const [x, y] of init.obstacles) {
      const row = byRow.get(y) ?? [];
      row.push(x);
      byRow.set(y, row);
    }

    const strips: [LatLon, LatLon][] = [];
    for (const [y, xsRaw] of byRow) {
      const xs = [...xsRaw].sort((a, b) => a - b);
      let start = xs[0];
      let prev = xs[0];
      for (let i = 1; i <= xs.length; i++) {
        const x = xs[i];
        if (x !== prev + 1) {
          strips.push([
            [origin[0] + y * cell_size_deg, origin[1] + start * cell_size_deg],
            [
              origin[0] + (y + 1) * cell_size_deg,
              origin[1] + (prev + 1) * cell_size_deg,
            ],
          ]);
          start = x;
        }
        prev = x;
      }
    }
    return strips;
  }, [init.obstacles, origin, cell_size_deg]);

  return (
    <MapContainer
      bounds={gridBounds}
      boundsOptions={{ padding: [24, 24] }}
      className="map"
      zoomControl={false}
      preferCanvas
      // Leaflet's stock wheel zoom, which is what every other map site feels
      // like. zoomSnap=0 lets it settle on fractional levels instead of
      // snapping to whole ones; do not set zoomDelta or wheelPxPerZoomLevel
      // here, as those amplify a single wheel notch rather than soften it.
      zoomSnap={0}
      minZoom={10}
      maxZoom={18}
    >
      {/* Plain OSM tiles, darkened by a CSS filter (see .map .leaflet-tile-pane).
          Verified keyless: CARTO and Stadia both reject keyless requests now and
          serve an "API KEY REQUIRED" watermark instead of the map. Checking the
          HTTP status is not enough -- CARTO returns 200 with the watermark. */}
      <TileLayer
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        maxZoom={19}
      />

      <ZoomControl position="topright" />
      <FitGridButton bounds={gridBounds} />
      <SizeWatcher />
      <MotionGuard />

      {drawMode !== 'none' && <RegionSelect mode={drawMode} onComplete={onRegion} />}

      {showObstacles &&
        obstacleStrips.map((bounds, i) => (
          <Rectangle
            key={`obs-${i}`}
            bounds={bounds}
            pathOptions={{
              color: '#475569',
              weight: 0,
              fillColor: '#334155',
              fillOpacity: 0.55,
              interactive: false,
            }}
          />
        ))}

      {state?.no_fly_zones.map((zone) => (
        <Polygon
          key={zone.id}
          positions={zone.polygon}
          pathOptions={{
            color: NO_FLY_STROKE,
            weight: 1.5,
            dashArray: '5 4',
            fillColor: NO_FLY_FILL,
            fillOpacity: 0.18,
          }}
        >
          <Tooltip sticky>
            no-fly: {zone.label || zone.id}
            {init.config.grid.layers > 1 &&
              zone.blocked_layers.length < init.config.grid.layers &&
              ` · up to L${Math.max(...zone.blocked_layers)}`}
          </Tooltip>
        </Polygon>
      ))}

      {/* Direct comms range around each base, only when comms are range-limited.
          Drones outside it can still be in contact by relay; the marker says which. */}
      {init.config.comms_enabled && init.base_stations.map((base) => (
        <Circle
          key={`range-${base.id}`}
          center={base.pos}
          radius={base.comms_range_m}
          pathOptions={{
            color: '#38bdf8',
            weight: 1,
            dashArray: '3 6',
            fill: false,
            interactive: false,
          }}
        />
      ))}

      {init.base_stations.map((base) => (
        <CircleMarker
          key={base.id}
          center={base.pos}
          radius={7}
          pathOptions={{
            color: '#0ea5e9',
            weight: 2,
            fillColor: '#082f49',
            fillOpacity: 1,
          }}
        >
          <Tooltip>
            {base.id} · {base.slots} slots
          </Tooltip>
        </CircleMarker>
      ))}

      {/* Assets, coloured by belief uncertainty — the active-sensing signal. */}
      {init.assets.map((asset) => {
        const live = assetState.get(asset.id);
        const uncertainty = live?.uncertainty ?? 0;
        return (
          <CircleMarker
            key={asset.id}
            center={asset.pos}
            radius={3 + asset.criticality * 4}
            pathOptions={{
              color: uncertaintyColor(uncertainty),
              weight: 1,
              fillColor: uncertaintyColor(uncertainty),
              fillOpacity: 0.3 + uncertainty * 0.6,
            }}
          >
            <Tooltip>
              <strong>{asset.id}</strong> · {asset.type}
              <br />
              uncertainty {(uncertainty * 100).toFixed(0)}% · criticality{' '}
              {asset.criticality.toFixed(2)}
              <br />
              info value {(live?.info_value ?? 0).toFixed(3)}
            </Tooltip>
          </CircleMarker>
        );
      })}

      {/* Solid: where the SELECTED drone has actually been.
          Drawing all ten at once buries the map in grey lines that cannot be
          attributed to any particular drone, so history is shown for the one
          drone being inspected. */}
      {showTrails &&
        selectedDrone &&
        (trails.get(selectedDrone)?.length ?? 0) > 1 && (
          <Polyline
            positions={trails.get(selectedDrone)!}
            pathOptions={{
              color: '#fbbf24',
              weight: 2.5,
              opacity: 0.85,
              interactive: false,
            }}
          />
        )}

      {/* Dashed: where it currently plans to go. A kink between the two lines is
          dynamic replanning made visible. */}
      {showPaths &&
        state?.drones.map((drone) => {
          // Only what is left: the cached route still holds the cells already
          // flown, and drawing those joins the drone to its old start point
          // with a straight line, through obstacles and no-fly zones.
          const ahead = drone.path?.slice(drone.path_index) ?? [];
          if (ahead.length === 0) return null;
          const isSelected = selectedDrone === drone.id;
          // With a selection active, other routes recede rather than disappear.
          if (selectedDrone && !isSelected) {
            return (
              <Polyline
                key={`path-${drone.id}`}
                positions={[drone.pos, ...ahead]}
                pathOptions={{
                  color: '#22d3ee',
                  weight: 1,
                  opacity: 0.18,
                  dashArray: '4 8',
                  interactive: false,
                }}
              />
            );
          }
          return (
            <Polyline
              key={`path-${drone.id}`}
              positions={[drone.pos, ...ahead]}
              pathOptions={{
                color: isSelected ? '#fde047' : '#22d3ee',
                weight: isSelected ? 2.5 : 1.3,
                opacity: isSelected ? 0.95 : 0.45,
                dashArray: '6 6',
                interactive: false,
              }}
            />
          );
        })}

      {reservedRects.map((bounds, i) => (
        <Rectangle
          key={`res-${i}`}
          bounds={bounds}
          pathOptions={{
            color: '#fde047',
            weight: 0,
            fillColor: '#fde047',
            fillOpacity: 0.24,
            interactive: false,
          }}
        />
      ))}

      {/* Recent losses of separation (ADR 0014), fading as they age. 300 ticks
          is how long the server keeps them (SEPARATION_SHOWN_TICKS). */}
      {state?.separations.map((s, i) => {
        const age = state.tick - s.tick;
        return (
          <CircleMarker
            key={`sep-${s.tick}-${i}`}
            center={s.pos}
            radius={8}
            pathOptions={{
              color: SEPARATION_COLOR,
              weight: 1.5,
              dashArray: '3 3',
              fill: false,
              opacity: Math.max(0.35, 1 - age / 300),
            }}
          >
            <Tooltip>loss of separation · tick {s.tick}</Tooltip>
          </CircleMarker>
        );
      })}

      {/* The selected drone's CBBA queue (ADR 0017): its current task, then
          each queued one in order. Off by default, so usually nothing here. */}
      {bundleStops.length > 1 && (
        <>
          <Polyline
            positions={bundleStops.map((s) => s.pos)}
            pathOptions={{
              color: '#c084fc',
              weight: 2,
              opacity: 0.85,
              dashArray: '2 6',
              interactive: false,
            }}
          />
          {bundleStops.map((stop, i) => (
            <CircleMarker
              key={`bundle-${stop.id}`}
              center={stop.pos}
              radius={7}
              pathOptions={{ color: '#c084fc', weight: 2, fillColor: '#0b1120', fillOpacity: 0.9 }}
            >
              <Tooltip direction="center" permanent className="bundle-label">
                {i + 1}
              </Tooltip>
            </CircleMarker>
          ))}
        </>
      )}

      {state?.drones.map((drone) => (
        <DroneMarker
          key={drone.id}
          drone={drone}
          selected={selectedDrone === drone.id}
          dimmed={selectedDrone !== null && selectedDrone !== drone.id}
          layerSpacingM={init.config.grid.layer_spacing_m}
          onSelect={() => onSelectDrone(selectedDrone === drone.id ? null : drone.id)}
        />
      ))}

    </MapContainer>
  );
}
