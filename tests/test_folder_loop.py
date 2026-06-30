"""
Pure, in-process tests for the folder nodes — no Temporal, no real object store.

  * BaseFolderLoop.execute: driven through a minimal harness that mimics the
    executor's folder-loop handling (accumulator write via update_index, `start`
    reseeded with the accumulator each iteration). Verifies every file is emitted
    once and the `break` output is the fully-processed folder.
  * v1FolderDownloadSink.execute: run against a fake object store to verify it
    zips the folder, de-dups colliding filenames, overwrites prior output, and
    returns a FileRef-shaped archive.
"""

import asyncio
import io
import zipfile

import app.workflow_engine.nodes  # noqa: F401 — triggers @register_node side effects
from app.workflow_engine.nodes.core.loop import BaseFolderLoop
from app.workflow_engine.nodes.core.sink import v1FolderDownloadSink
from app.workflow_engine.schemas.file_schema import FileRef, FolderRef


def _mk(name: str) -> FileRef:
    return FileRef(id=name, bucket="b", key=f"runs/{name}", filename=name,
                   content_type="text/csv", size_bytes=1)


def _drive_folder_loop(filenames: list[str]):
    """Run BaseFolderLoop to completion the way the executor does, simulating a
    body that suffixes each processed file with '.done'. Returns (emitted_order,
    break_folder_dict)."""
    node = BaseFolderLoop()
    accumulator = FolderRef(items=[_mk(n) for n in filenames])
    run_count = 0
    inputs = {"start": accumulator.model_dump()}   # iteration 1: only `start`
    emitted: list[str] = []

    for _ in range(len(filenames) + 5):            # generous guard against non-termination
        run_count, update_index, updated_file_ref, outputs = asyncio.run(
            node.execute(inputs=inputs, configs=None, run_count=run_count)
        )
        # executor: write the just-returned processed file into its slot
        if update_index >= 0 and updated_file_ref is not None:
            accumulator.items[update_index] = updated_file_ref

        if "break" in outputs:
            return emitted, outputs["break"]

        # continue: a single FileRef goes to the body; simulate processing it
        emitted_file = FileRef.model_validate(outputs["continue"])
        emitted.append(emitted_file.filename)
        processed = emitted_file.model_copy(update={
            "filename": emitted_file.filename + ".done",
            "key": emitted_file.key + ".done",
        })
        # executor: pops `loop`, feeds the body's result back on `loop`, and
        # reseeds `start` with the running accumulator (run_count > 0).
        inputs = {"start": accumulator.model_dump(), "loop": processed.model_dump()}

    raise AssertionError("folder loop did not break")


def test_folder_loop_emits_each_file_once_and_breaks_with_full_folder():
    emitted, break_folder = _drive_folder_loop(["a.csv", "b.csv", "c.csv"])

    # each file emitted exactly once, in order
    assert emitted == ["a.csv", "b.csv", "c.csv"]

    out = FolderRef.model_validate(break_folder)
    names = [f.filename for f in out.items]
    # break carries the whole folder, every file processed (.done)
    assert names == ["a.csv.done", "b.csv.done", "c.csv.done"]


def test_folder_loop_single_file():
    emitted, break_folder = _drive_folder_loop(["only.csv"])
    assert emitted == ["only.csv"]
    out = FolderRef.model_validate(break_folder)
    assert [f.filename for f in out.items] == ["only.csv.done"]


def test_folder_loop_empty_folder_breaks_immediately():
    # No files → no `continue`, immediate `break` with an empty folder (must not
    # IndexError on the index-1 write-back guard).
    emitted, break_folder = _drive_folder_loop([])
    assert emitted == []
    assert FolderRef.model_validate(break_folder).items == []


class _FakeStore:
    def __init__(self):
        self.uploaded: dict[str, tuple[bytes, str]] = {}
        self.deleted: list[str] = []

    def download(self, key: str) -> bytes:
        return f"bytes-of-{key}".encode()

    def delete_prefix(self, prefix: str) -> int:
        self.deleted.append(prefix)
        return 0

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self.uploaded[key] = (data, content_type)


def test_folder_download_sink_zips_dedups_and_overwrites(monkeypatch):
    import app.cloud_storage.object_store as os_mod
    fake = _FakeStore()
    monkeypatch.setattr(os_mod, "get_object_store", lambda: fake)

    folder = {"items": [
        {"id": "1", "bucket": "b", "key": "runs/r/1/a.csv", "filename": "a.csv",
         "content_type": "text/csv", "size_bytes": 3},
        {"id": "2", "bucket": "b", "key": "runs/r/2/a.csv", "filename": "a.csv",
         "content_type": "text/csv", "size_bytes": 3},          # duplicate filename
        {"id": "3", "bucket": "b", "key": "runs/r/3/b.txt", "filename": "b.txt",
         "content_type": "text/plain", "size_bytes": 3},
    ]}
    cfg = {"dest_prefix": "outputs/g/n/"}

    res = asyncio.run(v1FolderDownloadSink().execute({"default": folder}, cfg))

    # previous output cleared before writing the new archive
    assert fake.deleted == ["outputs/g/n/"]

    arc = res["archive"]                                 # FileRef-shaped → download endpoint finds it
    assert arc["key"] == "outputs/g/n/folder.zip"
    assert arc["content_type"] == "application/zip"
    assert "key" in arc and "filename" in arc            # shape the download endpoint matches on

    data, content_type = fake.uploaded[arc["key"]]
    assert content_type == "application/zip"
    assert arc["size_bytes"] == len(data)

    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert len(names) == 3                               # nothing dropped
    assert "a.csv" in names and "b.txt" in names
    assert "a (1).csv" in names                          # colliding filename de-duped, not clobbered
