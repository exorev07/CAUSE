/** Shared palette. Keep colour decisions here, not scattered through components. */

import type { DroneStateName } from '../types';

export const STATE_COLORS: Record<DroneStateName, string> = {
  idle: '#64748b',
  moving: '#22d3ee',
  inspecting: '#4ade80',
  returning: '#fbbf24',
  charging: '#a78bfa',
  grounded: '#ef4444',
};

/**
 * Belief uncertainty as colour: cool when we know an asset, hot when our
 * knowledge has gone stale. This is the active-sensing signal made visible --
 * watching the map warm up and then cool as drones work it is the clearest
 * demonstration of what drives task generation.
 */
// Thresholds are deliberately compressed into the low range. The fleet holds
// mean uncertainty around 0.41 at equilibrium, so a ramp spread evenly over
// [0,1] renders almost every asset the same colour and the map looks static.
// Centring the ramp on the band the system actually occupies is what makes
// belief decay visible as motion. One table, so the map legend cannot drift.
export const UNCERTAINTY_STOPS: { below: number; color: string }[] = [
  { below: 0.12, color: '#0ea5e9' },
  { below: 0.3, color: '#22d3ee' },
  { below: 0.45, color: '#4ade80' },
  { below: 0.6, color: '#facc15' },
  { below: 0.75, color: '#fb923c' },
  { below: Infinity, color: '#ef4444' },
];

export function uncertaintyColor(u: number): string {
  return UNCERTAINTY_STOPS.find((s) => u < s.below)!.color;
}

// The selected drone: its ring on the map and its row in the fleet list.
export const SELECTION_COLOR = '#fde047';

export function batteryColor(pct: number): string {
  if (pct > 60) return '#4ade80';
  if (pct > 30) return '#facc15';
  if (pct > 20) return '#fb923c';
  return '#ef4444';
}

// Loss-of-separation markers (ADR 0014). Not on the uncertainty ramp: an orange
// ring read as one more asset, so the markers use the one colour no asset can be.
export const SEPARATION_COLOR = '#f8fafc';

// No-fly zones: the drawn zone and its preview while dragging use the same red.
export const NO_FLY_STROKE = '#f87171';
export const NO_FLY_FILL = '#ef4444';

// A region being dragged out to flag. Neutral on purpose: it used to be cyan,
// which is the `moving` drone colour.
export const REGION_DRAW_COLOR = '#e2e8f0';

export const SEVERITY_COLORS: Record<string, string> = {
  info: '#64748b',
  warning: '#fbbf24',
  critical: '#ef4444',
};
