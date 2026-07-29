#!/usr/bin/env python3
"""Measure the RAM and wall-time a workflow run costs the Temporal worker.

The engine executes nodes inside the `ai-pipeline-worker` container, NOT in this
process — so we drive the run over the HTTP API exactly like the frontend does
(POST /runs, poll status) and read the worker's cgroup-v2 memory counters around
each run.

Two modes:
  * --graph-id <id>   run an existing, ready-to-run graph N times (make worker-stats).
                      A file graph must already have its file uploaded to the node.
  * (no --graph-id)   build a demo file pipeline and upload --file first:
                      ft (v1_file_trigger, CSV) -> sink (v1_file_head_sink)

Method: one warm-up run loads the heavy one-time imports (pandas/pyarrow, ~230 MiB
that stay resident for the worker's whole life and are shared by every node), then
--runs measured runs report the *marginal* cost — the actual per-run file work:
  peak Δ = max worker `memory.current` during the run  minus  the pre-run baseline
  ms     = wall-clock from POST /runs to a terminal phase (includes Temporal
           scheduling latency, not just node compute)
The reported figure is the MEDIAN across the measured runs.

Code/user nodes run user code in a SEPARATE `sandbox-<uuid>` container (docker run
-m 256m on the host daemon), which has its own cgroup — so the worker delta alone
would read ~0 for them. We ALSO poll live sandbox containers: each tick sums the
worker with every co-resident sandbox's memory.current and keeps the MAX over the
run — the peak RAM actually resident at one instant (sequential nodes are NOT
double-counted). Each sandbox is hard-capped at 256 MiB.

Run on the HOST with the stack up (`make up`): the presigned PUT URL (upload mode)
targets localhost:9000, and we `docker exec` the worker for its cgroup counters.
"""
import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

WORKER = "ai-pipeline-worker"
SANDBOX_PREFIX = "sandbox-"          # run_sandbox names containers f"sandbox-{uuid}"
CUR = "/sys/fs/cgroup/memory.current"
PEAK = "/sys/fs/cgroup/memory.peak"
TERMINAL = {"completed", "failed", "cancelled", "terminated", "timed_out"}


# ── container memory (cgroup v2 via `docker exec`) ───────────────────────────
def cgroup_read(container: str, path: str) -> int:
    out = subprocess.check_output(["docker", "exec", container, "cat", path],
                                  text=True, stderr=subprocess.DEVNULL)
    return int(out.strip())


def worker_current(container: str) -> int:
    return cgroup_read(container, CUR)


def live_sandboxes(prefix: str) -> list[str]:
    out = subprocess.check_output(
        ["docker", "ps", "--filter", f"name={prefix}", "--format", "{{.Names}}"],
        text=True, stderr=subprocess.DEVNULL)
    return [n for n in out.split() if n]


def sandbox_current(container: str) -> int:
    """A sandbox's INSTANTANEOUS usage — for the max-simultaneous-footprint metric we
    need what's co-resident at the same tick, not each container's lifetime peak."""
    return cgroup_read(container, CUR)


# ── tiny stdlib HTTP client ──────────────────────────────────────────────────
def _req(method: str, url: str, *, data: bytes | None = None, headers: dict | None = None,
         timeout: int = 30) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def post_json(url: str, body: dict | None, timeout: int = 30) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"Content-Type": "application/json"} if data is not None else {}
    status, raw = _req("POST", url, data=data, headers=hdr, timeout=timeout)
    return status, (json.loads(raw) if raw else {})


def get_json(url: str, timeout: int = 30) -> tuple[int, dict]:
    status, raw = _req("GET", url, timeout=timeout)
    return status, (json.loads(raw) if raw else {})


def upload_file(base: str, graph_id: str, node_id: str, path: Path, content_type: str) -> dict:
    """presign -> PUT -> complete (mirrors tests/live.upload_file)."""
    data = path.read_bytes()
    st, pre = post_json(
        f"{base}/graphs/{graph_id}/nodes/{node_id}/files:presign",
        {"filename": path.name, "content_type": content_type, "size_bytes": len(data)},
    )
    assert st == 201, f"presign failed {st}: {pre}"
    st, put = _req("PUT", pre["upload_url"], data=data, headers={"Content-Type": content_type}, timeout=120)
    assert st in (200, 204), f"PUT to store failed {st}: {put[:200]!r}"
    st, done = post_json(
        f"{base}/graphs/{graph_id}/nodes/{node_id}/files/{pre['file_id']}:complete", None
    )
    assert st == 200, f"complete failed {st}: {done}"
    return done


def build_demo_graph(base: str, file: Path, column: str, head: int, content_type: str) -> str:
    st, graph = post_json(f"{base}/graphs/", {
        "name": f"ram_probe_{int(time.time())}",
        "nodes": {
            "ft":   {"id": "ft",   "type": "v1_file_trigger"},
            "sink": {"id": "sink", "type": "v1_file_head_sink",
                     "config": {"number": head, "name": column}},
        },
        "edges": [{"from_node_id": "ft", "from_slot": "default",
                   "to_node_id": "sink", "to_port": "default"}],
    })
    assert st == 201, f"create graph failed {st}: {graph}"
    gid = graph["id"]
    upload_file(base, gid, "ft", file, content_type)
    print(f"built demo graph {gid}, uploaded {file.name} ({file.stat().st_size} B)")
    return gid


