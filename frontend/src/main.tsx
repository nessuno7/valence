import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { loadCatalog } from "./nodes/catalog";
import "./styles.css";

const root = ReactDOM.createRoot(document.getElementById("root")!);

// Fetch the node palette from the backend before rendering — the palette,
// canvas nodes and config form all read from the loaded catalog.
loadCatalog()
  .then(() => {
    root.render(
      <React.StrictMode>
        <App />
      </React.StrictMode>,
    );
  })
  .catch((err) => {
    root.render(
      <div style={{ padding: 24, fontFamily: "system-ui", color: "#c53030" }}>
        <h2>Couldn't load node catalog</h2>
        <p>The backend's <code>/node-types</code> endpoint is unreachable. Is the API running?</p>
        <pre style={{ whiteSpace: "pre-wrap", color: "#6b7280" }}>{String(err)}</pre>
      </div>,
    );
  });
