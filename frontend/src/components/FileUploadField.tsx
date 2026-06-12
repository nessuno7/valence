import { useEffect, useRef, useState } from "react";
import { useGraphStore } from "../store/useGraphStore";
import {
  completeUpload,
  getCurrentFile,
  presignUpload,
  putFileToStorage,
  toApiError,
} from "../api/client";
import type { FileRef } from "../api/types";

type Status = "idle" | "uploading" | "error";

// Replaces the config form on file-input nodes. Runs the presign → PUT → complete
// flow, and shows the node's currently-attached file (fetched from the backend,
// since the FileRef lives server-side, not in node config).
export default function FileUploadField({
  nodeId,
  supportedFormats,
}: {
  nodeId: string;
  supportedFormats: string[];
}) {
  const graphId = useGraphStore((s) => s.loadedGraphId);
  const dirty = useGraphStore((s) => s.dirty);

  const [selected, setSelected] = useState<File | null>(null);
  const [current, setCurrent] = useState<FileRef | null>(null);
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Upload needs the node to exist server-side. A new graph (no id) or unsaved
  // edits (this node may not be persisted yet) → block with a hint.
  const canUpload = graphId !== null && !dirty;

  // Show whatever file is currently attached to this node, refreshed whenever we
  // have a saved graph (e.g. after a page reload).
  useEffect(() => {
    if (graphId === null) {
      setCurrent(null);
      return;
    }
    let cancelled = false;
    getCurrentFile(graphId, nodeId)
      .then((f) => { if (!cancelled) setCurrent(f); })
      .catch(() => { if (!cancelled) setCurrent(null); });
    return () => { cancelled = true; };
  }, [graphId, nodeId]);

  async function handleUpload() {
    if (!selected || graphId === null) return;
    setStatus("uploading");
    setError(null);
    // Same content type to presign and to the PUT — it's baked into the signature.
    const contentType = selected.type || "application/octet-stream";
    try {
      const presign = await presignUpload(graphId, nodeId, {
        filename: selected.name,
        content_type: contentType,
        size_bytes: selected.size,
      });
      await putFileToStorage(presign.upload_url, selected, contentType);
      const fileRef = await completeUpload(graphId, nodeId, presign.file_id);
      setCurrent(fileRef);
      setSelected(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      setStatus("idle");
    } catch (err) {
      setError(toApiError(err).message);
      setStatus("error");
    }
  }

  return (
    <div className="file-upload">
      <div className="ports-title">File input</div>

      {current ? (
        <p className="small">
          Uploaded: <code>{current.filename}</code>{" "}
          <span className="muted">({current.size_bytes} bytes)</span>
        </p>
      ) : (
        <p className="muted small">No file uploaded yet.</p>
      )}

      {!canUpload ? (
        <p className="muted small">
          {graphId === null
            ? "Save the graph before uploading a file."
            : "Save your changes before uploading a file."}
        </p>
      ) : (
        <>
          <label className="field">
            <span>
              Choose a file{" "}
              {supportedFormats.length > 0 && (
                <em className="muted small">({supportedFormats.join(", ")})</em>
              )}
            </span>
            <input
              ref={fileInputRef}
              type="file"
              accept={supportedFormats.join(",") || undefined}
              onChange={(e) => {
                setSelected(e.target.files?.[0] ?? null);
                setError(null);
              }}
            />
          </label>
          <button type="button" disabled={!selected || status === "uploading"} onClick={handleUpload}>
            {status === "uploading" ? "Uploading…" : "Upload"}
          </button>
        </>
      )}

      {error && <p className="small" style={{ color: "#c53030" }}>{error}</p>}
    </div>
  );
}