# ── background sampler ───────────────────────────────────────────────────────
class Sampler(threading.Thread):
    """Each tick, sums the worker's memory.current with every live sandbox-*
    container's memory.current and keeps the MAX of that sum — the peak amount of
    RAM actually co-resident at one instant (concurrency-aware; sequential nodes are
    not double-counted). Also records the worker/sandbox split at that peak instant."""
    def __init__(self, worker: str, prefix: str, interval: float):
        super().__init__(daemon=True)
        self.worker, self.prefix, self.interval = worker, prefix, interval
        self.peak_combined = 0        # max_t( worker(t) + Σ sandbox(t) )
        self.peak_worker = 0          # worker portion at that instant
        self.peak_sandbox = 0         # Σ sandbox portion at that instant
        self.peak_count = 0           # sandboxes alive at that instant
        self.max_count = 0            # most sandboxes seen alive at once, over the run
        self._stop = threading.Event()

    def run(self):
        while not self._stop.is_set():
            try:
                w = worker_current(self.worker)
            except Exception:
                self._stop.wait(self.interval)
                continue
            s = k = 0
            for name in live_sandboxes(self.prefix):
                try:
                    s += sandbox_current(name)
                    k += 1
                except Exception:
                    pass              # container died between ps and read
            self.max_count = max(self.max_count, k)
            if w + s > self.peak_combined:
                self.peak_combined, self.peak_worker, self.peak_sandbox, self.peak_count = w + s, w, s, k
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()
        self.join(timeout=2)


def run_once(base: str, graph_id: str, worker: str, prefix: str,
             interval: float, timeout: int) -> tuple[int, int, int, int, float, str]:
    """One run. Returns (worker_delta, sandbox_at_peak, count_at_peak, max_count, elapsed_ms, phase).
    worker_delta + sandbox_at_peak == total marginal footprint at the peak instant."""
    time.sleep(0.3)                       # let the worker settle before baseline
    baseline = worker_current(worker)
    sampler = Sampler(worker, prefix, interval)
    sampler.start()
    t0 = time.perf_counter()
    st, run = post_json(f"{base}/runs/?graph_id={graph_id}", None)
    if st != 201:
        sampler.stop()
        raise SystemExit(f"start run failed {st}: {run}\n"
                         "(a file graph must have its file uploaded before it can run)")
    wf_id = run["workflow_id"]
    phase = "?"
    deadline = time.time() + timeout
    while time.time() < deadline:
        st, status = get_json(f"{base}/runs/{wf_id}/status")
        if st == 200 and (status.get("phase") in TERMINAL or "COMPLETED" in status.get("message", "")):
            phase = status.get("phase", "completed")
            break
        time.sleep(0.02)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    sampler.stop()
    # decompose the peak instant: worker growth over baseline + the co-resident sandboxes
    worker_delta = max(0, sampler.peak_worker - baseline)
    return worker_delta, sampler.peak_sandbox, sampler.peak_count, sampler.max_count, elapsed_ms, phase


def mb(n: float) -> str:
    return f"{n / 1_048_576:.1f} MiB"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--graph-id", help="run an existing ready-to-run graph (skip build/upload)")
    ap.add_argument("--runs", type=int, default=3, help="measured runs (after 1 warm-up)")
    ap.add_argument("--file", type=Path, default=Path("tests/test-files/tfile1.csv"),
                    help="[build mode] CSV to feed the file trigger")
    ap.add_argument("--column", default="number", help="[build mode] head-sink column")
    ap.add_argument("--head", type=int, default=5, help="[build mode] rows the head sink prints")
    ap.add_argument("--content-type", default="text/csv")
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--worker", default=WORKER, help="worker container name")
    ap.add_argument("--interval", type=float, default=0.05, help="memory sampling interval (s)")
    ap.add_argument("--timeout", type=int, default=120, help="per-run poll timeout (s)")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")

    if args.graph_id:
        graph_id = args.graph_id
        print(f"using graph {graph_id}")
    else:
        if not args.file.exists():
            print(f"file not found: {args.file}", file=sys.stderr)
            return 2
        graph_id = build_demo_graph(base, args.file, args.column, args.head, args.content_type)

    # warm-up: loads one-time imports so measured runs reflect real work only
    *_, warm_ms, warm_phase = run_once(base, graph_id, args.worker, SANDBOX_PREFIX, args.interval, args.timeout)
    print(f"warm-up:  {warm_phase:9s}  {warm_ms:7.0f} ms   (cold imports — not counted below)")

    hdr = f"{'':9s}  {'worker Δ':>11}  {'sandbox':>13}  {'total':>11}  {'ms':>7}"
    print(hdr)
    totals, times, any_sandbox, peak_conc = [], [], False, 0
    for i in range(1, args.runs + 1):
        wdelta, sbox, sbox_k, sbox_max, ms, phase = run_once(
            base, graph_id, args.worker, SANDBOX_PREFIX, args.interval, args.timeout)
        total = wdelta + sbox
        totals.append(total)
        times.append(ms)
        any_sandbox = any_sandbox or sbox_max > 0
        peak_conc = max(peak_conc, sbox_max)
        sbox_str = f"{mb(sbox)} (×{sbox_k})" if sbox_k else "—"
        print(f"run {i}:    {phase:9s}  {mb(wdelta):>11}  {sbox_str:>13}  {mb(total):>11}  {ms:7.0f}")

    print("─" * len(hdr))
    print(f"peak simultaneous RAM (median):  {mb(statistics.median(totals))}"
          f"   ·   {statistics.median(times):.0f} ms")
    print("─" * len(hdr))
    if not any_sandbox:
        print("note: no sandbox containers seen — this run has no code/user nodes (worker Δ is the whole story).")
    else:
        print(f"note: total = worker + co-resident sandboxes at their peak INSTANT (max simultaneous "
              f"footprint, not a sum of separate peaks). Most sandboxes alive at once: {peak_conc}. "
              "Each sandbox is capped at 256 MiB.")
    if args.graph_id is None and args.file.stat().st_size < 1_000_000:
        print("note: small input — RAM figures are mostly noise. Use a large CSV.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
