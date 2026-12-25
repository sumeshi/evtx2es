"""Independent checks of shared extraction and export contracts."""

from hashlib import sha1
import importlib
import json
from pathlib import Path
import pickle
import tomllib

import pytest

PACKAGE = tomllib.loads(
    (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
)["project"]["name"]
api = importlib.import_module(PACKAGE)
utils = importlib.import_module(f"{PACKAGE}.models.ExtractionUtils")
output = importlib.import_module(f"{PACKAGE}.presenters.JsonOutput")


def test_recovered_records_and_diagnostics_cross_process_boundaries():
    records = [{"id": 1}]
    diagnostics = [{"source_file": "input", "error": "bad field"}]
    error = api.PartialExtractionError(diagnostics, records)
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is api.PartialExtractionError
    assert restored.diagnostics == diagnostics
    assert restored.records == records
    assert str(restored) == str(error)


def test_tags_keep_sequence_items_intact_and_builtin_first():
    assert utils.build_tags([" b,c ", "a", "b,c", "", "a"], "a") == ["a", "b,c"]
    assert utils.build_tags(" b,c , a,b", "a") == ["a", "b", "c"]


@pytest.mark.parametrize("output_format", ["json", "jsonl", "ndjson"])
def test_output_preserves_utf8_and_array_indentation(output_format):
    records = [{"a": ["日本語", 1, 2**64 - 1, True, None]}, {"empty": {}}]
    payload = b"".join(
        output.encode_record(record, output_format, i == 0)
        for i, record in enumerate(records)
    )
    if output_format == "json":
        assert (
            payload + output.array_end(True)
            == json.dumps(records, ensure_ascii=False, indent=2).encode()
        )
        assert output.array_end(False) == b"[]"
    else:
        assert payload == b"".join(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()
            + b"\n"
            for record in records
        )


def test_rejects_non_regular_output_and_dangling_symlink(tmp_path):
    source = tmp_path / "source"
    with pytest.raises(ValueError, match="regular file"):
        output.check_output_path(tmp_path, [source])
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="symbolic link"):
        output.check_output_path(alias, [source])


def test_export_and_document_id_keep_number_spelling_and_quoted_text():
    transport = importlib.import_module(f"{PACKAGE}.models.ElasticsearchUtils")
    helper = transport.ElasticsearchUtils.__new__(transport.ElasticsearchUtils)
    record = {"z": '1e16, "2e17" \\3e18]', "a": [1e16, -1.25e100, 1e-6, -0.0]}
    numbers = b"[1e+16,-1.25e+100,1e-6,-0.0]"
    text = json.dumps(record["z"]).encode()
    compact = b'{"z":' + text + b',"a":' + numbers + b"}"
    canonical = b'{"a":' + numbers + b',"z":' + text + b"}"
    assert output.encode_record(record, "jsonl") == compact + b"\n"
    assert helper.calc_hash(record) == sha1(canonical).hexdigest()
    assert helper.calc_hash(dict(reversed(record.items()))) == helper.calc_hash(record)
