/**
 * A drone as a rotating SVG arrow rather than a plain dot.
 *
 * Three things have to be readable at a glance on a crowded map:
 *   - which way it is pointing  -> the arrow rotates to its heading
 *   - what it is doing          -> fill colour from DroneState
 *   - which drone it is         -> its number, drawn beside the arrow
 *
 * Built as a Leaflet divIcon rather than a CircleMarker because Leaflet cannot
 * rotate a vector marker, and heading is the whole point of using an arrow.
 */

import { DivIcon } from 'leaflet';
import { useMemo } from 'react';
import { Marker, Tooltip } from 'react-leaflet';
import type { DroneFrame } from '../types';
import { STATE_COLORS } from '../lib/colors';

interface Props {
  drone: DroneFrame;
  selected: boolean;
  dimmed: boolean;
  onSelect: () => void;
}

function buildIcon(drone: DroneFrame, selected: boolean, dimmed: boolean): DivIcon {
  const fill = STATE_COLORS[drone.state];
  const label = drone.id.replace('d-', '');
  const size = selected ? 34 : 26;

  // Inspecting and charging are stationary states, so a heading arrow would be
  // misleading -- show a static disc instead.
  const stationary = drone.state === 'inspecting' || drone.state === 'charging';
  const grounded = drone.state === 'grounded';

  const body = grounded
    ? // A cross: unambiguous at a glance, and distinct from every other state.
      `<path d="M9 9 L17 17 M17 9 L9 17" stroke="${fill}" stroke-width="2.6"
         stroke-linecap="round" fill="none"/>`
    : stationary
      ? `<circle cx="13" cy="13" r="5.5" fill="${fill}" stroke="#0b1120" stroke-width="1.5"/>`
      : // Arrow drawn pointing up, then rotated into the heading.
        `<g transform="rotate(${drone.heading} 13 13)">
           <path d="M13 4 L19 20 L13 16.5 L7 20 Z" fill="${fill}"
                 stroke="#0b1120" stroke-width="1.2" stroke-linejoin="round"/>
         </g>`;

  const ring = selected
    ? `<circle cx="13" cy="13" r="12" fill="none" stroke="#fde047" stroke-width="2"/>`
    : '';

  // Inspecting drones pulse so the eye is drawn to work actually happening.
  const pulse =
    drone.state === 'inspecting'
      ? `<circle cx="13" cy="13" r="8" fill="none" stroke="${fill}" stroke-width="1.5" opacity="0.5">
           <animate attributeName="r" values="7;12;7" dur="1.8s" repeatCount="indefinite"/>
           <animate attributeName="opacity" values="0.6;0;0.6" dur="1.8s" repeatCount="indefinite"/>
         </circle>`
      : '';

  const html = `
    <div class="drone-icon ${dimmed ? 'dimmed' : ''}" style="width:${size}px;height:${size}px">
      <svg viewBox="0 0 26 26" width="${size}" height="${size}">
        ${pulse}${ring}${body}
      </svg>
      <span class="drone-tag" style="color:${fill}">${label}</span>
    </div>`;

  return new DivIcon({
    html,
    className: 'drone-divicon',
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });
}

export function DroneMarker({ drone, selected, dimmed, onSelect }: Props) {
  // Rebuild only when something visible changes -- a new DivIcon on every frame
  // for every drone is a lot of DOM churn at 3 Hz.
  const icon = useMemo(
    () => buildIcon(drone, selected, dimmed),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [drone.id, drone.state, Math.round(drone.heading / 5), selected, dimmed],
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
        battery {drone.battery.toFixed(1)}% · heading {drone.heading.toFixed(0)}&deg;
        <br />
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
