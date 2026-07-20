import { loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor";
import editorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";

// Self-host Monaco from the npm bundle instead of the default CDN: works offline
// and doesn't rely on an external script load. Python highlighting ships in
// monaco's basic-languages and needs only the generic editor worker — the
// language-service workers (ts/json/css/html) aren't used here.
self.MonacoEnvironment = { getWorker: () => new editorWorker() };
loader.config({ monaco });

export { monaco };
