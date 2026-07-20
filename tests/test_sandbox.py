"""Exercises the code sandbox BY ITSELF — `_sandbox.run_sandbox` + `runner_template`,
with no node/DB/S3 stack around it, but through the REAL execution path.

This must run INSIDE the worker container (`make test-sandbox`), because that is the
only place the sandbox actually works: the worker reaches the HOST docker daemon over
the bind-mounted docker.sock, and the job dir only resolves because it lives under
SANDBOX_JOBS_DIR, which compose bind-mounts at the SAME absolute path on host and
worker. So — exactly like `base.user_node_helper` — we create the job under
SANDBOX_JOBS_DIR (NOT pytest's tmp_path, which is container-local and invisible to the
host daemon) and own its lifecycle (finally: rmtree).

Three layers, matching how a user builds up trust in it:

  1. simple code, no inputs   → a `def run(configs)` that just returns a dict
  2. inputs from the outside  → port values + configs arrive as named params
  3. file inputs              → {"__feather__": name} markers rehydrate to DataFrames
                                (and a returned DataFrame dehydrates back to a marker)

Skips anywhere the sandbox can't run (no docker CLI / image — e.g. the plain `app`
container or a bare host without the image). Feather round-trips need pandas/pyarrow,
already in the sandbox image and requirements.txt.
"""
import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest

from app.workflow_engine.dev.nodes.other_functions._sandbox import (
    RUNNER_TEMPLATE,
    SANDBOX_IMAGE,
    run_sandbox,
)

pytestmark = pytest.mark.skipif(
    shutil.which("docker") is None
    or subprocess.run(
        ["docker", "image", "inspect", SANDBOX_IMAGE],
        capture_output=True,
    ).returncode != 0,
    reason=f"sandbox unavailable here (no docker CLI or {SANDBOX_IMAGE} image) — "
           f"run `make test-sandbox` to run this inside the worker container",
)

# Same root the node uses (base.user_node_helper). Under compose this is the shared
# host↔worker bind mount so `docker run -v <job>` resolves on the host daemon; on a
# bare host it's /tmp and the daemon is local anyway.
JOBS_ROOT = Path(os.environ.get("SANDBOX_JOBS_DIR", "/tmp"))


def _run(user_code: str, *, inputs=None, configs=None, feathers=None):
    """Lay out a sandbox job under SANDBOX_JOBS_DIR exactly as the node helper does,
    run it through `run_sandbox`, and return (parsed result dict, {name: DataFrame} for
    every feather written to output/) — then tear the job dir down (we own its
    lifecycle, mirroring user_node_helper's finally).

        input/   input.json + any <name>.feather   (mounted ro at /sandbox/input)
        code/    solution.py + runner.py            (mounted ro at /sandbox/code)
        output/  empty                              (mounted rw at /sandbox/output)
    """
    job = JOBS_ROOT / uuid4().hex
    in_dir, out_dir, code_dir = job / "input", job / "output", job / "code"
    try:
        for d in (in_dir, out_dir, code_dir):
            d.mkdir(parents=True)

        for name, df in (feathers or {}).items():
            df.to_feather(in_dir / name)
        (in_dir / "input.json").write_text(json.dumps({"inputs": inputs or {}, "configs": configs or {}}))

        (code_dir / "solution.py").write_text(user_code)
        shutil.copy(RUNNER_TEMPLATE, code_dir / "runner.py")

        result = asyncio.run(run_sandbox(in_dir, out_dir, code_dir))
        # Load any output feathers BEFORE the rmtree, so callers can assert on the
        # dehydrated DataFrames after the job dir is gone.
        out_feathers = {p.name: pd.read_feather(p) for p in out_dir.glob("*.feather")}
        return result, out_feathers
    finally:
        shutil.rmtree(job, ignore_errors=True)


# 1 ── simplest possible: no inputs, just return a dict ────────────────────────
def test_simple_code_no_inputs():
    res, _ = _run("def run(configs):\n    return {'answer': 42}\n")
    assert res == {"status": "ok", "result": {"answer": 42}, "error": None}


# 2 ── inputs from the outside: ports + configs arrive as named params ─────────
def test_inputs_from_outside():
    code = "def run(a, b, configs):\n    return {'sum': a['x'] + b['y'] + configs['bonus']}\n"
    res, _ = _run(code, inputs={"a": {"x": 5}, "b": {"y": 7}}, configs={"bonus": 100})
    assert res["status"] == "ok", res["error"]
    assert res["result"] == {"sum": 112}


# 3 ── file inputs: a feather marker rehydrates to a DataFrame in user code ────
def test_file_input_arrives_as_dataframe():
    df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})
    code = (
        "def run(table, configs):\n"
        "    return {'rows': int(len(table)), 'cols': list(table.columns), 'sum_a': int(table['a'].sum())}\n"
    )
    res, _ = _run(
        code,
        inputs={"table": {"__feather__": "data.feather"}},
        feathers={"data.feather": df},
    )
    assert res["status"] == "ok", res["error"]
    assert res["result"] == {"rows": 3, "cols": ["a", "b"], "sum_a": 6}


# 3b ── symmetric output side: a returned DataFrame dehydrates to a marker + a
#        real feather the host can read back.
def test_dataframe_output_becomes_feather():
    df = pd.DataFrame({"n": [1, 2]})
    code = "def run(table, configs):\n    return {'doubled': table * 2}\n"
    res, out_feathers = _run(
        code,
        inputs={"table": {"__feather__": "in.feather"}},
        feathers={"in.feather": df},
    )
    assert res["status"] == "ok", res["error"]
    marker = res["result"]["doubled"]
    assert marker.keys() == {"__feather__"}
    out_df = out_feathers[marker["__feather__"]]
    assert out_df["n"].tolist() == [2, 4]


# 4 ── nothing passes silently: a user-code crash comes back structured, not raised.
def test_user_error_reported_structurally():
    res, _ = _run("def run(configs):\n    return 1 / 0\n")
    assert res["status"] == "error"
    assert res["result"] is None
    assert "ZeroDivisionError" in res["error"]
