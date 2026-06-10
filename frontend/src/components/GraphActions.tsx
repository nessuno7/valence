import { useEffect, useState } from "react";
import {
  createGraph,
  getGraph,
  listGraphs,
  toApiError,
  updateGraph,
} from "../api/client";
import type { GraphListItem } from "../api/types";
import { deserializeGraph, useGraphStore } from "../store/useGraphStore";

export default function GraphActions() {
  const nodes = useGraphStore((s) => s.nodes);
  const edges = useGraphStore((s) => s.edges);
  const graphName = useGraphStore((s) => s.graphName);
  const loadedGraphId = useGraphStore((s) => s.loadedGraphId);
  const dirty = useGraphStore((s) => s.dirty);
  const setGraphName = useGraphStore((s) => s.setGraphName);
  const setLoadedGraph = useGraphStore((s) => s.setLoadedGraph);
  const clearGraph = useGraphStore((s) => s.clearGraph);
  const setDirty = useGraphStore((s) => s.setDirty);
  const setValidationErrors = useGraphStore((s) => s.setValidationErrors);
  const setApiError = useGraphStore((s) => s.setApiError);
  const toPayload = useGraphStore((s) => s.toPayload);

  const [graphList, setGraphList] = useState<GraphListItem[]>([]);
  const [selectedToLoad, setSelectedToLoad] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);

  const refreshList = async () => {
    try {
      const list = await listGraphs();
      setGraphList(list);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  useEffect(() => {
    refreshList();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function clientChecks(): string[] {
    const errs: string[] = [];
    if (nodes.length === 0) errs.push("Graph is empty — add at least one node.");
    for (const e of edges) {
      if (!e.sourceHandle || !e.targetHandle) {
        errs.push(`Edge ${e.id} is missing a source slot or target port.`);
      }
    }
    if (!graphName.trim()) errs.push("Graph name is required.");
    return errs;
  }

  const handleSave = async () => {
    setApiError(null);
    const local = clientChecks();
    if (local.length) {
      setValidationErrors(local);
      return;
    }
    setSaving(true);
    try {
      const payload = toPayload();
      const res = loadedGraphId
        ? await updateGraph(loadedGraphId, payload)
        : await createGraph(payload);
      setValidationErrors(res.validation_errors ?? []);
      if (!loadedGraphId) {
        // newly created — adopt the id so subsequent saves are updates
        setLoadedGraph(res.id, res.name, nodes, edges);
      }
      setDirty(false); // persisted — clear the unsaved-changes warning
      await refreshList();
    } catch (err) {
      const e = toApiError(err);
      setApiError(e.message);
      setValidationErrors(e.validation_errors ?? []);
    } finally {
      setSaving(false);
    }
  };

  const handleLoad = async () => {
    if (!selectedToLoad) return;
    setApiError(null);
    setLoading(true);
    try {
      const g = await getGraph(selectedToLoad);
      const { nodes: rfNodes, edges: rfEdges } = deserializeGraph(g.nodes, g.edges);
      setLoadedGraph(g.id, g.name, rfNodes, rfEdges);
      setValidationErrors(g.validation_errors ?? []);
    } catch (err) {
      setApiError(toApiError(err).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="actions">
      <h3 style={{ marginTop: 0 }}>Graph</h3>

      <label className="field">
        <span>Name</span>
        <input
          type="text"
          value={graphName}
          placeholder="my-graph"
          onChange={(e) => setGraphName(e.target.value)}
        />
      </label>

      <div className="muted small">
        {loadedGraphId ? (
          <>Editing graph <code>{loadedGraphId}</code> — Save will update.</>
        ) : (
          <>Unsaved — Save will create a new graph.</>
        )}
      </div>

      {dirty && (
        <div className="unsaved-badge" role="status">
          ● Unsaved changes — Save to persist.
        </div>
      )}

      <div className="button-row">
        <button onClick={handleSave} disabled={saving}>
          {saving ? "Saving…" : loadedGraphId ? "Update graph" : "Save graph"}
        </button>
        <button
          className="secondary"
          onClick={() => {
            clearGraph();
            setSelectedToLoad("");
          }}
        >
          New
        </button>
      </div>

      <hr />

      <label className="field">
        <span>Load existing</span>
        <select value={selectedToLoad} onChange={(e) => setSelectedToLoad(e.target.value)}>
          <option value="">— select a graph —</option>
          {graphList.map((g) => (
            <option key={g.id} value={g.id}>
              {g.name} ({g.id.slice(0, 8)}…)
            </option>
          ))}
        </select>
      </label>
      <div className="button-row">
        <button onClick={handleLoad} disabled={loading || !selectedToLoad}>
          {loading ? "Loading…" : "Load"}
        </button>
        <button className="secondary" onClick={refreshList}>
          Refresh list
        </button>
      </div>
    </div>
  );
}
