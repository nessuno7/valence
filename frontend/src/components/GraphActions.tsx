import { useEffect, useState } from "react";
import {
  createGraph,
  createSubgraph,
  deleteSubgraph,
  getGraph,
  getSubgraph,
  listGraphs,
  listSubgraphs,
  toApiError,
  updateGraph,
  updateSubgraph,
} from "../api/client";
import type { GraphListItem } from "../api/types";
import { loadCatalog } from "../nodes/catalog";
import { deserializeGraph, useGraphStore } from "../store/useGraphStore";
import { useBindingsStore } from "../store/useBindingsStore";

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
  const graphResources = useGraphStore((s) => s.graphResources);
  const setGraphStore = useGraphStore((s) => s.setGraphStore);
  const setGraphResources = useGraphStore((s) => s.setGraphResources);

  // Saved s3 credentials, for the graph-store picker. Load once on mount.
  const loadBindings = useBindingsStore((s) => s.load);
  const bindingsLoaded = useBindingsStore((s) => s.loaded);
  const connections = useBindingsStore((s) => s.connections);
  const s3Bindings = connections.filter((c) => c.kind === "s3"); // derive in render (stable selector)
  const selectedStore = graphResources.store?.id
    ? s3Bindings.find((b) => b.id === graphResources.store!.id)
    : undefined;
  useEffect(() => {
    if (!bindingsLoaded) void loadBindings();
  }, [bindingsLoaded, loadBindings]);

  const [graphList, setGraphList] = useState<GraphListItem[]>([]);
  const [subgraphList, setSubgraphList] = useState<GraphListItem[]>([]);
  const [selectedToLoad, setSelectedToLoad] = useState<string>("");
  const [selectedSubToLoad, setSelectedSubToLoad] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(false);
  // Graph-store binding picker open/closed (mirrors the node binding-slot popover).
  const [storeOpen, setStoreOpen] = useState(false);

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
      setApiError(toApiError(err).message);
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
      setApiError(toApiError(err).message);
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
      <h3 style={{ marginTop: 0 }}>Graph</h3>

      <label className="field">
        <span>Name</span>
        <input
          type="text"
          value={graphName}
          placeholder={targetKind === "subgraph" ? "my-subgraph" : "my-graph"}
          onChange={(e) => setGraphName(e.target.value)}
        />
      </label>

      <div className="field">
        <span>Object store (whole graph)</span>
        {/* Same chip + popover picklist as a node's binding slot (BindingSlots),
            with the platform default as the first item in the list. */}
        <div className="pn-slot" style={{ alignSelf: "flex-start" }}>
          <button
            type="button"
            className="pn-slot-tag"
            title="Choose the object store for the whole graph"
            onClick={() => setStoreOpen((o) => !o)}
          >
            <span className="pn-slot-kind">s3</span>
            <span className="pn-slot-alias">
              {selectedStore ? selectedStore.name : "Default (platform storage)"}
            </span>
          </button>
          {storeOpen && (
            <div className="pn-slot-pop" onClick={(e) => e.stopPropagation()}>
              <div className="pn-slot-pop-head">
                <strong>store</strong>
              </div>
              <ul className="pn-slot-picklist">
                <li>
                  <button
                    type="button"
                    className="pn-slot-pick"
                    onClick={() => {
                      setGraphStore(null);
                      setStoreOpen(false);
                    }}
                  >
                    Default (platform storage)
                    {!selectedStore && <span className="pn-slot-pick-meta"> · current</span>}
                  </button>
                </li>
                {s3Bindings.map((b) => (
                  <li key={b.id}>
                    <button
                      type="button"
                      className="pn-slot-pick"
                      onClick={() => {
                        setGraphStore(b.id);
                        setStoreOpen(false);
                      }}
                    >
                      {b.name}{" "}
                      <span className="pn-slot-pick-meta">
                        {b.kind === "s3" ? b.bucket : ""}
                        {selectedStore?.id === b.id ? " · current" : ""}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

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
        <button className="secondary" onClick={refreshLists}>
          Refresh
        </button>
      </div>
    </div>
  );
}
