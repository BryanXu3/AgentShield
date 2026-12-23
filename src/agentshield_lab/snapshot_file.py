"""Publish generated public snapshots without exposing a partially written script."""

from pathlib import Path
from tempfile import TemporaryDirectory


def write_snapshot(path: Path, text: str) -> None:
    payload = text.encode("utf-8")
    if path.is_file() and path.read_bytes() == payload:
        return  # Keep the existing archive validator on a byte-identical rebuild.
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_bytes(payload)
        staged.replace(path)
