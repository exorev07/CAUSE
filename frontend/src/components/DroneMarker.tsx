/**
 * A drone as an SVG quadcopter rather than a plain dot.
 *
 * Two things have to be readable at a glance on a crowded map:
 *   - what it is doing  -> fill colour from DroneState
 *   - which drone it is -> its number, drawn beside the icon
 *
 * The icon is a static quadcopter silhouette. It deliberately does not rotate
 * to heading: the simulation tracks heading, but it is not something a fleet
 * manager acts on, and a spinning icon is harder to read than a steady one.
 *
 * Built as a Leaflet divIcon because a CircleMarker can only be a plain circle,
 * and an actual drone shape is far easier to pick out among the asset markers.
 */

import { DivIcon } from 'leaflet';
import { useMemo } from 'react';
import { Marker, Tooltip } from 'react-leaflet';
import type { DroneFrame } from '../types';
import { SELECTION_COLOR, STATE_COLORS } from '../lib/colors';

interface Props {
  drone: DroneFrame;
  selected: boolean;
  dimmed: boolean;
  /** 0 in a flat world, where there is no altitude to show. */
  layerSpacingM: number;
  onSelect: () => void;
}

// `speed` on the wire is cruise speed, not ground speed, so it is shown only
// while the drone is actually flying somewhere.
const IN_TRANSIT = new Set(['moving', 'returning']);

function buildIcon(drone: DroneFrame, selected: boolean, dimmed: boolean): DivIcon {
  const fill = STATE_COLORS[drone.state];
  const label = drone.id.replace('d-', '');
  const size = selected ? 32 : 24;
  const grounded = drone.state === 'grounded';

  // A quadcopter silhouette: four rotors on arms around a body. Static -- the
  // simulation has a heading but it is not something a fleet manager acts on,
  // so the icon stays upright and legible instead of spinning.
  const quad = `
    <g stroke="${fill}" stroke-width="1.6" stroke-linecap="round" fill="none">
      <line x1="8" y1="8" x2="16" y2="16"/>
      <line x1="16" y1="8" x2="8" y2="16"/>
    </g>
    <g fill="${fill}" fill-opacity="0.9">
      <circle cx="6.6" cy="6.6" r="3.1"/>
      <circle cx="17.4" cy="6.6" r="3.1"/>
      <circle cx="6.6" cy="17.4" r="3.1"/>
      <circle cx="17.4" cy="17.4" r="3.1"/>
    </g>
    <rect x="9" y="9" width="6" height="6" rx="1.6"
          fill="${fill}" stroke="#0b1120" stroke-width="1.1"/>`;

  // Grounded is a failure state, so it reads as a cross rather than a drone.
  const body = grounded
    ? `<g stroke="${fill}" stroke-width="2.6" stroke-linecap="round" fill="none">
         <line x1="7.5" y1="7.5" x2="16.5" y2="16.5"/>
         <line x1="16.5" y1="7.5" x2="7.5" y2="16.5"/>
       </g>`
    : quad;

  const ring = selected
    ? `<circle cx="12" cy="12" r="11" fill="none" stroke="${SELECTION_COLOR}" stroke-width="1.8"/>`
    : '';

  // Inspecting drones pulse, so the eye is drawn to work actually happening
  // rather than to transit.
  const pulse =
    drone.state === 'inspecting'
      ? `<circle cx="12" cy="12" r="8" fill="none" stroke="${fill}" stroke-width="1.4" opacity="0.5">
           <animate attributeName="r" values="7;12;7" dur="1.8s" repeatCount="indefinite"/>
           <animate attributeName="opacity" values="0.55;0;0.55" dur="1.8s" repeatCount="indefinite"/>
         </circle>`
      : '';

  // A flagged drone has to be findable on the map, not only in the fleet list.
  const badge =
    drone.maintenance === 'ok'
      ? ''
      : `<span class="drone-maint ${drone.maintenance}">${drone.maintenance === 'alerted' ? '!' : 'S'}</span>`;

  const html = `
    <div class="drone-icon ${dimmed ? 'dimmed' : ''} ${drone.in_contact ? '' : 'no-link'}" style="width:${size}px;height:${size}px">
      <svg viewBox="0 0 24 24" width="${size}" height="${size}">
        ${pulse}${ring}${body}
      </svg>
      <span class="drone-tag" style="color:${fill}">${label}</span>
      ${badge}
    </div>`;

  return new DivIcon({
    html,
    className: 'drone-divicon',
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });
}

export function DroneMarker({ drone, selected, dimmed, layerSpacingM, onSelect }: Props) {
  // Rebuild only when something visible changes -- a new DivIcon on every frame
  // for every drone is a lot of DOM churn at 3 Hz.
  const icon = useMemo(
    () => buildIcon(drone, selected, dimmed),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [drone.id, drone.state, drone.maintenance, drone.in_contact, selected, dimmed],
  );

  return (
    <Marker
      position={drone.pos}
      icon={icon}
      zIndexOffset={selected ? 1000 : 0}
      eventHandlers={{ click: onSelect }}
    >
      <Tooltip direction="top" offset={[0, -14]}>
        <strong>{drone.id}</strong> · {drone.state}
        <br />
        {layerSpacingM > 0 && (
          // L0 flies one spacing above ground, as in the fleet panel.
          <>
            alt {((drone.alt + 1) * layerSpacingM).toFixed(0)} m
            {drone.alt !== drone.layer && ' (changing)'}
            <br />
          </>
        )}
        {IN_TRANSIT.has(drone.state) && (
          <>
            {drone.speed.toFixed(1)} c/t · heading {drone.heading.toFixed(0)}&deg;
            <br />
          </>
        )}
        battery {drone.battery.toFixed(1)}%
        <br />
        {!drone.in_contact && (
          <>
            out of contact with ground
            <br />
          </>
        )}
        {drone.maintenance !== 'ok' && (
          <>
            {drone.maintenance === 'alerted' ? 'service recommended' : 'withdrawn for service'}{' '}
            · trust {drone.trust.toFixed(2)}
            <br />
          </>
        )}
        {drone.tasks_completed} inspections completed
        {drone.task_id && (
          <>
            <br />
            task {drone.task_id}
            {drone.eta_ticks !== null && ` · eta ${drone.eta_ticks}t`}
          </>
        )}
      </Tooltip>
    </Marker>
  );
}
