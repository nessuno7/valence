import { useEffect, useState } from "react";
import { useReactFlow } from "@xyflow/react";
import {
  createGraph,
  createSubgraph,
  deleteSubgraph,
  getGraph,
  getSubgraph,
  listGraphs,
  listGraphDefaults,
  listSubgraphs,
  toApiError,
  updateGraph,
  updateSubgraph,
} from "../api/client";
import type { GraphDefaultBinding, GraphListItem } from "../api/types";
import { loadCatalog } from "../nodes/catalog";
import { deserializeGraph, useGraphStore } from "../store/useGraphStore";
import { useBindingsStore } from "../store/useBindingsStore";
import { useSchemaStore } from "../store/useSchemaStore";
import GraphBindingPicker from "./GraphBindingPicker";

export default function GraphActions() {
  const nodes = useGraphStore((s) => s.nodes);
  const edges = useGraphStore((s) => s.edges);
  const graphName = useGraphStore((s) => s.graphName);
  const loadedGraphId = useGraphStore((s) => s.loadedGraphId);
  const loadedKind = useGraphStore((s) => s.loadedKind);
  const dirty = useGraphStore((s) => s.dirty);
  const setGraphName = useGraphStore((s) => s.setGraphName);
  const setLoadedGraph = useGraphStore((s) => s.setLoadedGraph);
  const clearGraph = useGraphStore((s) => s.clearGraph);
  const setDirty = useGraphStore((s) => s.setDirty);
  const setValidationErrors = useGraphStore((s) => s.setValidationErrors);
  const setWarnings = useGraphStore((s) => s.setWarnings);
  const setApiError = useGraphStore((s) => s.setApiError);
  const toPayload = useGraphStore((s) => s.toPayload);
  const bumpCatalogVersion = useGraphStore((s) => s.bumpCatalogVersion);
  const setGraphResources = useGraphStore((s) => s.setGraphResources);
  const applyAutoLayout = useGraphStore((s) => s.applyAutoLayout);

  // fitView after a layout — GraphActions renders inside the builder's
  // ReactFlowProvider (see App), so the canvas instance is available here.
  const { fitView } = useReactFlow();
  const handleAutoLayout = () => {
    applyAutoLayout();
    // Let React Flow commit the new positions before framing them.
    window.requestAnimationFrame(() => void fitView({ duration: 300 }));
  };

  // Load saved bindings once — the graph-level pickers read them from the store.
  const loadBindings = useBindingsStore((s) => s.load);
  const bindingsLoaded = useBindingsStore((s) => s.loaded);
  const refreshSchemas = useSchemaStore((s) => s.refresh);
  const [refreshingAll, setRefreshingAll] = useState(false);
  useEffect(() => {
    if (!bindingsLoaded) void loadBindings();
  }, [bindingsLoaded, loadBindings]);

  // Platform graph-level default bindings, fetched from the backend (single source
  // of truth: GRAPH_DEFAULT_BINDINGS). One generic picker is rendered per entry — no
  // per-kind UI hardcoding; adding a default kind in the backend surfaces it here.
  const [graphDefaults, setGraphDefaults] = useState<GraphDefaultBinding[]>([]);
  useEffect(() => {
    void listGraphDefaults().then(setGraphDefaults).catch(() => {});
  }, []);

  const [graphList, setGraphList] = useState<GraphListItem[]>([]);
  const [subgraphList, setSubgraphList] = useState<GraphListItem[]>([]);
  const [selectedToLoad, setSelectedToLoad] = useState<string>("");
  const [selectedSubToLoad, setSelectedSubToLoad] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);

  // Whether Save persists the canvas as a subgraph (reusable node) vs a runnable
  // graph. Follows the loaded kind so editing a loaded subgraph keeps the toggle on.
  const [saveAsSubgraph, setSaveAsSubgraph] = useState(loadedKind === "subgraph");
  useEffect(() => {
    setSaveAsSubgraph(loadedKind === "subgraph");
  }, [loadedKind]);

  const refreshLists = async () => {
    try {
      const [graphs, subs] = await Promise.all([listGraphs(), listSubgraphs()]);
      setGraphList(graphs);
      setSubgraphList(subs);
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  useEffect(() => {
    refreshLists();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The palette's subgraph items come from the catalog (fetched once at startup),
  // so refetch it after any subgraph change to keep the palette current.
  const refreshCatalog = async () => {
    try {
      await loadCatalog();
      bumpCatalogVersion();
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  // Refresh every source the builder reads: node catalog, schemas, saved bindings,
  // and the graph/subgraph lists. Each helper swallows its own errors (reporting via
  // setApiError / the store), so the whole fan-out never rejects — the finally always
  // clears the spinner.
  const refreshAll = async () => {
    setRefreshingAll(true);
    try {
      await Promise.all([refreshCatalog(), refreshSchemas(), loadBindings(), refreshLists()]);
    } finally {
      setRefreshingAll(false);
    }
  };

  function clientChecks(): string[] {
    const errs: string[] = [];
    if (nodes.length === 0) errs.push("Canvas is empty — add at least one node.");
    for (const e of edges) {
      if (!e.sourceHandle || !e.targetHandle) {
        errs.push(`Edge ${e.id} is missing a source slot or target port.`);
      }
    }
    if (!graphName.trim()) errs.push("Name is required.");
    return errs;
  }

  // True when the loaded entity matches the current save target → Save updates it
  // in place; otherwise Save creates a new graph/subgraph from the canvas.
  const targetKind: "graph" | "subgraph" = saveAsSubgraph ? "subgraph" : "graph";
  const canUpdate = loadedKind === targetKind && !!loadedGraphId;

  const handleSave = async () => {
    setApiError(null);
    const local = clientChecks();
    if (local.length) {
      setValidationErrors(local);
      setWarnings([]);
      return;
    }
    setSaving(true);
    try {
      const payload = toPayload();
      let res;
      if (targetKind === "subgraph") {
        res = canUpdate
          ? await updateSubgraph(loadedGraphId!, payload)
          : await createSubgraph(payload);
      } else {
        res = canUpdate
          ? await updateGraph(loadedGraphId!, payload)
          : await createGraph(payload);
      }
      if (!canUpdate) {
        // newly created — adopt the id + kind so subsequent saves update in place.
        // Must run BEFORE setValidationErrors: setLoadedGraph resets validationErrors
        // to [], so setting them after is what makes them survive (mirrors the load handlers).
        setLoadedGraph(res.id, res.name, nodes, edges, targetKind);
      }
      setValidationErrors(res.validation_errors ?? []);
      setWarnings(res.warnings ?? []);
      setDirty(false);
      if (targetKind === "subgraph") await refreshCatalog();
      await refreshLists();
    } catch (err) {
      const e = toApiError(err);
      setApiError(e.message);
      setValidationErrors(e.validation_errors ?? []);
      setWarnings([]);
    } finally {
      setSaving(false);
    }
  };

  const handleLoadGraph = async () => {
    if (!selectedToLoad) return;
    setApiError(null);
    setLoading(true);
    try {
      const g = await getGraph(selectedToLoad);
      const { nodes: rfNodes, edges: rfEdges } = deserializeGraph(g.nodes, g.edges);
      setLoadedGraph(g.id, g.name, rfNodes, rfEdges, "graph");
      setGraphResources(g.resources ?? {});   // reflect the saved graph store in the picker
      setValidationErrors(g.validation_errors ?? []);
      setWarnings(g.warnings ?? []);
    } catch (err) {
      const e = toApiError(err);
      // A 404 means the dropdown is a stale snapshot: the selected id no longer
      // exists on the backend (e.g. the graph's id changed after a db reset or a
      // delete+recreate). Re-list so the picker shows current ids, drop the dead
      // selection, and say so — rather than a bare "Graph not found".
      if (e.status === 404) {
        await refreshLists();
        setSelectedToLoad("");
        setApiError("That graph no longer exists — the list was out of date and has been refreshed. Pick it again.");
      } else {
        setApiError(e.message);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleLoadSubgraph = async () => {
    if (!selectedSubToLoad) return;
    setApiError(null);
    setLoading(true);
    try {
      const g = await getSubgraph(selectedSubToLoad);
      const { nodes: rfNodes, edges: rfEdges } = deserializeGraph(g.nodes, g.edges);
      setLoadedGraph(g.id, g.name, rfNodes, rfEdges, "subgraph");
      setValidationErrors(g.validation_errors ?? []);
      setWarnings(g.warnings ?? []);
    } catch (err) {
      const e = toApiError(err);
      // Same stale-snapshot fix as handleLoadGraph: a 404 means the picker's id is
      // gone on the backend, so re-list, clear the dead pick, and explain.
      if (e.status === 404) {
        await refreshLists();
        setSelectedSubToLoad("");
        setApiError("That subgraph no longer exists — the list was out of date and has been refreshed. Pick it again.");
      } else {
        setApiError(e.message);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteSubgraph = async () => {
    if (!selectedSubToLoad) return;
    setApiError(null);
    try {
      await deleteSubgraph(selectedSubToLoad);
      if (loadedKind === "subgraph" && loadedGraphId === selectedSubToLoad) clearGraph();
      setSelectedSubToLoad("");
      await refreshCatalog();
      await refreshLists();
    } catch (err) {
      setApiError(toApiError(err).message);
    }
  };

  return (
    <div className="actions">
      <div className="actions-head">
        <h3>Graph</h3>
        <button
          type="button"
          className={`secondary refresh-all${refreshingAll ? " spinning" : ""}`}
          onClick={refreshAll}
          disabled={refreshingAll}
          title="Refresh nodes, schemas, bindings, graphs & subgraphs"
        >
          <span className="refresh-icon">↻</span>
          {refreshingAll ? "Refreshing…" : "Refresh all"}
        </button>
      </div>

      <label className="field">
        <span>Name</span>
        <input
          type="text"
          value={graphName}
          placeholder={targetKind === "subgraph" ? "my-subgraph" : "my-graph"}
          onChange={(e) => setGraphName(e.target.value)}
        />
      </label>

      {/* One picker per platform graph-level default, fetched from the backend.
          No per-kind UI here — GraphBindingPicker + the kind registry do the rest. */}
      {graphDefaults.map((d) => (
        <GraphBindingPicker key={d.alias} alias={d.alias} kind={d.kind} />
      ))}

      <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
        <input
          type="checkbox"
          checked={saveAsSubgraph}
          onChange={(e) => setSaveAsSubgraph(e.target.checked)}
        />
        <span>Save as subgraph (reusable node)</span>
      </label>

      <div className="muted small">
        {canUpdate ? (
          <>Editing {targetKind} <code>{loadedGraphId}</code> — Save will update.</>
        ) : (
          <>Save will create a new {targetKind}.</>
        )}
      </div>

      {dirty && (
        <div className="unsaved-badge" role="status">
          ● Unsaved changes — Save to persist.
        </div>
      )}

      <div className="button-row">
        <button onClick={handleSave} disabled={saving}>
          {saving ? "Saving…" : canUpdate ? `Update ${targetKind}` : `Save ${targetKind}`}
        </button>
        <button
          className="secondary"
          onClick={() => {
            clearGraph();
            setSelectedToLoad("");
            setSelectedSubToLoad("");
          }}
        >
          New
        </button>
        <button
          className="secondary"
          onClick={handleAutoLayout}
          disabled={nodes.length === 0}
          title="Arrange nodes left-to-right (dagre)"
        >
          Auto-layout ↦
        </button>
      </div>

      <hr />

      <label className="field">
        <span>Load graph</span>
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
        <button onClick={handleLoadGraph} disabled={loading || !selectedToLoad}>
          {loading ? "Loading…" : "Load graph"}
        </button>
      </div>

      <label className="field">
        <span>Load subgraph</span>
        <select value={selectedSubToLoad} onChange={(e) => setSelectedSubToLoad(e.target.value)}>
          <option value="">— select a subgraph —</option>
          {subgraphList.map((g) => (
            <option key={g.id} value={g.id}>
              {g.name} ({g.id.slice(0, 8)}…)
            </option>
          ))}
        </select>
      </label>
      <div className="button-row">
        <button onClick={handleLoadSubgraph} disabled={loading || !selectedSubToLoad}>
          {loading ? "Loading…" : "Load subgraph"}
        </button>
        <button className="secondary" onClick={handleDeleteSubgraph} disabled={!selectedSubToLoad}>
          Delete subgraph
        </button>
      </div>
    </div>
  );
}
