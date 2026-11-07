/** Live task list and the recent event feed, as two tabs of one panel. */

import { useLayoutEffect, useRef, useState } from 'react';
import type { CommandAction, EventFrame, StateFrame } from '../types';
import { SEVERITY_COLORS, uncertaintyColor } from '../lib/colors';
import { Icon } from '../lib/icons';
import { Chevron } from './Collapse';

function EventRow({ event }: { event: EventFrame }) {
  return (
    <div className="event-row">
      <span className="event-dot" style={{ background: SEVERITY_COLORS[event.severity] }} />
      <span className="mono muted event-tick">{event.tick}</span>
      <span className="event-text" title={event.text}>{event.text}</span>
    </div>
  );
}

interface Props {
  state: StateFrame;
  send: (action: CommandAction, payload?: Record<string, unknown>) => string;
  open: boolean;
  setOpen: (v: boolean) => void;
}

/**
 * Keys that survive the feed sliding. The feed is a rolling window, so an index
 * key would shift on every new event and re-mount (and re-animate) every row;
 * tick plus order within the tick names each event for as long as it is shown.
 */
function keyed(events: EventFrame[]): [string, EventFrame][] {
  const seen = new Map<number, number>();
  return events.map((e) => {
    const n = seen.get(e.tick) ?? 0;
    seen.set(e.tick, n + 1);
    return [`${e.tick}.${n}`, e];
  });
}

type Tab = 'tasks' | 'events';

export function TaskPanel({ state, send, open, setOpen }: Props) {
  const [tab, setTab] = useState<Tab>('tasks');
  const pick = (t: Tab) => {
    setTab(t);
    setOpen(true); // a tab on a folded panel should show that tab
  };
  // A replay owns the world until it plays out; the server refuses edits anyway.
  const locked = state.replay != null;

  // Most urgent first -- manager priority outranks computed info value.
  const tasks = [...state.tasks].sort(
    (a, b) => b.priority - a.priority || b.info_value - a.info_value,
  );
  // The tab has the room the old squeezed feed did not, so show more of it.
  const events = keyed(state.events).reverse().slice(0, 40);

  // The underline slides to the active tab. Set on the DOM node directly: it is
  // pure presentation, and the Tasks tab changes width as its count changes.
  const tabsRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const on = tabsRef.current?.querySelector<HTMLElement>('[aria-selected="true"]');
    const bar = tabsRef.current?.querySelector<HTMLElement>('.tab-indicator');
    if (!on || !bar) return;
    bar.style.width = `${on.offsetWidth}px`;
    bar.style.transform = `translateX(${on.offsetLeft}px)`;
  }, [tab, tasks.length]);

  return (
    <section className={`panel panel-activity ${open ? '' : 'collapsed'}`}>
      <div className="tabs" role="tablist" ref={tabsRef}>
        <button
          role="tab"
          aria-selected={tab === 'tasks'}
          className={tab === 'tasks' ? 'on' : ''}
          onClick={() => pick('tasks')}
        >
          Tasks <span className="count">{tasks.length}</span>
        </button>
        <button
          role="tab"
          aria-selected={tab === 'events'}
          className={tab === 'events' ? 'on' : ''}
          onClick={() => pick('events')}
        >
          Events
        </button>
        <span className={`tab-indicator ${open ? '' : 'hidden'}`} aria-hidden="true" />
        <span className="spacer" />
        <button
          className="fold-btn"
          aria-expanded={open}
          aria-label={open ? 'fold tasks and events' : 'unfold tasks and events'}
          title={open ? 'fold' : 'unfold'}
          onClick={() => setOpen(!open)}
        >
          <Chevron />
        </button>
      </div>

      <div className="panel-body" inert={!open}>
        {tab === 'tasks' ? (
          <div className="scroll tab-body" key="tasks">
            {tasks.length === 0 && <div className="empty">no open tasks</div>}
            {tasks.map((task) => (
              <div key={task.id} className="task-row">
                <span
                  className="dot"
                  style={{ background: uncertaintyColor(task.info_value) }}
                  title={`info value ${task.info_value.toFixed(2)}`}
                />
                <span className="mono task-id">{task.id.replace('task-', '#')}</span>
                {task.priority > 0 && <span className="pill urgent">P{task.priority}</span>}
                <span className="muted">{task.status.replace('_', ' ')}</span>
                <span className="spacer" />
                <span className="mono muted">{task.info_value.toFixed(2)}</span>
                <span className="mono task-holder">{task.assigned_drone_id ?? '—'}</span>
                <span className="task-actions">
                  {/* Priority enters as information, like a region flag; unlike
                      one it also applies to this live task. */}
                  <select
                    title="set this task's priority"
                    value={task.priority}
                    disabled={locked}
                    onChange={(e) =>
                      send('set_task_priority', {
                        task_id: task.id,
                        priority: Number(e.target.value),
                      })
                    }
                  >
                    {task.priority === 0 && <option value={0}>P–</option>}
                    {[1, 2, 3, 4, 5].map((p) => (
                      <option key={p} value={p}>P{p}</option>
                    ))}
                  </select>
                  {/* The server also refuses tasks held out of contact; the
                      refusal shows as an error toast. */}
                  <button
                    className="icon-only"
                    title="cancel: the holder lets go and the asset is snoozed"
                    aria-label={`cancel ${task.id}`}
                    disabled={locked || task.origin === 'verify'}
                    onClick={() => send('cancel_task', { task_id: task.id })}
                  >
                    <Icon name="x" size={11} />
                  </button>
                </span>
              </div>
            ))}
          </div>
        ) : (
          <div className="scroll tab-body" key="events">
            {events.length === 0 && <div className="empty">nothing yet</div>}
            {events.map(([key, event]) => (
              <EventRow key={key} event={event} />
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
