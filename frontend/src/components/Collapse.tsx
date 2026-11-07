/**
 * Animated open/close for a block of unknown height.
 *
 * A grid row going 0fr -> 1fr animates to the content's real height, which
 * `height: auto` cannot. The content stays mounted for the exit, then unmounts,
 * so a closed panel costs nothing per frame (this re-renders at the tick rate).
 */

import type { ReactNode } from 'react';
import { usePresence } from '../lib/motion';
import { Icon } from '../lib/icons';

export function Collapse({
  open, children, className = '',
}: { open: boolean; children: ReactNode; className?: string }) {
  const mounted = usePresence(open, 300);
  return (
    <div className={`collapse ${open ? 'open' : ''} ${className}`} inert={!open}>
      <div className="collapse-inner">{mounted && children}</div>
    </div>
  );
}

/** A chevron that points down when open and right when closed. */
export function Chevron({ size = 13 }: { size?: number }) {
  return (
    <span className="chev">
      <Icon name="chevron" size={size} />
    </span>
  );
}
