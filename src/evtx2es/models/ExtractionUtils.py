"""Extraction contracts shared by the standalone artifact tools."""

import os
from typing import Sequence


class PartialExtractionError(RuntimeError):
    """Extraction finished with diagnostics and possibly recoverable records."""

    def __init__(self, diagnostics, records=None):
        self.diagnostics = list(diagnostics)
        self.records = records
        super().__init__(
            f"Partial extraction: {len(self.diagnostics)} failure(s); "
            "output is incomplete."
        )

    def __reduce__(self):
        # Exception.args contains the display message, not the constructor data.
        return type(self), (self.diagnostics, self.records)


def validate_chunk_size(chunk_size: int) -> None:
    if type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")


def parse_tags(tags: str | Sequence[str] | None) -> list[str]:
    """Split CSV input only. A sequence already contains individual tags."""
    if tags is None:
        return []
    values = tags.split(",") if isinstance(tags, str) else tags
    return [tag.strip() for tag in values if isinstance(tag, str) and tag.strip()]


def build_tags(tags: str | Sequence[str] | None, builtin_tag: str) -> list[str]:
    """Keep the artifact tag first, then unique user tags in input order."""
    return list(dict.fromkeys([builtin_tag, *parse_tags(tags)]))


def display_filesystem_path(value: str) -> tuple[str, str | None]:
    """Render a filesystem path as JSON text, retaining undecodable bytes."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raw = os.fsencode(value).hex()
        return value.encode("utf-8", "backslashreplace").decode("utf-8"), raw
    return value, None
