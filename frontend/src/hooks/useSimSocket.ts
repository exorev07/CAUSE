/**
 * The WebSocket connection to the simulation.
 *
 * Three jobs beyond plain message handling:
 *
 * 1. **Route by `type`, never by arrival order.** Acks and state frames
 *    interleave on the socket; assuming "my ack comes next" is a real bug.
 * 2. **Reassemble cached paths.** The server omits a drone's route when its
 *    `path_rev` has not changed, so we merge it back in from our own cache.
 *    Without this, trails vanish on every other frame.
 * 3. **Reconnect with backoff**, because the dev server restarts constantly.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  Ack,
  CommandAction,
  InitFrame,
  LatLon,
  ServerMessage,
  StateFrame,
} from '../types';

const WS_URL = `ws://${location.hostname}:8000/ws`;
const MAX_BACKOFF_MS = 8000;
/** Keep trails bounded; at 5 Hz this is a few minutes of history per drone. */
const MAX_TRAIL_POINTS = 600;

export type ConnectionStatus = 'connecting' | 'open' | 'closed';

export interface SimSocket {
  status: ConnectionStatus;
  init: InitFrame | null;
  state: StateFrame | null;
  /** Actually-travelled positions per drone, accumulated client-side. */
  trails: Map<string, LatLon[]>;
  lastAck: Ack | null;
  send: (action: CommandAction, payload?: Record<string, unknown>) => string;
  clearTrails: () => void;
}

export function useSimSocket(): SimSocket {
  const [status, setStatus] = useState<ConnectionStatus>('connecting');
  const [init, setInit] = useState<InitFrame | null>(null);
  const [state, setState] = useState<StateFrame | null>(null);
  const [lastAck, setLastAck] = useState<Ack | null>(null);
  const [trails, setTrails] = useState<Map<string, LatLon[]>>(new Map());

  const ws = useRef<WebSocket | null>(null);
  // Mirrors the server's per-client path cache.
  const paths = useRef<Map<string, LatLon[]>>(new Map());
  const trailRef = useRef<Map<string, LatLon[]>>(new Map());
  const cmdSeq = useRef(0);
  const attempts = useRef(0);
  const retryTimer = useRef<number | null>(null);
  const closing = useRef(false);

  const clearTrails = useCallback(() => {
    trailRef.current = new Map();
    setTrails(new Map());
  }, []);

  const handleState = useCallback((frame: StateFrame) => {
    // Merge cached paths back in, and extend each trail with the new position.
    const nextTrails = new Map(trailRef.current);

    for (const drone of frame.drones) {
      if (drone.path === null) {
        drone.path = paths.current.get(drone.id) ?? null;
      } else {
        paths.current.set(drone.id, drone.path);
      }

      const trail = nextTrails.get(drone.id) ?? [];
      const last = trail[trail.length - 1];
      // Skip duplicate points so an idle drone does not bloat its trail.
      if (!last || last[0] !== drone.pos[0] || last[1] !== drone.pos[1]) {
        const extended = [...trail, drone.pos];
        nextTrails.set(
          drone.id,
          extended.length > MAX_TRAIL_POINTS
            ? extended.slice(-MAX_TRAIL_POINTS)
            : extended,
        );
      }
    }

    trailRef.current = nextTrails;
    setTrails(nextTrails);
    setState(frame);
  }, []);

  const connect = useCallback(() => {
    if (closing.current) return;
    setStatus('connecting');

    const socket = new WebSocket(WS_URL);
    ws.current = socket;

    socket.onopen = () => {
      attempts.current = 0;
      setStatus('open');
    };

    socket.onmessage = (event) => {
      const msg = JSON.parse(event.data) as ServerMessage;
      switch (msg.type) {
        case 'init':
          // A fresh init means the world was rebuilt: drop every cache.
          paths.current = new Map();
          trailRef.current = new Map();
          setTrails(new Map());
          setInit(msg);
          break;
        case 'state':
          handleState(msg);
          break;
        case 'ack':
          setLastAck(msg);
          break;
      }
    };

    socket.onclose = () => {
      setStatus('closed');
      if (closing.current) return;
      attempts.current += 1;
      const delay = Math.min(250 * 2 ** attempts.current, MAX_BACKOFF_MS);
      retryTimer.current = window.setTimeout(connect, delay);
    };

    socket.onerror = () => socket.close();
  }, [handleState]);

  useEffect(() => {
    closing.current = false;
    connect();
    return () => {
      closing.current = true;
      if (retryTimer.current !== null) window.clearTimeout(retryTimer.current);
      ws.current?.close();
    };
  }, [connect]);

  const send = useCallback(
    (action: CommandAction, payload: Record<string, unknown> = {}) => {
      const cmd_id = `c-${++cmdSeq.current}`;
      if (ws.current?.readyState === WebSocket.OPEN) {
        ws.current.send(JSON.stringify({ type: 'cmd', cmd_id, action, payload }));
      }
      return cmd_id;
    },
    [],
  );

  return { status, init, state, trails, lastAck, send, clearTrails };
}
