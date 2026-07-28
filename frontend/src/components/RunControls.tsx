import { useEffect, useRef, useState } from "react";
import {
  cancelRun,
  clearRuns,
  forcePauseRun,
  getDownloadUrl,
  getRunStatus,
  listRuns,
  pauseRun,
  resumeRun,
  startRun,
  terminateRun,
  toApiError,
} from "../api/client";
import type { FileRef, OutputValue, RunSummary } from "../api/types";
import { useGraphStore } from "../store/useGraphStore";
import LogsWindow from "./LogsWindow";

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
  const selectRun = useGraphStore((s) => s.selectRun);
  const setApiError = useGraphStore((s) => s.setApiError);
  const setValidationErrors = useGraphStore((s) => s.setValidationErrors);

  const pollRef = useRef<number | null>(null);
  // Consecutive failed status polls. A live run's status query can hiccup
  // transiently — the worker is briefly too busy to answer (503), or the API is
  // mid-reload ("network error") — while the workflow runs on fine. Swallow a
  // few of these so they don't flash a banner; only surface after the failures
  // persist (≈ a real worker-down / stuck run), and reset on the first success.
  const pollFailRef = useRef(0);
  const POLL_FAIL_LIMIT = 5;

  // Past runs of the loaded graph, most recent first (backend-ordered).
  const [runHistory, setRunHistory] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  // Floating, non-modal Temporal event-log window (live SSE stream).
  const [logsOpen, setLogsOpen] = useState(false);

  const refreshHistory = async (graphId: string) => {
    try {
      setRunHistory(await listRuns(graphId));
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  // Reload the history when the graph changes or whenever a run starts/changes
  // phase (so a just-finished run shows its terminal status in the list).
  useEffect(() => {
    if (!loadedGraphId) {
      setRunHistory([]);
      setSelectedRunId("");
      return;
    }
    refreshHistory(loadedGraphId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadedGraphId, run.workflowId, run.phase]);

  // Poll status while a run is active. Self-scheduling (NOT setInterval): each
  // poll waits for the previous one to settle before scheduling the next, so a
  // slow status query during a long activity can't pile up overlapping requests
  // that flood the worker's query queue and all time out together (which froze
  // the node tints on a stale frame). The 1s gap is measured after completion.
  useEffect(() => {
    if (!run.workflowId) return;
    if (run.phase === "completed" || run.phase === "failed" || run.phase === "cancelled") return;

    let cancelled = false;
    pollFailRef.current = 0;  // fresh run / phase change → start tolerant again

    const tick = async () => {
      try {
        const s = await getRunStatus(run.workflowId!);
        pollFailRef.current = 0;  // recovered → drop any pending transient error
        setRunStatus(
          s.phase,
          s.message,
          s.completed,
          s.pending,
          s.pending_nodes,
          s.completed_nodes,
          s.awaiting_input ?? {},
          s.failed_node ?? null,
          s.result ?? null,
        );
      } catch (err) {
        // Tolerate a few consecutive failures before surfacing — a single
        // transient hiccup mid-loop shouldn't paint (and then clear) a banner.
        pollFailRef.current += 1;
        if (pollFailRef.current >= POLL_FAIL_LIMIT) {
          setRunError(toApiError(err).message);
        }
      } finally {
        if (!cancelled) pollRef.current = window.setTimeout(tick, 1000);
      }
    };
    tick();
    return () => {
      cancelled = true;
      if (pollRef.current !== null) {
        window.clearTimeout(pollRef.current);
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
      if (
        !window.confirm(
          "Terminate should only be used if the workflow is stuck. It can leave child workflows running. Continue?",
        )
      ) {
        return;
      }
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

  // Delete all run history for the loaded graph (backend terminates any
  // still-open run first). Resets the panel since the active run, if any, is
  // among those deleted.
  const handleClearRuns = async () => {
    if (!loadedGraphId) return;
    if (!window.confirm("Delete all run history for this graph? Any still-running workflow will be terminated.")) {
      return;
    }
    try {
      await clearRuns(loadedGraphId);
      setSelectedRunId("");
      resetRun();
      await refreshHistory(loadedGraphId);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  // Fetch a presigned URL for a sink's file output and trigger the download.
  // An anchor click (not window.open) survives the await without a popup block;
  // the URL's Content-Disposition makes the browser download instead of navigate.
  const handleDownload = async (nodeId: string) => {
    if (!run.workflowId) return;
    try {
      const { url } = await getDownloadUrl(run.workflowId, nodeId);
      const a = document.createElement("a");
      a.href = url;
      a.rel = "noopener";
      document.body.appendChild(a);
      a.click();
      a.remove();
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
          {/* Live Temporal event log — opens a draggable, non-modal window that
              keeps streaming (and stays visible) even after the run finishes. */}
          <button className="secondary" onClick={() => setLogsOpen(true)} disabled={!run.workflowId}>
            ▤ Logs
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
        {run.phase === "completed" && run.result && Object.keys(run.result).length > 0 && (
          <div className="run-output">
            <strong>Output:</strong>
            <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
              {Object.entries(run.result).map(([nodeId, fields]) => (
                <li key={nodeId} className="small">
                  <code>{nodeId}</code>
                  <ul style={{ margin: "2px 0 0", paddingLeft: 16 }}>
                    {Object.entries(fields).map(([fname, fval]) => (
                      <li key={fname} className="small">
                        <strong>{fname}</strong>:{" "}
                        {isFileOutput(fval) ? (
                          <>
                            {fval.filename}{" "}
                            <button
                              className="link-button"
                              onClick={() => handleDownload(nodeId)}
                              title={`Download ${fval.filename}`}
                            >
                              ⬇ Download
                            </button>
                          </>
                        ) : (
                          fmtOutputValue(fval)
                        )}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </div>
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

      {loadedGraphId && (
        <>
          <hr />
          <label className="field">
            <span>Past runs</span>
            <select
              value={selectedRunId}
              onChange={(e) => {
                const id = e.target.value;
                setSelectedRunId(id);
                if (id) selectRun(id);
              }}
            >
              <option value="">— select a past run —</option>
              {runHistory.map((r) => (
                <option key={r.workflow_id} value={r.workflow_id}>
                  {fmtRunLabel(r)}
                </option>
              ))}
            </select>
          </label>
          <div className="button-row">
            <button className="secondary" onClick={() => refreshHistory(loadedGraphId)}>
              Refresh runs
            </button>
            <button className="danger" onClick={handleClearRuns} disabled={runHistory.length === 0}>
              Clear runs
            </button>
          </div>
        </>
      )}

      {logsOpen && run.workflowId && (
        <LogsWindow
          workflowId={run.workflowId}
          phase={run.phase}
          onClose={() => setLogsOpen(false)}
        />
      )}
    </div>
  );
}

// A result entry is a file output (vs. a plain message string) when it's a
// FileRef-shaped object — render it as a Download button.
function isFileOutput(val: OutputValue): val is FileRef {
  return typeof val === "object" && val !== null && "key" in val && "filename" in val;
}

// An `Any`-typed output can be a dict/array at runtime — String() would render
// it as "[object Object]". Pretty-print objects as JSON; leave scalars as-is.
function fmtOutputValue(val: OutputValue): string {
  return typeof val === "object" && val !== null ? JSON.stringify(val) : String(val);
}

// Dropdown label for a past run: "<local time> · <status> · …<short id>".
// Runs arrive most-recent-first, so the first option is the latest run.
function fmtRunLabel(r: RunSummary): string {
  const status = r.status ?? "running";
  const d = new Date(r.created_at);
  const when = Number.isNaN(d.getTime()) ? r.created_at : d.toLocaleString();
  return `${when} · ${status} · …${r.workflow_id.slice(-8)}`;
}
