"""UTF-8 encoding shared by JSON exports and Elasticsearch document IDs."""

import re

import msgspec


# Keep the positive exponent sign in existing document IDs (1e+16 vs 1e16).
# Only scan quoted strings when there is a possible exponent in the output.
_EXPONENT = re.compile(rb"e[0-9]{2,3}(?=[,}\]]|$)")
_STRING_OR_EXPONENT = re.compile(rb'"(?:[^"\\]++|\\.)*+"|e(?=[0-9])')


def encode(value, *, sort_keys: bool = False) -> bytes:
    data = msgspec.json.encode(value, order="sorted" if sort_keys else None)
    if _EXPONENT.search(data):
        data = _STRING_OR_EXPONENT.sub(
            lambda match: b"e+" if match[0] == b"e" else match[0], data
        )
    return data
