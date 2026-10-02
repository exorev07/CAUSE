/**
 * The Leaflet map and every overlay on it.
 *
 * Layer order matters — later layers draw on top:
 *   obstacles → no-fly zones → base stations → assets → trails → paths → drones
 *
 * Drones are drawn last so they are never hidden behind an asset marker.
 */

import { useMemo } from 'react';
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
import { uncertaintyColor } from '../lib/colors';

/** Re-frames the view on the whole grid. Panning away is easy; getting back is not. */
function FitGridButton({ bounds }: { bounds: [LatLon, LatLon] }) {
  const map = useMap();
  return (
    <button
      className="fit-grid"
      title="fit the view to the simulation grid"
      onClick={() => map.fitBounds(bounds, { padding: [24, 24] })}
    >
      fit grid
    </button>
  );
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
      // Fractional zoom. Leaflet's default is one whole level per scroll notch,
      // which doubles or halves the scale in a single step -- far too coarse
      // now that the view starts fitted to the grid. Quarter-steps on scroll,
      // half-steps on the +/- buttons.
      zoomSnap={0.25}
      zoomDelta={0.5}
      wheelPxPerZoomLevel={140}
      // Keep the grid roughly in view: no point zooming out past the whole
      // world or in past what the tiles can serve.
      minZoom={11}
      maxZoom={18}
      maxBoundsViscosity={0.4}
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

      <ZoomControl position="bottomleft" />
      <FitGridButton bounds={gridBounds} />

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
            color: '#f87171',
            weight: 1.5,
            dashArray: '5 4',
            fillColor: '#ef4444',
            fillOpacity: 0.18,
          }}
        >
          <Tooltip sticky>
            no-fly: {zone.label || zone.id}
          </Tooltip>
        </Polygon>
      ))}

      {/* Comms range around each base — makes the range-limited design visible. */}
      {init.base_stations.map((base) => (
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
          if (!drone.path || drone.path.length < 2) return null;
          const isSelected = selectedDrone === drone.id;
          // With a selection active, other routes recede rather than disappear.
          if (selectedDrone && !isSelected) {
            return (
              <Polyline
                key={`path-${drone.id}`}
                positions={[drone.pos, ...drone.path]}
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
              positions={[drone.pos, ...drone.path]}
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

      {state?.drones.map((drone) => (
        <DroneMarker
          key={drone.id}
          drone={drone}
          selected={selectedDrone === drone.id}
          dimmed={selectedDrone !== null && selectedDrone !== drone.id}
          onSelect={() => onSelectDrone(selectedDrone === drone.id ? null : drone.id)}
        />
      ))}

    </MapContainer>
  );
}
