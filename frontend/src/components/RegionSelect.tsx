/**
 * Drag a rectangle on the map to select a region.
 *
 * Leaflet's own drag handler owns mousedown for panning, so dragging must be
 * disabled while this is active or the map pans instead of drawing.
 */

import { useCallback, useEffect, useState } from 'react';
import { Rectangle, useMapEvents } from 'react-leaflet';
import { NO_FLY_FILL, NO_FLY_STROKE, REGION_DRAW_COLOR } from '../lib/colors';
import type { LatLon } from '../types';

interface Props {
  mode: 'region' | 'nofly';
  onComplete: (bounds: { sw: LatLon; ne: LatLon }) => void;
}

export function RegionSelect({ mode, onComplete }: Props) {
  const [start, setStart] = useState<LatLon | null>(null);
  const [current, setCurrent] = useState<LatLon | null>(null);

  const map = useMapEvents({
    mousedown(e) {
      setStart([e.latlng.lat, e.latlng.lng]);
      setCurrent([e.latlng.lat, e.latlng.lng]);
    },
    mousemove(e) {
      if (start) setCurrent([e.latlng.lat, e.latlng.lng]);
    },
    mouseup(e) {
      if (!start) return;
      const end: LatLon = [e.latlng.lat, e.latlng.lng];
      const sw: LatLon = [Math.min(start[0], end[0]), Math.min(start[1], end[1])];
      const ne: LatLon = [Math.max(start[0], end[0]), Math.max(start[1], end[1])];
      setStart(null);
      setCurrent(null);
      // Ignore stray clicks that produce a degenerate rectangle.
      if (ne[0] - sw[0] > 1e-5 && ne[1] - sw[1] > 1e-5) onComplete({ sw, ne });
    },
  });

  // Suppress panning for as long as we are drawing.
  useEffect(() => {
    map.dragging.disable();
    const container = map.getContainer();
    const previous = container.style.cursor;
    container.style.cursor = 'crosshair';
    return () => {
      map.dragging.enable();
      container.style.cursor = previous;
    };
  }, [map]);

  const stroke = mode === 'nofly' ? NO_FLY_STROKE : REGION_DRAW_COLOR;
  const fill = mode === 'nofly' ? NO_FLY_FILL : REGION_DRAW_COLOR;
  const bounds = useCallback((): [LatLon, LatLon] | null => {
    if (!start || !current) return null;
    return [
      [Math.min(start[0], current[0]), Math.min(start[1], current[1])],
      [Math.max(start[0], current[0]), Math.max(start[1], current[1])],
    ];
  }, [start, current]);

  const live = bounds();
  if (!live) return null;

  return (
    <Rectangle
      bounds={live}
      pathOptions={{
        color: stroke,
        weight: 2,
        dashArray: '6 4',
        fillColor: fill,
        fillOpacity: 0.15,
      }}
    />
  );
}
