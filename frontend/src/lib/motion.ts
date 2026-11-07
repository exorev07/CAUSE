/**
 * Small state helpers for panels that open and close.
 *
 * Which panels a viewer keeps open is a per-browser convenience, so it lives in
 * localStorage. Storage can be missing or throw (private windows, blocked site
 * data), and the UI must work the same without it, defaults and all.
 */

import { useCallback, useEffect, useState } from 'react';

const PREFIX = 'cause.ui.';

export function usePersistentState<T>(key: string, initial: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(PREFIX + key);
      return raw === null ? initial : (JSON.parse(raw) as T);
    } catch {
      return initial;
    }
  });
  const set = useCallback(
    (v: T) => {
      setValue(v);
      try {
        localStorage.setItem(PREFIX + key, JSON.stringify(v));
      } catch {
        // Blocked storage: the choice still holds for this tab.
      }
    },
    [key],
  );
  return [value, set];
}

/**
 * Whether something that is closing should still be in the DOM, so it can play
 * its exit animation before it unmounts. True at once on open; stays true for
 * `exitMs` after close.
 */
export function usePresence(open: boolean, exitMs = 180): boolean {
  const [mounted, setMounted] = useState(open);
  // Adjusting state during render (not in an effect) so the opening frame
  // already has the content: no one-frame flash of an empty panel.
  if (open && !mounted) setMounted(true);
  useEffect(() => {
    if (open) return;
    const t = setTimeout(() => setMounted(false), exitMs);
    return () => clearTimeout(t);
  }, [open, exitMs]);
  return mounted;
}
