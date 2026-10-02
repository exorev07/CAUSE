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
export function uncertaintyColor(u: number): string {
  if (u < 0.25) return '#22d3ee';
  if (u < 0.5) return '#4ade80';
  if (u < 0.7) return '#facc15';
  if (u < 0.85) return '#fb923c';
  return '#ef4444';
}

export function batteryColor(pct: number): string {
  if (pct > 60) return '#4ade80';
  if (pct > 30) return '#facc15';
  if (pct > 20) return '#fb923c';
  return '#ef4444';
}

export const SEVERITY_COLORS: Record<string, string> = {
  info: '#64748b',
  warning: '#fbbf24',
  critical: '#ef4444',
};
