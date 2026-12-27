"""The transport contract shared by all artifact importers."""

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha1
import importlib
from pathlib import Path
import tomllib
from types import SimpleNamespace
from unittest.mock import MagicMock

from elasticsearch.exceptions import SerializationError
import msgspec
import pytest

PACKAGE = tomllib.loads(
    (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
)["project"]["name"]
module = importlib.import_module(f"{PACKAGE}.models.ElasticsearchUtils")


@pytest.fixture
def connection(monkeypatch):
    client = MagicMock()
    factory = MagicMock(return_value=client)
    monkeypatch.setattr(module, "Elasticsearch", factory)
    return client, factory


@pytest.mark.parametrize(
    "login,password,verify,ca",
    [
        ("", "", True, None),
        ("user", "", True, "ca.pem"),
        ("user", "secret", False, None),
    ],
)
def test_connection_options_and_close(connection, login, password, verify, ca):
    client, factory = connection
    helper = module.ElasticsearchUtils(
        "example",
        9243,
        "https",
        login,
        password,
        verify_certs=verify,
        ca_certs=ca,
    )
    expected = {"hosts": ["https://example:9243"], "verify_certs": verify}
    if login:
        expected["basic_auth"] = (login, password)
    if ca is not None:
        expected["ca_certs"] = ca
    factory.assert_called_once_with(**expected)
    helper.close()
    client.close.assert_called_once_with()


@pytest.mark.parametrize(
    "hostname,expected_host",
    [
        ("localhost", "localhost"),
        ("example.invalid", "example.invalid"),
        ("127.0.0.1", "127.0.0.1"),
        ("::1", "::1"),
        ("[::1]", "::1"),
        ("2001:db8::1234", "2001:db8::1234"),
        ("[2001:db8::1234]", "2001:db8::1234"),
        ("::ffff:192.0.2.128", "::ffff:192.0.2.128"),
    ],
)
@pytest.mark.parametrize("scheme", ["http", "https"])
def test_real_connection_accepts_hostnames_and_ip_literals(
    hostname, expected_host, scheme
):
    # Construct the real client without sending a request or resolving DNS.
    helper = module.ElasticsearchUtils(hostname, 9243, scheme, "reader", "secret")
    try:
        (node,) = helper.es.transport.node_pool.all()
        assert node.config.host == expected_host
        assert node.config.port == 9243
        assert node.config.scheme == scheme
        assert node.config.verify_certs is True
    finally:
        helper.close()


@pytest.mark.parametrize(
    "hostname",
    ["not:ipv6", "2001:db8:::1", "[::1", "::1]", "[127.0.0.1]"],
)
def test_real_connection_still_rejects_invalid_ip_literals(hostname):
    with pytest.raises(ValueError, match="Could not parse URL"):
        module.ElasticsearchUtils(hostname, 9200, "http", "", "")


@pytest.mark.parametrize("pipeline", ["", "normalize-events"])
def test_bulk_is_lazy_and_keeps_original_sources_and_sorted_ids(
    connection, monkeypatch, pipeline
):
    client, _factory = connection
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    records = [{"z": index, "a": "日本語"} for index in range(3)]
    before = deepcopy(records)
    consumed = []

    def inputs():
        for index, record in enumerate(records):
            consumed.append(index)
            yield record

    def bulk(es, actions, **kwargs):
        assert es is client
        assert kwargs == {
            "raise_on_error": False,
            "stats_only": False,
            "retry_on_status": (429,),
            "max_retries": 3,
            "initial_backoff": 1,
            "max_backoff": 4,
        }
        assert consumed == []
        iterator = iter(actions)
        for index, record in enumerate(before):
            action = next(iterator)
            assert consumed == list(range(index + 1))
            expected_json = ('{"a":"日本語","z":' + str(index) + "}").encode()
            assert action == {
                "_id": sha1(expected_json).hexdigest(),
                "_index": "events",
                "_source": record,
                **({"pipeline": pipeline} if pipeline else {}),
            }
        with pytest.raises(StopIteration):
            next(iterator)
        return len(before), []

    monkeypatch.setattr(module, "bulk", bulk)
    assert helper.bulk_indice(inputs(), "events", pipeline) == (3, [])
    assert records == before


def test_bulk_default_pipeline_and_item_failures_are_returned(connection, monkeypatch):
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    failures = [{"index": {"_id": "bad", "status": 400}}]

    def bulk(_client, actions, **kwargs):
        assert "pipeline" not in next(iter(actions))
        return 0, failures

    monkeypatch.setattr(module, "bulk", bulk)
    count, actual_failures = helper.bulk_indice([{"id": 1}], "events")
    assert count == 0
    assert actual_failures is failures


@pytest.mark.parametrize("failure", ["transport", "input"])
def test_bulk_errors_preserve_the_cause(connection, monkeypatch, failure):
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    original = RuntimeError(
        "transport unavailable" if failure == "transport" else "input failed"
    )

    def inputs():
        raise original
        yield  # This remains a lazy iterator without producing a document.

    def bulk(_client, actions, **kwargs):
        if failure == "transport":
            raise original
        list(actions)

    monkeypatch.setattr(module, "bulk", bulk)
    with pytest.raises(Exception, match="Bulk indexing error:") as error:
        helper.bulk_indice(inputs(), "events")
    assert error.value.__cause__ is original


@pytest.mark.parametrize(
    "statuses, expected_count, expected_failures",
    [
        ([[201, 429, 400], [201]], 2, [400]),
        ([[429], [429], [429], [429]], 0, [429]),
        ([[400]], 0, [400]),
    ],
)
def test_bulk_retries_only_rejected_items_with_bounded_backoff(
    monkeypatch, statuses, expected_count, expected_failures
):
    """Exercise the pinned helper, replacing only the server and its clock."""
    requests = []
    waits = []

    def respond(self, *, operations):
        batch = [msgspec.json.decode(line) for line in operations]
        response = statuses[len(requests)]
        requests.append(batch)
        assert len(batch) == 2 * len(response)
        return SimpleNamespace(
            body={"items": [{"index": {"status": status}} for status in response]}
        )

    monkeypatch.setattr(module.Elasticsearch, "bulk", respond)
    monkeypatch.setattr(
        "elasticsearch.helpers.actions.time", SimpleNamespace(sleep=waits.append)
    )
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    records = [{"id": i} for i in range(len(statuses[0]))]
    try:
        count, failures = helper.bulk_indice(iter(records), "events", "normalize")
    finally:
        helper.close()

    assert count == expected_count
    assert [failure["index"]["status"] for failure in failures] == expected_failures
    assert len(requests) == len(statuses)
    assert waits == [1, 2, 4][: len(statuses) - 1]
    for batch in requests[1:]:
        rejected = statuses[0].index(429) * 2
        assert batch == requests[0][rejected : rejected + 2]


@pytest.mark.parametrize("exhausted", [False, True])
def test_bulk_stops_after_failing_request_within_one_parser_batch(
    monkeypatch, exhausted
):
    requests = []
    waits = []
    consumed = []

    def records():
        for number in range(1001):
            consumed.append(number)
            yield {"number": number}

    def respond(self, *, operations):
        numbers = [msgspec.json.decode(line)["number"] for line in operations[1::2]]
        requests.append(numbers)
        items = []
        for number in numbers:
            status = 201
            if number == 500 and (exhausted or len(requests) == 2):
                status = 429
            elif number == 501 and not exhausted:
                status = 400
            items.append({"index": {"_id": str(number), "status": status}})
        return SimpleNamespace(body={"items": items})

    monkeypatch.setattr(module.Elasticsearch, "bulk", respond)
    monkeypatch.setattr(
        "elasticsearch.helpers.actions.time", SimpleNamespace(sleep=waits.append)
    )
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    with pytest.raises(RuntimeError, match="999 indexed before stopping") as error:
        module.index_batches(helper, lambda: [records()], "events", "")
    expected = "id=500 status=429" if exhausted else "id=501 status=400"
    assert expected in str(error.value)
    assert waits == ([1, 2, 4] if exhausted else [1])
    assert requests == [list(range(500)), list(range(500, 1000))] + [[500]] * len(waits)
    assert consumed == list(range(1000))


def test_bulk_stops_at_byte_boundary_and_reuses_encoded_lines(monkeypatch):
    requests = []

    def respond(self, *, operations):
        requests.append(operations)
        return SimpleNamespace(body={"items": [{"index": {"status": 400}}]})

    monkeypatch.setattr(module.Elasticsearch, "bulk", respond)
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    record = {"name": "日本語"}
    header = {"index": {"_id": helper.calc_hash(record), "_index": "events"}}
    lines = [msgspec.json.encode(header), msgspec.json.encode(record)]
    # Two copies would fit if either the newlines or UTF-8 width were ignored.
    monkeypatch.setattr(module, "_MAX_BULK_BYTES", 2 * (sum(map(len, lines)) + 2) - 1)
    try:
        assert helper.bulk_indice([record, record], "events") == (
            0,
            [{"index": {"status": 400}}],
        )
    finally:
        helper.close()
    assert requests == [lines]


@pytest.mark.parametrize("retry", [False, True])
def test_bulk_short_response_never_reports_success(monkeypatch, retry):
    calls = []

    def respond(self, *, operations):
        calls.append(len(operations) // 2)
        if retry and len(calls) == 1:
            statuses = [201, 429]
        else:
            statuses = [201] if not retry else []
        return SimpleNamespace(
            body={"items": [{"index": {"status": status}} for status in statuses]}
        )

    monkeypatch.setattr(module.Elasticsearch, "bulk", respond)
    monkeypatch.setattr(
        "elasticsearch.helpers.actions.time", SimpleNamespace(sleep=lambda _: None)
    )
    monkeypatch.setattr(module, "_MAX_BULK_ACTIONS", 2)
    helper = module.ElasticsearchUtils("localhost", 9200, "http", "", "")
    with pytest.raises(Exception, match="Expected 2 item results, received 1"):
        module.index_batches(
            helper, lambda: [[{"n": n} for n in range(3)]], "events", ""
        )
    assert calls == ([2, 1] if retry else [2])


def test_bulk_lines_match_client_bytes_for_nested_artifacts(monkeypatch):
    serializer = module.JsonSerializer()
    record = {
        "名前": ['\x00\r\n\t\x1f\\"\u2028😀', 2**64 - 1, -12, True, False, None],
        "windows": {"events": [{"message": "測定"}, {}]},
        "timestamps": {"modified": 1704067200.123456},
    }
    action = {"_index": "events", "_id": "abc", "pipeline": "日本語", "_source": record}
    expected = tuple(serializer.dumps(line) for line in module.expand_action(action))

    encoded = []
    encode = msgspec.json.encode

    def track(value):
        if type(value) is dict:
            encoded.append(value)
        return encode(value)

    monkeypatch.setattr(msgspec.json, "encode", track)
    assert list(module._bulk_chunks([action], serializer)) == [[expected]]
    assert encoded == list(module.expand_action(action))


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"pipeline": '日本語\n"quoted"'},
        {"pipeline": ""},
        {"pipeline": "\udc80"},
        {"_routing": "other-shard"},
        {"pipeline": "normalize", "_version": 2},
        {"_op_type": "create"},
    ],
)
def test_index_headers_match_client_order_escaping_and_extra_fields(metadata):
    serializer = module.JsonSerializer()
    action = {
        **metadata,
        "_source": {"amount": Decimal("0.25"), "float": 1e16},
        "_index": "events",
        "_id": "a\\b",
    }
    original = deepcopy(action)
    expected = tuple(serializer.dumps(part) for part in module.expand_action(action))
    assert module._bulk_lines(action, serializer) == expected
    assert action == original


