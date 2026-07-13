"""
Pure, in-process test for the folder download sink — no Temporal, no real object
store.

  * v1FolderDownloadSink.execute: run against a fake object store to verify it
    zips the folder, de-dups colliding filenames, overwrites prior output, and
    returns a FileRef-shaped archive.
"""

import asyncio
import io
import zipfile

import app.workflow_engine.dev.nodes  # noqa: F401 — triggers @register_node side effects
from app.workflow_engine.dev.nodes.core.sink import v1FolderDownloadSink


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
    fake = _FakeStore()

    folder = {"items": [
        {"id": "1", "bucket": "b", "key": "runs/r/1/a.csv", "filename": "a.csv",
         "content_type": "text/csv", "size_bytes": 3},
        {"id": "2", "bucket": "b", "key": "runs/r/2/a.csv", "filename": "a.csv",
         "content_type": "text/csv", "size_bytes": 3},          # duplicate filename
        {"id": "3", "bucket": "b", "key": "runs/r/3/b.txt", "filename": "b.txt",
         "content_type": "text/plain", "size_bytes": 3},
    ]}
    cfg = {"dest_prefix": "outputs/g/n/"}

    # The sink now pulls its store from the graph "store" binding; inject the fake.
    node = v1FolderDownloadSink()
    monkeypatch.setattr(node, "get_resources", lambda alias: fake)
    res = asyncio.run(node.execute({"default": folder}, cfg))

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
