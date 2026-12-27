"""Parallel exports must produce the same bytes and recovery status as serial ones."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from test_native_truncation import declared_log


def export(source, output_format, *options, status=0, size=1):
    output = source.with_suffix(f".{output_format}")
    output.write_bytes(b"previous output")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from evtx2es.views.Evtx2jsonView import entry_point; entry_point()",
            str(source), "-q", "-s", str(size), "--format", output_format,
            "-o", str(output), *options,
        ],
        env={**os.environ, "PYTHON_CPU_COUNT": "2"},
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == status, result.stderr
    assert not list(output.parent.glob(f".{output.name}.*.tmp"))
    return output.read_bytes(), result.stderr


@pytest.mark.parametrize("output_format", ["json", "jsonl", "ndjson"])
def test_parallel_export_keeps_bytes_and_worker_diagnostics(tmp_path, output_format):
    fixture = Path(__file__).resolve().parents[1] / ".github/status_fixture.py"
    source = runpy.run_path(str(fixture))["create_artifact"](
        tmp_path, field_name="ProcessId", values=[0, "１２３", "0x10"]
    )
    serial, _ = export(source, output_format, status=1)
    payload, errors = export(source, output_format, "-m", status=1, size=2)
    assert payload == serial
    assert b"invalid ProcessId" in errors
    logs = (
        json.loads(payload)
        if output_format == "json"
        else [json.loads(line) for line in payload.splitlines()]
    )
    assert [doc["winlog"]["record_id"] for doc in logs] == [1, 2, 3]
    assert logs[1]["winlog"]["event_data_original"]["ProcessId"] == "１２３"


@pytest.mark.parametrize("output_format", ["json", "jsonl"])
def test_parallel_export_distinguishes_empty_and_truncated(tmp_path, output_format):
    source = tmp_path / "header.evtx"
    source.write_bytes(declared_log(next_id=1, chunks=1)[:4096])
    empty, _ = export(source, output_format, "-m")
    assert empty == (b"[]" if output_format == "json" else b"")

    source.write_bytes(declared_log(next_id=227135, chunks=2)[:4096])
    unchanged, errors = export(source, output_format, "-m", status=1)
    assert b"Truncated EVTX" in errors
    assert unchanged == b"previous output"


def test_parallel_encoding_failure_preserves_previous_output(tmp_path, monkeypatch):
    from evtx2es.presenters import SingleFileOutput
    from evtx2es.presenters.Evtx2jsonPresenter import Evtx2jsonPresenter

    source = tmp_path / "sample.evtx"
    source.write_bytes(declared_log(next_id=227129, chunks=1))
    output = tmp_path / "records.json"
    output.write_bytes(b"previous output")
    presenter = Evtx2jsonPresenter(
        source, output, is_quiet=True, multiprocess=True, additional_tags=["\ud800"]
    )

    # Spawned workers load their own encoder. The writer must receive bytes.
    def unexpected(*args, **kwargs):
        pytest.fail("writer attempted to encode worker records")

    monkeypatch.setattr(SingleFileOutput, "encode_record", unexpected)
    with pytest.raises(UnicodeEncodeError):
        presenter.export_json()
    assert output.read_bytes() == b"previous output"
    assert not list(tmp_path.glob(".records.json.*.tmp"))