def test_custom_serializer_receives_both_index_lines():
    serializer = module.JsonSerializer()
    serializer.dumps = MagicMock(side_effect=[b"custom-header", b"custom-body"])
    action = {"_id": "42", "_index": "events", "_source": {"n": 1}}
    assert module._bulk_lines(action, serializer) == (b"custom-header", b"custom-body")
    parts = tuple(call.args[0] for call in serializer.dumps.call_args_list)
    assert parts == module.expand_action(action)


@pytest.mark.parametrize(
    "value",
    [
        {"nested": [{"n": 1e16}]},
        {"n": 1e-6},
        {"n": -0.0},
        {"n": [float("inf"), float("nan")]},
        {"amount": Decimal("0.25"), "date": datetime(2025, 1, 2, tzinfo=timezone.utc)},
        {"field": "\udc80"},
        {1: "number key"},
        b'{"raw":true}',
        '{"raw":true}',
    ],
)
def test_bulk_lines_preserve_client_specific_encoding(value):
    serializer = module.JsonSerializer()
    assert module._bulk_line(value, serializer) == serializer.dumps(value)


def test_bulk_lines_keep_serialization_errors_and_custom_serializers():
    class CustomSerializer(module.JsonSerializer):
        def dumps(self, value):
            return b"custom"

    record = {"data": [1, "text"]}
    assert module._bulk_line(record, CustomSerializer()) == b"custom"
    serializer = module.JsonSerializer()
    serializer.dumps = lambda value: b"override"
    assert module._bulk_line(record, serializer) == b"override"
    with pytest.raises(SerializationError):
        module._bulk_line({"unsupported": b"bytes"}, module.JsonSerializer())
