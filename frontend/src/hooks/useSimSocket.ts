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
  AwardFrame,
  CommandAction,
  InitFrame,
  LatLon,
  ServerMessage,
  StateFrame,
} from '../types';
import { WS_URL } from '../lib/api';

const MAX_BACKOFF_MS = 8000;
/** Keep trails bounded; at 5 Hz this is a few minutes of history per drone. */
const MAX_TRAIL_POINTS = 600;
/** Recovery-chart window: one point per frame, a few minutes at 3 Hz. */
const MAX_HISTORY_POINTS = 900;

/** One frame's worth of the numbers the recovery chart draws. */
export interface HistoryPoint {
  tick: number;
  anomaliesOpen: number;
}

export type ConnectionStatus = 'connecting' | 'open' | 'closed';

export interface SimSocket {
  status: ConnectionStatus;
  init: InitFrame | null;
  state: StateFrame | null;
  /** Actually-travelled positions per drone, accumulated client-side. */
  trails: Map<string, LatLon[]>;
  /** Per-frame metric history, client-side; the server sends only the present. */
  history: HistoryPoint[];
  /**
   * Each drone's most recent award. A frame carries only that tick's awards, so
   * read straight off the frame a bid breakdown shows for one tick and vanishes.
   */
  lastAwards: Map<string, AwardFrame>;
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
  const [history, setHistory] = useState<HistoryPoint[]>([]);
  const [lastAwards, setLastAwards] = useState<Map<string, AwardFrame>>(new Map());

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
    if (frame.awards.length) {
      setLastAwards((prev) => {
        const next = new Map(prev);
        for (const award of frame.awards) next.set(award.drone_id, award);
        return next;
      });
    }
    setHistory((prev) => {
      // One point per tick: a paused sim keeps re-sending the same one. A rebuilt
      // world always arrives as a fresh `init`, which clears this, so a frame
      // that does not move forward is stale and is skipped, never a restart.
      if (prev.length && prev[prev.length - 1].tick >= frame.tick) return prev;
      const next = [...prev, { tick: frame.tick, anomaliesOpen: frame.metrics.anomalies_open }];
      return next.length > MAX_HISTORY_POINTS ? next.slice(-MAX_HISTORY_POINTS) : next;
    });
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
      // A superseded socket can still deliver a frame or two before it closes.
      if (ws.current !== socket) return;
      const msg = JSON.parse(event.data) as ServerMessage;
      switch (msg.type) {
        case 'init':
          // A fresh init means the world was rebuilt: drop every cache.
          paths.current = new Map();
          trailRef.current = new Map();
          setTrails(new Map());
          setHistory([]);
          setLastAwards(new Map());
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
      // Only the current socket may reconnect. In dev, StrictMode mounts twice:
      // the first socket is closed by cleanup, but its close event lands after
      // the remount has reset `closing`, and used to start a second live socket
      // that fed every frame in twice, interleaved and out of tick order.
      if (ws.current !== socket) return;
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

  return { status, init, state, trails, history, lastAwards, lastAck, send, clearTrails };
}
