# coding: utf-8
from contextlib import ExitStack
from hashlib import sha1
from typing import Callable, Iterable

import msgspec
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk as _es_bulk, expand_action
from elasticsearch.serializer import JsonSerializer

from .ElasticsearchAdapter import ElasticsearchAdapter
from .JsonCodec import encode

_MAX_BULK_ACTIONS = 500
_MAX_BULK_BYTES = 100 * 1024 * 1024


def _is_plain_json(value):
    """Recognize the artifact types with the same wire encoding in both codecs."""
    kind = type(value)
    if kind is dict:
        for key, item in value.items():
            if type(key) is not str:
                return False
            # Most artifact fields are scalars. Avoid a call for each leaf.
            item_kind = type(item)
            if item_kind is str or item_kind is int or item_kind is bool or item is None:
                continue
            if not _is_plain_json(item):
                return False
    elif kind is list:
        for item in value:
            if not _is_plain_json(item):
                return False
    elif kind is float:
        # Preserve the client's exponent notation and non-finite values.
        return msgspec.json.encode(value) == repr(value).encode("ascii")
    else:
        return kind is str or kind is int or kind is bool or value is None
    return True


def _bulk_line(value, serializer):
    # The stock serializer is stateless. Respect subclasses, instance overrides
    # and pre-encoded lines without inspecting their contents.
    if (
        type(serializer) is JsonSerializer
        and not vars(serializer)
        and type(value) is dict
    ):
        try:
            if _is_plain_json(value):
                return msgspec.json.encode(value)
        except (ValueError, TypeError, RecursionError, msgspec.EncodeError):
            # Preserve the client's handling of surrogates and invalid inputs.
            pass
    return serializer.dumps(value)


def _bulk_lines(action, serializer):
    """Encode the exact index action produced by bulk_indice without a dict copy."""
    if (
        type(serializer) is JsonSerializer
        and not vars(serializer)
        and type(action) is dict
        and "_source" in action
        and type(action.get("_id")) is str
        and type(action.get("_index")) is str
        and (
            len(action) == 3
            or (len(action) == 4 and type(action.get("pipeline")) is str)
        )
    ):
        # Match expand_action's field order even if input keys are reordered.
        metadata = {"_id": action["_id"], "_index": action["_index"]}
        if "pipeline" in action:
            metadata["pipeline"] = action["pipeline"]
        try:
            header = msgspec.json.encode({"index": metadata})
        except (ValueError, TypeError, RecursionError, msgspec.EncodeError):
            pass
        else:
            return header, _bulk_line(action["_source"], serializer)
    header, source = expand_action(action)
    return _bulk_line(header, serializer), _bulk_line(source, serializer)


def _bulk_chunks(actions, serializer):
    """Bound each helper call to one index request, including both NDJSON lines."""
    chunk = []
    size = 0
    for action in actions:
        pair = _bulk_lines(action, serializer)
        length = len(pair[0]) + len(pair[1]) + 2
        if chunk and size + length > _MAX_BULK_BYTES:
            yield chunk
            chunk = []
            size = 0
        chunk.append(pair)
        size += length
        if len(chunk) == _MAX_BULK_ACTIONS:
            yield chunk
            chunk = []
            size = 0
    if chunk:
        yield chunk


def bulk(client, actions, **kwargs):
    """Finish only the current request's retries after a permanent item error."""
    serializer = client.transport.serializers.get_serializer("application/json")
    total = 0
    for chunk in _bulk_chunks(actions, serializer):
        # The helper otherwise consumes all remaining chunks before returning
        # item failures. Reuse the encoded lines for both sending and retrying.
        success, failed = _es_bulk(
            client,
            chunk,
            expand_action_callback=lambda pair: pair,
            chunk_size=_MAX_BULK_ACTIONS,
            max_chunk_bytes=_MAX_BULK_BYTES,
            **kwargs,
        )
        total += success
        acknowledged = success + len(failed)
        if acknowledged != len(chunk):
            raise RuntimeError(
                f"Incomplete Elasticsearch bulk response. Expected {len(chunk)} "
                f"item results, received {acknowledged}. "
                f"Confirmed {total} successful actions in this batch."
            )
        if failed:
            return total, failed
    return total, []


class ElasticsearchUtils:
    """Shared connection, identity and bulk transport for artifact documents."""

    def __init__(
        self,
        hostname: str,
        port: int,
        scheme: str,
        login: str,
        pwd: str,
        verify_certs: bool = True,
        ca_certs: str | None = None,
    ) -> None:
        # IPv6 literals need brackets in URLs; retain the client's URL validation.
        if ":" in hostname and not hostname.startswith("["):
            hostname = f"[{hostname}]"
        kwargs = {
            "hosts": [f"{scheme}://{hostname}:{port}"],
            "verify_certs": verify_certs,
        }
        if login:
            kwargs["basic_auth"] = (login, pwd)
        if ca_certs is not None:
            kwargs["ca_certs"] = ca_certs
        self.es = Elasticsearch(**kwargs)
        self._adapter = ElasticsearchAdapter(self.es)

    def close(self) -> None:
        self.es.close()

    def calc_hash(self, record: dict) -> str:
        """Hash the original document, before Elasticsearch-specific changes."""
        return sha1(encode(record, sort_keys=True)).hexdigest()

    def bulk_indice(
        self, records: Iterable[dict], index_name: str, pipeline: str = ""
    ) -> tuple[int, list]:
        """Stream actions and return successful count and item failures."""

        def actions():
            for record in self._adapter.prepare_records(records, index_name):
                event = {
                    "_id": self.calc_hash(record),
                    "_index": index_name,
                    "_source": self._adapter.prepare_source(record),
                }
                if pipeline:
                    event["pipeline"] = pipeline
                yield event

        try:
            success, failed = bulk(
                self.es,
                actions(),
                raise_on_error=False,
                stats_only=False,
                # Let the helper retry the rejected subset of each response.
                retry_on_status=(429,),
                max_retries=3,
                initial_backoff=1,
                max_backoff=4,
            )
            return success, failed
        except Exception as error:
            raise Exception(f"Bulk indexing error: {error}") from error


def index_batches(
    client: ElasticsearchUtils,
    get_batches: Callable[[], Iterable[Iterable[dict]]],
    index: str,
    pipeline: str,
) -> tuple[int, int]:
    """Own the client and input iterator, stopping on any final bulk failure."""
    total = batches = 0
    with ExitStack() as stack:
        stack.callback(client.close)
        chunks = get_batches()
        close = getattr(chunks, "close", None)
        if close is not None:
            stack.callback(close)
        for records in chunks:
            success, failed = client.bulk_indice(records, index, pipeline)
            total += success
            batches += 1
            if failed:
                raise RuntimeError(
                    f"Elasticsearch failed to index {len(failed)} document(s); "
                    f"{total} indexed before stopping. " + _failure_details(failed)
                )
    return total, batches


def _failure_details(failed: list) -> str:
    details = []
    for item in failed[:3]:
        for operation, result in item.items():
            if not isinstance(result, dict):
                continue
            error = result.get("error", {})
            if not isinstance(error, dict):
                error = {"reason": str(error)}
            details.append(
                f"{operation} id={result.get('_id', '?')} "
                f"status={result.get('status', '?')} "
                f"{error.get('type', 'error')}: "
                f"{str(error.get('reason', 'unknown'))[:500]}"
            )
    return "; ".join(details)
