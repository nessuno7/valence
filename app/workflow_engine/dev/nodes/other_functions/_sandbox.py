"""Docker-backed sandbox runner for user-submitted node code.

Pure orchestration: takes already-JSON-safe `inputs`/`configs` (FileRefs already
swapped for {"__feather__": name} markers) plus the feather bytes for those
markers, drops everything into a scratch dir, runs the code in a locked-down
container, and returns the parsed result.json.

No S3/DB/pandas here — the node prepares the feather bytes (via _tabular.load_dataframe
+ df.to_feather) and passes them in, so this module stays light and unit-testable.
Heavy work happens in the container; the host side is stdlib + asyncio only.
"""
# TODO(frontend): surface these as help/rules next to the Monaco editor so the
# user knows the contract before running:
#   - Define one top-level function named exactly `run`.
#   - Signature is always `def run(configs=None, **ports): ...` — your input
#     ports arrive as keyword args by port name, in `ports`.
#     (port names must be valid Python identifiers — enforce at node creation).
#   - Read inputs through those params following your input schema, e.g.
#       ports["default"]["money"]["cents"]; list/collection fields live under ["items"].
#   - File inputs arrive already loaded as pandas DataFrames at their field position.
#   - Return a dict matching the output schema. For a file output, just return a
#     DataFrame — it's saved and turned into a file automatically.
#   - You may define any classes, helpers, constants, imports at top level.
#   - NO extra imports: only what's in the sandbox image (pandas, pyarrow, stdlib).
#     No network / no pip at run time.
#   - Errors are reported back structurally — nothing passes silently.
#   - (Output scaffold) seed the output shape via output_skeleton() so the user
#     populates a structure instead of building it from scratch. Inject it into a
#     dedicated UI panel/form (not the Monaco editor) so the expected output shape
#     is shown as structured fields alongside the code, not as editable text.
import os
import json
import asyncio
from uuid import uuid4
from pathlib import Path

# Pre-built image with python:3.11-slim + pandas + pyarrow (see Dockerfile).
# .strip(): the env value can carry trailing whitespace (e.g. a Make var with spaces
# before an inline comment), and `docker run <img>` rejects it as "invalid reference
# format" — so normalise it here rather than trusting every caller to keep it clean.
SANDBOX_IMAGE = os.environ.get("SANDBOX_IMAGE", "sandbox-runner:latest").strip()
# The node copies this into its code dir before calling run_sandbox — colocated
# here so the path resolves regardless of which module does the copy.
RUNNER_TEMPLATE = Path(__file__).parent / "runner_template.py"
TIMEOUT_S = 10


class SandboxError(Exception):
    """Infrastructure failure — the container never produced a usable result
    (timeout, OOM, missing image, no result.json). Distinct from a *user-code*
    error, which comes back as {"status": "error", ...} in the returned dict."""


async def run_sandbox(in_dir: Path, out_dir: Path, code_dir: Path) -> dict:
    """Run an already-prepared sandbox job and return the parsed result.json dict.

    The caller (the node's execute) creates the dirs and populates them BEFORE
    calling — so no user bytes are ever held in memory here:
        in_dir/   input.json + any data_*.feather   -> mounted ro at /sandbox/input
        code_dir/ solution.py + runner.py            -> mounted ro at /sandbox/code
        out_dir/  empty                              -> mounted rw at /sandbox/output
    The caller also owns the job dir's lifecycle (its own finally: rmtree).

    Raises SandboxError on infrastructure failure; returns the runner's
    {status, result, error} dict otherwise (status may be "error" for user bugs).
    """
    name = f"sandbox-{uuid4().hex}"   # container name only; dirs are the caller's

    proc = await asyncio.create_subprocess_exec(
        "docker", "run", "--rm", "--name", name,
        "--network", "none",            # no egress
        "-m", "256m", "--memory-swap", "256m",   # swap==mem or the cap is meaningless
        "--cpus", "0.5",
        "--pids-limit", "128",          # accidental fork-bomb guard
        f"--user={os.getuid()}:{os.getgid()}",   # output files owned by us, not root
        "-v", f"{in_dir}:/sandbox/input:ro",
        "-v", f"{out_dir}:/sandbox/output:rw",
        "-v", f"{code_dir}:/sandbox/code:ro",
        SANDBOX_IMAGE, "python", "/sandbox/code/runner.py",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=TIMEOUT_S)
    except asyncio.TimeoutError:
        # Killing `docker run` doesn't stop the container — reap it by name,
        # then drain the client so the process is fully awaited.
        await (await asyncio.create_subprocess_exec("docker", "kill", name)).wait()
        await proc.wait()
        raise SandboxError(f"sandbox timed out after {TIMEOUT_S}s")
    except asyncio.CancelledError:
        # Heartbeating activities receive real cancellation (force pause) — reap
        # the container the same way, or `docker run --rm` never fires.
        await (await asyncio.create_subprocess_exec("docker", "kill", name)).wait()
        await proc.wait()
        raise

    result_path = out_dir / "result.json"
    if not result_path.exists():
        # OOM-kill, segfault, missing image, or the runner crashed before writing.
        err = stderr.decode(errors="replace").strip() or f"exit code {proc.returncode}"
        raise SandboxError(f"sandbox produced no result: {err}")

    return json.loads(result_path.read_text())
