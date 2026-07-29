from pydantic import BaseModel
from abc import ABC, abstractmethod
from uuid import uuid4
from ...core.contract import NodeContract
from ...core.binding import ResourceRef
from ...bindings.registry import resolve_binding
from .other_functions._tabular import load_dataframe
from .other_functions._sandbox import run_sandbox, RUNNER_TEMPLATE
import shutil
import json
import os
import inspect
import traceback
from pathlib import Path
import asyncio
from ..file_schemas import FileRef

class BaseNode(ABC):
    contract: NodeContract

    # ── UI catalog metadata (surfaced as JSON via GET /node-types) ──
    # The frontend palette is built from these — no hand-maintained mirror.
    # `category` is normally set once on the Base*Node; concrete nodes set the
    # rest. Defaults keep introspection safe for nodes that omit them.
    category: str = "other"            # palette grouping (e.g. "trigger")
    color: str | None = None           # palette/border color; None ⇒ frontend default
    label: str = ""                    # human title; falls back to type string
    description: str = ""              # one-line summary
    config_labels: dict[str, str] = {} # config field name -> nicer label

    # Named binding slots this node consumes: alias -> kind (e.g. {"sales": "db"}).
    # The alias is the fixed handle the node reads at runtime (self.get_resources
    # ("sales")); the kind constrains what may fill it. Surfaced per-node in the
    # catalog (GET /node-types) so the frontend renders one picker per slot, filtered
    # to the slot's kind. Empty ⇒ the node takes no bindings. Kinds must be ones
    # registered in bindings/registry.py.
    
    binding_kinds: dict[str, str] = {}

    # Optional binding slots: same alias->kind shape as binding_kinds, but NOT
    # required. Absent ⇒ the node builds/runs unbound (execute must guard with
    # `if alias in self._bindings`). Present ⇒ validated exactly like a required
    # slot (kind + ownership). Surfaced separately in the catalog as
    # "optionalBindings" so the frontend can label the picker optional.
    optional_binding_kinds: dict[str, str] = {}

    # File-format claims, for the builder's edge check on FileRef-carrying edges
    # (upstream emitted_formats must be a subset of downstream supported_formats).
    # supported_formats: extensions accepted on file-typed inputs (for upload nodes,
    # the upload itself). emitted_formats: extensions this node may emit on
    # file-typed outputs. None ⇒ the node makes no claim and the check skips it.
    supported_formats: list[str] | None = None
    emitted_formats: list[str] | None = None

    # Whether the builder validates this node's `config` against its contract at
    # build/validate time. False ⇒ config is provided at runtime (user node),
    # server-seeded (file / cloud sink), or there's no contract to check
    # (subgraph). Lets the builder skip those generically — no issubclass ladder.
    validate_config_at_build: bool = True

    # Whether a user node of this base type must ship a `code_submission` snippet.
    # True for every code-driven family (processor, gate, sink, trigger, loop, db);
    # the LLM family overrides to False (its execute is fixed, driven by config).
    requires_code: bool = True

    # Dev escape hatch: when True, this node's user code runs directly on the worker
    # (run_local) instead of the locked-down docker sandbox — NO isolation, full host
    # access. Set per-node via the `dev` flag at creation; default off. Never enable
    # for untrusted code.
    dev: bool = False

    # Author-facing guidance for the code editor: how to write this base type's
    # `code_submission`. Surfaced via GET /base-types and per node in the catalog
    # (GET /node-types) so the frontend can show it beside the editor. Families
    # override with specifics; the LLM family leaves it blank (requires_code=False).
    code_instructions: str = (
        "Define a `run` function. Each input port arrives as a named argument "
        "holding a dict of that port's fields, and the node config as `configs` "
        "(also a dict). Build the output as a dict keyed by OUTPUT SLOT name; each "
        "value is a dict whose keys are that slot's schema fields. Emit every slot "
        "your contract declares. Example — one slot `default` with fields "
        "{number, name}:\n"
        "  def run(default, configs):\n"
        '      return {"default": {"number": default["number"] * 2, "name": default["name"]}}\n'
        "Dev mode (un-sandboxed): same signature and output shape; values arrive as "
        "the same plain dicts and `self` is in scope (self.get_resources, self.emit, "
        "...). File ports are the exception: they stay raw FileRef dicts instead of "
        "being hydrated to DataFrames."
    )

    _bindings: dict[str, ResourceRef] = {}   # alias -> ResourceRef, set by node_runner
    _user_id: str = ""                        # set by node_runner; resolvers scope the
                                              # credential lookup to this user

    @classmethod
    def catalog_extra(cls) -> dict:
        """Family-specific catalog spec fields, merged over the default spec by
        the catalog builder (nodes/catalog.py). Base nodes add nothing; families
        that need a different palette shape (file upload, server-seeded sinks)
        override this. Return plain JSON-able data only — widget/field generation
        stays in catalog.py, so nodes never import the catalog (no import cycle)."""
        return {}

    def get_input_ports(self) -> list[str]:
        return list(self.contract.input_ports.keys())
    
    def get_output_slots(self) -> list[str]:
        return list(self.contract.output_slots.keys())

    def get_input_schema(self, port) -> type[BaseModel]:
        return self.contract.input_ports[port]

    def get_output_schema(self, slot) -> type[BaseModel]:
        return self.contract.output_slots[slot]
    
    def get_config_schema(self) -> type[BaseModel]:
        return self.contract.config_schema

    def parse_inputs(self, raw_inputs: dict) -> dict:
        return {
            port: schema.model_validate(raw_inputs[port])
            for port, schema in self.contract.input_ports.items()
        }
    
    
    
    def parse_config(self, raw_config: dict | None) -> BaseModel | dict:
        if raw_config is not None:
            return self.contract.config_schema.model_validate(raw_config)
        else:
            return {}

    def get_resources(self, alias: str, **kwargs):
        """Resolve a bound resource by alias to a live client (a SQLAlchemy Engine for
        kind='db', an LLM client for kind='llm', …). Looks up this node's ResourceRef
        for `alias`, then dispatches on its `kind` through the resolver registry and
        calls the resolver — so the node never has to know that `resolve_db` handles
        'db'; the registry does. Returns whatever that kind's resolver returns."""
        try:
            ref = self._bindings[alias]
        except KeyError:
            raise KeyError(
                f"No binding aliased '{alias}' on this node (have: {list(self._bindings)})"
            )
        # kind -> resolver (resolve_db / resolve_llm / …) -> live client
        return resolve_binding(ref.kind)(ref, self._user_id, **kwargs)

    def emit(self, slot: str, payload) -> dict:
        """Validate `payload` against this node's output-slot schema and return the
        single-slot output dict the engine expects. `payload` may be a dict or an
        already-built model instance (both are revalidated)."""
        return {slot: self.contract.output_slots[slot].model_validate(payload).model_dump()}
    
    def file_keygen(self, filename): # only call once per activity
        from temporalio import activity
        # Scope every intermediate to the ROOT run (set by node_runner), not the
        # immediate workflow — otherwise a file produced inside a subgraph child
        # is deleted when that child finishes, before a parent node can read it.
        # All nested workflows share runs/{root_id}/, cleaned once by the root.
        run_id = getattr(self, "_run_id", None) or activity.info().workflow_id
        return f"runs/{run_id}/{uuid4().hex}/{filename}"
    
    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        """Static, type-specific shape rules for a user-created node of this family.
        Base returns nothing; families override. Mirrors catalog_extra()."""
        return []
    
    def collect_and_swap(self, v, files: list, *, as_feather: bool):
        """JSON-safe copy of v with every FileRef swapped out, collecting the refs in `files`.

        as_feather=True (sandbox): FileRef -> {"__feather__": name} marker; `files` gets
            (name, ref) tuples so upload_user_code_resources writes each as a feather.
        as_feather=False (llm): FileRef -> its filename (so the model sees which file is
            which); `files` gets the bare FileRefs for separate byte download."""
        if isinstance(v, FileRef):
            if as_feather:
                name = f"data_{len(files)}.feather"
                files.append((name, v))
                return {"__feather__": name}
            files.append(v)
            return v.filename
        if isinstance(v, BaseModel):                 # FolderRef (Collection[FileRef]) lands here → recurses .items
            return {k: self.collect_and_swap(x, files, as_feather=as_feather) for k, x in v}   # pydantic v2 model iter yields (field, value)
        if isinstance(v, list):
            return [self.collect_and_swap(x, files, as_feather=as_feather) for x in v]
        if isinstance(v, dict):
            return {k: self.collect_and_swap(x, files, as_feather=as_feather) for k, x in v.items()}
        return v


    def swap_back(self, v, out_dir: Path, store, key_prefix: str):
        """Inverse of collect_and_swap, host-side: output feather markers
        {"__feather__": name} -> a FileRef. Reads the bytes user code wrote into out_dir,
        uploads each to the graph store under key_prefix (one folder per activity), and
        returns the FileRef (as a JSON-safe dict) in the marker's place; everything else
        passes through. Must run BEFORE user_node_helper's finally rmtree deletes out_dir."""
        if isinstance(v, dict):
            if v.keys() == {"__feather__"}:
                name = v["__feather__"]
                raw = (out_dir / name).read_bytes()
                key = f"{key_prefix}{name}"
                store.upload(key, raw, "application/vnd.apache.arrow.file")
                return FileRef(
                    id=uuid4().hex,        # logical id; derived files get no cloud_files row
                    key=key,
                    filename=name,
                    content_type="application/vnd.apache.arrow.file",
                    size_bytes=len(raw),
                ).model_dump()             # bucket defaults to settings.s3_bucket (where upload wrote)
            return {k: self.swap_back(x, out_dir, store, key_prefix) for k, x in v.items()}
        if isinstance(v, list):
            return [self.swap_back(x, out_dir, store, key_prefix) for x in v]
        return v

    def upload_user_code_resources(self,
            files: list[tuple[str, FileRef]], code_submission: str, payload: dict,
            in_dir: Path, out_dir: Path, code_dir: Path):
        
        for d in (in_dir, out_dir, code_dir):
            d.mkdir(parents=True)
        if files:
            store = self.get_resources("store") 
            for name, ref in files:
                load_dataframe(ref, store).to_feather(in_dir / name)

        (code_dir / "solution.py").write_text(code_submission)
        shutil.copy(RUNNER_TEMPLATE, code_dir / "runner.py")
        
        (in_dir / "input.json").write_text(json.dumps(payload))
    
    async def _run_user_code(self, inputs, configs, code_submission, run_count: int | None = None) -> dict:
        from temporalio.exceptions import ApplicationError
        
        helper = await self.user_node_helper(inputs, configs, code_submission, run_count=run_count)
        if helper["status"] != "ok":
            raise ApplicationError(helper["error"], non_retryable=True)
        return helper["result"]

    async def _run_dev(self, inputs: dict, configs: dict, code_submission: str, run_count: int | None = None) -> dict:
        """Dev escape hatch (node flagged dev=True): exec the snippet in-process, NO
        docker, NO isolation, NO feather round-trip. The snippet's run() has the SAME
        signature AND the SAME argument types as the sandbox one — one named param per
        input port, plus `configs` (and `run_count` for loops), each a plain dict
        (model_dump'd) exactly as the sandbox delivers it, so one code_submission runs
        identically both ways. `self` is in run()'s globals (full access to
        get_resources, emit, file_keygen, …). run() may be sync or async and returns
        the same raw output dict as the sandbox; the family's execute emits it.
        Returns the same {status, result, error} shape the sandbox path does."""
        ns: dict = {"self": self}
        kwargs: dict = {p: m.model_dump() for p, m in self.parse_inputs(inputs).items()} if inputs else {}
        kwargs["configs"] = self.parse_config(configs).model_dump() if configs else {}
        if run_count is not None:
            kwargs["run_count"] = run_count
        try:
            exec(code_submission, ns)
            result = ns["run"](**kwargs)
            if inspect.isawaitable(result):
                result = await result
            return {"status": "ok", "result": result, "error": None}
        except Exception:
            return {"status": "error", "result": None, "error": traceback.format_exc()}

    async def user_node_helper(self, inputs: dict, configs: dict, code_submission: str, run_count: int | None = None):
        if self.dev:
            return await self._run_dev(inputs, configs, code_submission, run_count=run_count)
        # Job scratch root. In compose this is a dir bind-mounted at the SAME absolute
        # path on host and worker, so the sandbox's `docker run -v <job>:...` mounts
        # resolve on the host daemon. On a bare host it defaults to /tmp (the daemon is
        # local, so the paths are already real). See docker-compose.yml SANDBOX_JOBS_DIR.
        job = Path(os.environ.get("SANDBOX_JOBS_DIR", "/tmp")) / uuid4().hex
        in_dir, out_dir, code_dir = job / "input", job / "output", job / "code"
        
        files = []
        sandbox_inputs = self.collect_and_swap(self.parse_inputs(inputs), files, as_feather=True) if inputs else {}   # per port

        sandbox_configs = self.collect_and_swap(self.parse_config(configs), files, as_feather=True) if configs else {}
        
        payload = {"inputs": sandbox_inputs, "configs": sandbox_configs}
        if run_count is not None:
            payload |= {"run_count": run_count}

        try:
            await asyncio.to_thread(
                self.upload_user_code_resources,
                files=files,
                code_submission=code_submission,
                payload=payload,
                in_dir= in_dir, out_dir=out_dir, code_dir=code_dir,
            )              # keep pandas/boto/disk off the event loop
            result = await run_sandbox(in_dir, out_dir, code_dir)

            # User code wrote any DataFrame outputs as feather files in out_dir, referenced
            # by {"__feather__": name} markers in result["result"]. Resolve those to durable
            # FileRefs (read bytes -> upload -> ref) while out_dir still exists — the finally
            # rmtree below deletes it. Offloaded: read_bytes + boto upload are blocking.
            if result.get("status") == "ok" and result.get("result") is not None:
                store = self.get_resources("store")
                key_prefix = self.file_keygen("")   # one folder per activity: runs/{root_id}/{uuid}/
                result["result"] = await asyncio.to_thread(
                    self.swap_back, result["result"], out_dir, store, key_prefix
                )

        finally:
            shutil.rmtree(job, ignore_errors=True)

        return result
    
    
    # Override as `async def execute` for I/O-bound nodes that await (LLM, async DB) —
    # node_runner awaits them on the event loop. Override as a plain `def execute` for
    # blocking/CPU work (boto3, pandas, a sync DB driver) — node_runner offloads those
    # to a thread automatically, so no node ever needs its own asyncio.to_thread.
    @abstractmethod
    async def execute(self, inputs: dict, configs: dict | None) -> dict:
        # check that output follows the structure of output schema
        ...
        




