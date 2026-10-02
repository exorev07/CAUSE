/** Live task list plus the recent event feed. */

import type { EventFrame, StateFrame } from '../types';
import { SEVERITY_COLORS, uncertaintyColor } from '../lib/colors';

function EventRow({ event }: { event: EventFrame }) {
  return (
    <div className="event-row">
      <span className="event-dot" style={{ background: SEVERITY_COLORS[event.severity] }} />
      <span className="muted small mono">{event.tick}</span>
      <span className="event-text">{event.text}</span>
    </div>
  );
}

export function TaskPanel({ state }: { state: StateFrame }) {
  // Most urgent first -- manager priority outranks computed info value.
  const tasks = [...state.tasks].sort(
    (a, b) => b.priority - a.priority || b.info_value - a.info_value,
  );
  const events = [...state.events].reverse().slice(0, 14);

  return (
    <>
      <div className="panel">
        <div className="panel-title">
          Tasks<span className="muted small">{tasks.length} live</span>
        </div>
        <div className="scroll short">
          {tasks.length === 0 && <div className="empty">no open tasks</div>}
          {tasks.map((task) => (
            <div key={task.id} className="task-row">
              <span
                className="dot"
                style={{ background: uncertaintyColor(task.info_value) }}
              />
              <span className="mono small">{task.id.replace('task-', '#')}</span>
              {task.priority > 0 && <span className="pill urgent">P{task.priority}</span>}
              <span className="muted small">{task.status}</span>
              <span className="spacer" />
              <span className="muted small">{task.info_value.toFixed(2)}</span>
              <span className="mono small">{task.assigned_drone_id ?? '—'}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="panel">
        <div className="panel-title">Events</div>
        <div className="scroll short">
          {events.length === 0 && <div className="empty">nothing yet</div>}
          {events.map((event, i) => (
            <EventRow key={`${event.tick}-${i}`} event={event} />
          ))}
        </div>
      </div>
    </>
  );
}
