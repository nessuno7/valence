"""Runs INSIDE the sandbox container as /sandbox/code/runner.py.

Not imported by the app — copied in by _sandbox.run_sandbox and executed by the
container's python. Only deps: pandas (+ pyarrow) and stdlib, both present in the
sandbox image.

Symmetry with the host:
  input  markers {"__feather__": name} -> DataFrames   (rehydrate)
  result DataFrames -> feather files + markers          (dehydrate)
So user code only ever sees/returns DataFrames; it never touches paths or feather.
"""
import json
import traceback
from pathlib import Path
from uuid import uuid4

import pandas as pd

INPUT = Path("/sandbox/input")
OUTPUT = Path("/sandbox/output")


def rehydrate(v):
    """Input markers -> DataFrames (mirror of the host's collect_and_swap)."""
    if isinstance(v, dict):
        if v.keys() == {"__feather__"}:
            return pd.read_feather(INPUT / v["__feather__"])
        return {k: rehydrate(x) for k, x in v.items()}
    if isinstance(v, list):
        return [rehydrate(x) for x in v]
    return v


def dehydrate(v):
    """DataFrames in the result -> feather files in /sandbox/output + markers, so
    the host can pick them up and turn them back into FileRefs. Everything else
    must already be JSON-safe (that's the user's contract)."""
    if isinstance(v, pd.DataFrame):
        name = f"{uuid4().hex}.feather"
        v.to_feather(OUTPUT / name)
        return {"__feather__": name}
    if isinstance(v, dict):
        return {k: dehydrate(x) for k, x in v.items()}
    if isinstance(v, list):
        return [dehydrate(x) for x in v]
    return v


def main():
    raw = json.loads((INPUT / "input.json").read_text())
    inputs = rehydrate(raw["inputs"])
    configs = raw["configs"]

    import solution  # /sandbox/code is sys.path[0], so this finds solution.py
    # Ports unpack to named params: def run(default, configs). Port names must be
    # valid identifiers (enforce at node creation) or **inputs raises TypeError.
    # run_count is in the payload only for loop nodes; pass it only then, so a
    # non-loop `run(default, configs)` doesn't get an unexpected `run_count` kwarg.
    kwargs = {"configs": configs}
    if "run_count" in raw:
        kwargs["run_count"] = raw["run_count"]
    result = solution.run(**inputs, **kwargs)

    out = {"status": "ok", "result": dehydrate(result), "error": None}
    (OUTPUT / "result.json").write_text(json.dumps(out))


if __name__ == "__main__":
    # One catch-all: any failure (bad user code, non-serializable result, unreadable
    # feather) becomes a structured error the host reads back — never a silent crash.
    try:
        main()
    except Exception:
        (OUTPUT / "result.json").write_text(
            json.dumps({"status": "error", "result": None, "error": traceback.format_exc()})
        )
