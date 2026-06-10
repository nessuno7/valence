import { useEffect, useRef } from "react";
import {
  cancelRun,
  forcePauseRun,
  getRunStatus,
  pauseRun,
  resumeRun,
  startRun,
  toApiError,
} from "../api/client";
import { useGraphStore } from "../store/useGraphStore";

export default function RunControls() {
  const loadedGraphId = useGraphStore((s) => s.loadedGraphId);
  const nodes = useGraphStore((s) => s.nodes);
  const dirty = useGraphStore((s) => s.dirty);
  const run = useGraphStore((s) => s.run);
  const setRunStarted = useGraphStore((s) => s.setRunStarted);
  const setRunStatus = useGraphStore((s) => s.setRunStatus);
  const setRunError = useGraphStore((s) => s.setRunError);
  const resetRun = useGraphStore((s) => s.resetRun);
  const setApiError = useGraphStore((s) => s.setApiError);
  const setValidationErrors = useGraphStore((s) => s.setValidationErrors);

  const pollRef = useRef<number | null>(null);

  // Poll status every 1s while a run is active.
  useEffect(() => {
    if (!run.workflowId) return;
    if (run.phase === "completed" || run.phase === "failed" || run.phase === "cancelled") return;

    const tick = async () => {
      try {
        const s = await getRunStatus(run.workflowId!);
        setRunStatus(
          s.phase,
          s.message,
          s.completed,
          s.pending,
          s.pending_nodes,
          s.completed_nodes,
          s.awaiting_input ?? {},
        );
      } catch (err) {
        setRunError(toApiError(err).message);
      }
    };
    tick();
    pollRef.current = window.setInterval(tick, 1000);
    return () => {
      if (pollRef.current !== null) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [run.workflowId, run.phase, setRunStatus, setRunError]);

  const handleRun = async () => {
    setApiError(null);
    if (!loadedGraphId) {
      setApiError("Save the graph before running.");
      return;
    }
    try {
      const r = await startRun(loadedGraphId);
      setRunStarted(r.workflow_id);
      setValidationErrors([]);
    } catch (err) {
      const e = toApiError(err);
      setApiError(e.message);
      setValidationErrors(e.validation_errors ?? []);
    }
  };

  const handlePause = async () => {
    if (!run.workflowId) return;
    try {
      await pauseRun(run.workflowId);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };
  const handleForcePause = async () => {
    if (!run.workflowId) return;
    try {
      await forcePauseRun(run.workflowId);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };
  const handleResume = async () => {
    if (!run.workflowId) return;
    try {
      await resumeRun(run.workflowId);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };
  const handleCancel = async () => {
    if (!run.workflowId) return;
    try {
      await cancelRun(run.workflowId);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  const active = run.workflowId !== null && run.phase !== "idle";
  const total = nodes.length;
  const phaseColor: Record<typeof run.phase, string> = {
    idle: "#6b7280",
    running: "#3b82f6",
    completed: "#16a34a",
    failed: "#dc2626",
    paused: "#d97706",
    cancelled: "#6b7280",
  };

  return (
    <div className="actions">
      <h3 style={{ marginTop: 0 }}>Run</h3>

      {dirty && (
        <div className="unsaved-warning" role="status">
          ⚠ Unsaved changes — Run executes the last <strong>saved</strong> graph.
        </div>
      )}

      <div className="button-row">
        <button onClick={handleRun} disabled={!loadedGraphId || run.phase === "running"}>
          ▶ Run
        </button>
        <button className="secondary" onClick={resetRun} disabled={!run.workflowId}>
          Clear status
        </button>
      </div>

      {active && (
        <div className="button-row">
          <button onClick={handlePause} disabled={run.phase !== "running"}>
            ⏸ Pause
          </button>
          {/* Force pause: cancels in-flight activities immediately and parks
              until resume. Enabled while running OR while a soft pause is
              stuck draining, so users can escalate. */}
          <button
            onClick={handleForcePause}
            disabled={run.phase !== "running" && run.phase !== "paused"}
            style={{ background: "#d97706", borderColor: "#d97706" }}
          >
            ⏯ Force pause
          </button>
          <button onClick={handleResume} disabled={run.phase !== "paused"}>
            ▶ Resume
          </button>
          <button className="danger" onClick={handleCancel}>
            ■ Cancel
          </button>
        </div>
      )}

      <div className="run-status">
        <div>
          <strong>Phase:</strong>{" "}
          <span style={{ color: phaseColor[run.phase], fontWeight: 600 }}>{run.phase}</span>
        </div>
        {run.message && (
          <div className="small muted">backend status: {run.message}</div>
        )}
        {run.workflowId && (
          <div className="small muted">workflow_id: <code>{run.workflowId}</code></div>
        )}
        {run.completedTasks !== null && (
          <div>
            <strong>Completed:</strong> {run.completedTasks}
            <span className="muted small">
              {" "}(graph has {total} {total === 1 ? "node" : "nodes"}; branches may skip some)
            </span>
          </div>
        )}
        {run.error && <div className="error-banner">{run.error}</div>}
      </div>
    </div>
  );
}
