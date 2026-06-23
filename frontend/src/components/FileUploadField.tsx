import { useEffect, useRef, useState } from "react";
import { useGraphStore } from "../store/useGraphStore";
import {
  completeFolderUpload,
  completeUpload,
  getCurrentFile,
  getCurrentFolder,
  presignFolderUpload,
  presignUpload,
  putFileToStorage,
  toApiError,
} from "../api/client";
import type { FileRef, FolderRef } from "../api/types";

type Status = "idle" | "uploading" | "error";

function isFolderRef(v: FileRef | FolderRef | null): v is FolderRef {
  return v !== null && "files" in v;
}

// Replaces the config form on file/folder-input nodes. Runs the presign → PUT →
// complete flow, and shows the node's currently-attached upload (fetched from the
// backend, since the FileRef/FolderRef lives server-side, not in node config).
// For folder nodes (isFolder) the picker selects a whole directory and each file
// is uploaded under its path RELATIVE to that directory (webkitRelativePath).
export default function FileUploadField({
  nodeId,
  supportedFormats,
  isFolder = false,
}: {
  nodeId: string;
  supportedFormats: string[];
  isFolder?: boolean;
}) {
  const graphId = useGraphStore((s) => s.loadedGraphId);
  const dirty = useGraphStore((s) => s.dirty);

  const [selected, setSelected] = useState<File[]>([]);
  const [current, setCurrent] = useState<FileRef | FolderRef | null>(null);
  const [status, setStatus] = useState<Status>("idle");
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Upload needs the node to exist server-side. A new graph (no id) or unsaved
  // edits (this node may not be persisted yet) → block with a hint.
  const canUpload = graphId !== null && !dirty;
  const noun = isFolder ? "folder" : "file";

  // A directory picker can't be expressed via JSX types, so toggle the attributes
  // imperatively. `webkitdirectory` makes the browser hand us every file in the
  // chosen folder, each carrying its `webkitRelativePath`.
  useEffect(() => {
    const el = fileInputRef.current;
    if (!el) return;
    if (isFolder) {
      el.setAttribute("webkitdirectory", "");
      el.setAttribute("directory", "");
    } else {
      el.removeAttribute("webkitdirectory");
      el.removeAttribute("directory");
    }
  }, [isFolder]);

  // Show whatever is currently attached to this node, refreshed whenever we have
  // a saved graph (e.g. after a page reload).
  useEffect(() => {
    if (graphId === null) {
      setCurrent(null);
      return;
    }
    let cancelled = false;
    const fetchCurrent = isFolder ? getCurrentFolder : getCurrentFile;
    fetchCurrent(graphId, nodeId)
      .then((f) => { if (!cancelled) setCurrent(f); })
      .catch(() => { if (!cancelled) setCurrent(null); });
    return () => { cancelled = true; };
  }, [graphId, nodeId, isFolder]);

  async function handleUpload() {
    if (selected.length === 0 || graphId === null) return;
    setStatus("uploading");
    setError(null);
    try {
      if (isFolder) {
        // filename = the file's path RELATIVE to the picked folder, so the backend
        // keeps the directory layout under the batch. Same content type to presign
        // and PUT — it's baked into the signature.
        const metas = selected.map((f) => ({
          filename: f.webkitRelativePath || f.name,
          content_type: f.type || "application/octet-stream",
          size_bytes: f.size,
        }));
        const presign = await presignFolderUpload(graphId, nodeId, metas);
        // files_responses[i] pairs with metas[i] / selected[i] (backend preserves order).
        await Promise.all(
          presign.files_responses.map((resp, i) =>
            putFileToStorage(resp.upload_url, selected[i], metas[i].content_type),
          ),
        );
        const folder = await completeFolderUpload(graphId, nodeId, presign.batch_id);
        setCurrent(folder);
      } else {
        const file = selected[0];
        const contentType = file.type || "application/octet-stream";
        const presign = await presignUpload(graphId, nodeId, {
          filename: file.name,
          content_type: contentType,
          size_bytes: file.size,
        });
        await putFileToStorage(presign.upload_url, file, contentType);
        const fileRef = await completeUpload(graphId, nodeId, presign.file_id);
        setCurrent(fileRef);
      }
      setSelected([]);
      if (fileInputRef.current) fileInputRef.current.value = "";
      setStatus("idle");
    } catch (err) {
      setError(toApiError(err).message);
      setStatus("error");
    }
  }

  return (
    <div className="file-upload">
      <div className="ports-title">{isFolder ? "Folder input" : "File input"}</div>

      {current ? (
        isFolderRef(current) ? (
          <p className="small">
            Uploaded folder: <code>{current.files.length} file(s)</code>{" "}
            <span className="muted">
              ({current.files.reduce((n, f) => n + f.size_bytes, 0)} bytes)
            </span>
          </p>
        ) : (
          <p className="small">
            Uploaded: <code>{current.filename}</code>{" "}
            <span className="muted">({current.size_bytes} bytes)</span>
          </p>
        )
      ) : (
        <p className="muted small">No {noun} uploaded yet.</p>
      )}

      {!canUpload ? (
        <p className="muted small">
          {graphId === null
            ? `Save the graph before uploading a ${noun}.`
            : `Save your changes before uploading a ${noun}.`}
        </p>
      ) : (
        <>
          <label className="field">
            <span>
              {isFolder ? "Choose a folder" : "Choose a file"}{" "}
              {supportedFormats.length > 0 && (
                <em className="muted small">({supportedFormats.join(", ")})</em>
              )}
            </span>
            <input
              ref={fileInputRef}
              type="file"
              accept={supportedFormats.join(",") || undefined}
              onChange={(e) => {
                setSelected(Array.from(e.target.files ?? []));
                setError(null);
              }}
            />
          </label>
          {isFolder && selected.length > 0 && (
            <p className="muted small">{selected.length} file(s) selected</p>
          )}
          <button type="button" disabled={selected.length === 0 || status === "uploading"} onClick={handleUpload}>
            {status === "uploading" ? "Uploading…" : "Upload"}
          </button>
        </>
      )}

      {error && <p className="small" style={{ color: "#c53030" }}>{error}</p>}
    </div>
  );
}
