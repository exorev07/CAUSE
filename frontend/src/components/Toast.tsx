/**
 * A refused command, shown briefly over the map. Keyed by command id by the
 * caller, so each refusal gets its own timer; it used to stay up until the next
 * ack, covering the map for as long as the manager did nothing.
 */

import { useEffect, useState } from 'react';
import { Icon } from '../lib/icons';

const SHOW_MS = 5000;
const EXIT_MS = 200;

export function ErrorToast({ message }: { message: string }) {
  const [phase, setPhase] = useState<'in' | 'out' | 'gone'>('in');

  useEffect(() => {
    if (phase === 'gone') return;
    const t = phase === 'in'
      ? setTimeout(() => setPhase('out'), SHOW_MS)
      : setTimeout(() => setPhase('gone'), EXIT_MS);
    return () => clearTimeout(t);
  }, [phase]);

  if (phase === 'gone') return null;
  return (
    <div className={`toast error ${phase === 'out' ? 'leaving' : ''}`} role="alert">
      {message}
      <button className="toast-close" aria-label="dismiss" onClick={() => setPhase('out')}>
        <Icon name="x" size={11} />
      </button>
    </div>
  );
}
