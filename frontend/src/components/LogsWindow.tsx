import { useEffect, useRef, useState } from "react";
import { runEventsStreamUrl, listChildRuns } from "../api/client";
import type { ChildRunSummary } from "../api/types";
import type { RunPhase } from "../store/useGraphStore";

// One Temporal history event, as streamed by GET /runs/{id}/events/stream.
// The payload carries BOTH a friendly summary and the raw proto dump so the
// Simple/Raw toggle can switch instantly without reconnecting.
type LogEvent = {
  event_id: number;
  event_time: string | null;
  event_type: string;
  summary: string;
  raw: string;
};

type Props = {
  workflowId: string;
  phase: RunPhase;
  onClose: () => void;
  // Nesting level when opened as a drill-down into a child workflow; shifts the
  // window so stacked child log windows cascade instead of overlapping.
  depth?: number;
  // Header label; defaults to "Logs". Child windows pass the spawning node.
  title?: string;
};

const TERMINAL: RunPhase[] = ["completed", "failed", "cancelled"];

// Floating, NON-modal log window: it streams a run's Temporal execution events
// live over SSE and stays interactive alongside the rest of the page (no
// backdrop, so Terminate / the canvas remain clickable). Drag it by the header.
// The accumulated log is kept after the run finishes — nothing is cleared on
// stream close.
export default function LogsWindow({ workflowId, phase, onClose, depth = 0, title = "Logs" }: Props) {
  const [events, setEvents] = useState<LogEvent[]>([]);
  const [ended, setEnded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Child workflows this run spawned (subgraphRef / map), and the one currently
  // drilled into (rendered as a nested LogsWindow). One open child per level; the
  // nested window can itself open its own child, giving arbitrary-depth drill-down.
  const [children, setChildren] = useState<ChildRunSummary[]>([]);
  const [openChild, setOpenChild] = useState<ChildRunSummary | null>(null);
  // Finished runs default to Raw (the summary line for a replayed history is
  // terse); live runs default to the readable Simple view. The user can flip
  // either way at any time.
  const startedTerminal = TERMINAL.includes(phase);
  const [mode, setMode] = useState<"simple" | "raw">(startedTerminal ? "raw" : "simple");

  // Draggable position (top-left of the window). Seeded to the upper-right area,
  // cascaded by nesting depth so drill-down windows don't land on top of each other.
  const [pos, setPos] = useState({ x: Math.max(12, window.innerWidth - 700 - depth * 36), y: 80 + depth * 36 });
  const dragRef = useRef<{ dx: number; dy: number } | null>(null);

  const bodyRef = useRef<HTMLDivElement | null>(null);
  const atBottomRef = useRef(true);

  // Open the stream once per workflow. Each `message` is a LogEvent; the server
  // sends a named `done` event when the workflow is closed and all events are
  // delivered, and a named `error` event if the stream breaks (worker gone,
  // terminated mid-stream) — surface those without tearing down what we have.
  useEffect(() => {
    setEvents([]);
    setEnded(false);
    setError(null);
    setChildren([]);
    setOpenChild(null);

    const es = new EventSource(runEventsStreamUrl(workflowId));

    es.onmessage = (e) => {
      try {
        const ev = JSON.parse(e.data) as LogEvent;
        setEvents((prev) => [...prev, ev]);
      } catch {
        // ignore malformed frame
      }
    };
    es.addEventListener("done", () => {
      setEnded(true);
      es.close();
    });
    es.addEventListener("error", (e) => {
      // Named server error event carries a JSON message; the generic transport
      // error (connection dropped) has no data.
      const data = (e as MessageEvent).data;
      if (data) {
        try {
          setError(JSON.parse(data).message ?? "stream error");
        } catch {
          setError("stream error");
        }
      }
    });

    return () => es.close();
  }, [workflowId]);

  // Auto-scroll to the newest line, but only if the user is already at the
  // bottom (so scrolling up to read history isn't yanked back down).
  useEffect(() => {
    const el = bodyRef.current;
    if (el && atBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [events, mode]);

  // This run's children are backfilled server-side as THIS stream is consumed, so
  // refetch the list each time a new child-workflow event arrives (INITIATED adds
  // one, STARTED/terminal update status) and once more when the stream ends.
  const childEventCount = events.reduce((n, ev) => n + (isChildEvent(ev.event_type) ? 1 : 0), 0);
  useEffect(() => {
    let cancelled = false;
    listChildRuns(workflowId)
      .then((c) => { if (!cancelled) setChildren(c); })
      .catch(() => { /* transient / none — keep what we have */ });
    return () => { cancelled = true; };
  }, [workflowId, childEventCount, ended]);

  const onBodyScroll = () => {
    const el = bodyRef.current;
    if (!el) return;
    atBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
  };

  // Simple view had nothing usable for a finished run → fall back to Raw so the
  // window is never blank (the safety net for replayed histories).
  const simpleEmpty =
    mode === "simple" &&
    events.length > 0 &&
    events.every((ev) => !ev.summary || !ev.summary.trim());
  const effectiveMode = simpleEmpty ? "raw" : mode;

  const onHeaderPointerDown = (e: React.PointerEvent) => {
    // Ignore drags that start on the header's buttons/toggle.
    if ((e.target as HTMLElement).closest("button")) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragRef.current = { dx: e.clientX - pos.x, dy: e.clientY - pos.y };
  };
  const onHeaderPointerMove = (e: React.PointerEvent) => {
    if (!dragRef.current) return;
    setPos({ x: e.clientX - dragRef.current.dx, y: e.clientY - dragRef.current.dy });
  };
  const onHeaderPointerUp = (e: React.PointerEvent) => {
    dragRef.current = null;
    (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
  };

  return (
    <>
    <div className="logs-window" style={{ left: pos.x, top: pos.y }}>
      <div
        className="logs-window-header"
        onPointerDown={onHeaderPointerDown}
        onPointerMove={onHeaderPointerMove}
        onPointerUp={onHeaderPointerUp}
      >
        <span className="logs-window-title">{title}</span>
        <div className="logs-window-modes">
          <button
            className={effectiveMode === "simple" ? "active" : ""}
            onClick={() => setMode("simple")}
          >
            Simple
          </button>
          <button
            className={effectiveMode === "raw" ? "active" : ""}
            onClick={() => setMode("raw")}
          >
            Raw
          </button>
        </div>
        <button className="logs-window-close" onClick={onClose} title="Close logs">
          ✕
        </button>
      </div>

      {children.length > 0 && (
        <div className="logs-window-children">
          <span className="logs-children-label">Subgraphs:</span>
          <span
            className="logs-children-hint"
            title="Subgraphs appear as the run's history streams through — on a fresh open of a finished run they fill in during replay (near-instant), not all at once. Reopen or wait if one is missing."
          >
            ⓘ
          </span>
          {children.map((c) => (
            <button
              key={c.child_workflow_id}
              className={`logs-child-chip${openChild?.child_workflow_id === c.child_workflow_id ? " active" : ""}`}
              title={`${c.child_workflow_id}${c.error_message ? ` — ${c.error_message}` : ""}`}
              onClick={() => setOpenChild(c)}
            >
              {childStatusIcon(c.status)} {childLabel(c)}
            </button>
          ))}
        </div>
      )}

      <div className="logs-window-body" ref={bodyRef} onScroll={onBodyScroll}>
        {events.length === 0 && !ended && !error && (
          <div className="logs-window-note">waiting for events…</div>
        )}
        {events.map((ev) => {
          if (effectiveMode === "simple") {
            // Empty summary = a noise event (WORKFLOW_TASK_*) the backend chose
            // not to describe — drop it from the readable view entirely.
            if (!ev.summary || !ev.summary.trim()) return null;
            return (
              <div key={ev.event_id} className="logs-line">
                <span className="logs-time">{fmtTime(ev.event_time)}</span>
                <span className="logs-id">#{ev.event_id}</span>
                <span className="logs-icon">{statusIcon(ev.event_type)}</span>
                <span>{ev.summary}</span>
              </div>
            );
          }
          return (
            <pre key={ev.event_id} className="logs-raw">
              {ev.raw}
            </pre>
          );
        })}
        {error && <div className="logs-window-note error">stream error: {error}</div>}
        {ended && <div className="logs-window-note">— stream ended —</div>}
      </div>
    </div>

    {openChild && (
      <LogsWindow
        workflowId={openChild.child_workflow_id}
        phase={childPhase(openChild.status)}
        depth={depth + 1}
        title={`Logs · ${childLabel(openChild)}`}
        onClose={() => setOpenChild(null)}
      />
    )}
    </>
  );
}

// "12:04:01" from an ISO timestamp; blank if absent/unparseable.
function fmtTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString();
}

// Status glyph per activity lifecycle event; blank for any other event type so
// the line still shows its summary without a leading icon.
const STATUS_ICONS: Record<string, string> = {
  EVENT_TYPE_ACTIVITY_TASK_SCHEDULED: "⏳",
  EVENT_TYPE_ACTIVITY_TASK_STARTED: "▶️",
  EVENT_TYPE_ACTIVITY_TASK_COMPLETED: "✅",
  EVENT_TYPE_ACTIVITY_TASK_FAILED: "❌",
  // Subgraph (child workflow) lifecycle — same glyphs as the chip bar.
  EVENT_TYPE_START_CHILD_WORKFLOW_EXECUTION_INITIATED: "⏳",
  EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_STARTED: "▶️",
  EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_COMPLETED: "✅",
  EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_FAILED: "❌",
  EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_TIMED_OUT: "❌",
  EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_CANCELED: "🚫",
  EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_TERMINATED: "🚫",
};

function statusIcon(eventType: string): string {
  return STATUS_ICONS[eventType] ?? "";
}

// Events that spawn/advance a child workflow — arrival of one means the child_runs
// cache just changed server-side, so the child list is worth refetching.
function isChildEvent(eventType: string): boolean {
  return (
    eventType === "EVENT_TYPE_START_CHILD_WORKFLOW_EXECUTION_INITIATED" ||
    eventType.startsWith("EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_")
  );
}

// A child chip's label: the spawning node, with the map fan-out index when present.
function childLabel(c: ChildRunSummary): string {
  return c.item_index != null ? `${c.node_id}[${c.item_index}]` : c.node_id;
}

// Child terminal status → the RunPhase a nested LogsWindow expects (drives its
// Simple/Raw default). null status = still live → "running".
function childPhase(status?: string | null): RunPhase {
  switch (status) {
    case "completed":
      return "completed";
    case "failed":
    case "timed_out":
      return "failed";
    case "cancelled":
    case "terminated":
      return "cancelled";
    default:
      return "running";
  }
}

function childStatusIcon(status?: string | null): string {
  switch (status) {
    case "completed":
      return "✅";
    case "failed":
    case "timed_out":
      return "❌";
    case "cancelled":
    case "terminated":
      return "🚫";
    default:
      return "▶️"; // live
  }
}
