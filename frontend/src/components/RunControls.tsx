import { useEffect, useRef } from "react";
import {
  cancelRun,
  forcePauseRun,
  getRunStatus,
  pauseRun,
  resumeRun,
  startRun,
  terminateRun,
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
  const setRunCancelled = useGraphStore((s) => s.setRunCancelled);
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
          s.failed_node ?? null,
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
  // Cancel (cooperative) and Terminate (forceful) both end the run, then show
  // it as a gray "cancelled" phase with the node tints cleared.
  const stillActive = run.phase === "running" || run.phase === "paused";

  const handleCancel = async () => {
    if (!run.workflowId) return;
    if (stillActive) {
      try {
        await cancelRun(run.workflowId);
      } catch (err) {
        setApiError(toApiError(err).message);
      }
    }
    setRunCancelled();
  };

  const handleTerminate = async () => {
    if (!run.workflowId) return;
    if (stillActive) {
      try {
        await terminateRun(run.workflowId);
      } catch (err) {
        setApiError(toApiError(err).message);
      }
    }
    setRunCancelled();
  };

  // Clear status: tear down a still-active workflow on Temporal, then fully
  // reset the local display back to idle (unlike Cancel/Terminate above).
  const handleClear = async () => {
    if (run.workflowId && stillActive) {
      try {
        await terminateRun(run.workflowId);
      } catch (err) {
        setApiError(toApiError(err).message);
      }
    }
    resetRun();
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
        <button className="secondary" onClick={handleClear} disabled={!run.workflowId}>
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
          {/* Forceful kill on Temporal (skips cooperative cancellation). */}
          <button className="danger" onClick={handleTerminate}>
            ⨯ Terminate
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
        {run.phase === "failed" && (
          <div className="error-banner">
            {run.failedNode ? (
              <>Run failed at node <code>{run.failedNode}</code>{run.message ? `: ${run.message}` : ""}</>
            ) : (
              <>Run failed{run.message ? `: ${run.message}` : ""}</>
            )}
          </div>
        )}
        {run.error && <div className="error-banner">{run.error}</div>}
      </div>
    </div>
  );
}
