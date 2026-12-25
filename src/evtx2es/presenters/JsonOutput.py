"""Shared JSON encoding and input protection for artifact exports."""

import os
from pathlib import Path
import stat
from typing import Iterable

import msgspec

from ..models.JsonCodec import encode


def output_suffix(output_format: str) -> str:
    if output_format not in ("json", "jsonl", "ndjson"):
        raise ValueError(f"Invalid output format: {output_format}")
    return ".json" if output_format == "json" else ".jsonl"


def check_output_path(
    path: Path, sources: Iterable[Path], *, protect_directories: bool = False
) -> None:
    """Check both before staging and immediately before replacing a file."""
    resolved = path.resolve()
    exists = path.exists()
    for source in sources:
        if resolved == source or (exists and source.exists() and path.samefile(source)):
            raise ValueError(
                "Input and output must be different files. "
                "Do not overwrite the same file through an alias."
            )
        if protect_directories and source.is_dir() and resolved.is_relative_to(source):
            raise ValueError(
                "Output files must not be written inside an input directory."
            )
    if path.is_symlink():
        raise ValueError("The output path must not be a symbolic link.")
    if exists and not path.is_file():
        raise ValueError("The output path must be a regular file.")


def publish_output(temporary: Path, path: Path) -> None:
    if os.name == "posix" and path.exists():
        temporary.chmod(stat.S_IMODE(path.stat().st_mode))
    temporary.replace(path)


def encode_record(record: dict, output_format: str, first: bool = False) -> bytes:
    """Serialize one record with the indentation of the complete JSON array."""
    if output_format == "json":
        prefix = b"[\n" if first else b",\n"
        return prefix + msgspec.json.format(encode([record]), indent=2)[2:-2]
    return encode(record) + b"\n"


def array_end(written: bool) -> bytes:
    return b"\n]" if written else b"[]"
