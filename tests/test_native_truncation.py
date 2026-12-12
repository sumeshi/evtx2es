"""Verify tail recovery against the native EVTX reader and JSON exporter."""

import json
from pathlib import Path
import struct
import sys
import zlib

from evtx import PyEvtxParser
import pytest

from evtx2es import PartialExtractionError, evtx2json
from evtx2es.views.Evtx2jsonView import entry_point

FIXTURE = Path(__file__).parents[1] / ".github/fixtures/security-three-records.bin"


def declared_log(*, next_id, chunks):
    # Give the sample a clean file header declaring the specified tail.
    data = bytearray(FIXTURE.read_bytes())
    struct.pack_into("<QQ", data, 16, chunks - 1, next_id)
    struct.pack_into("<H", data, 42, chunks)
    struct.pack_into("<I", data, 124, zlib.crc32(data[:120]))
    return data


@pytest.mark.parametrize("multiprocess", [False, True])
def test_missing_used_chunk_retains_earlier_records(tmp_path, multiprocess):
    source = tmp_path / "truncated.evtx"
    source.write_bytes(declared_log(next_id=227135, chunks=2))
    assert PyEvtxParser(source).header.checksum_valid
    with pytest.raises(PartialExtractionError) as caught:
        evtx2json(str(source), multiprocess=multiprocess)

    assert [r["winlog"]["record_id"] for r in caught.value.records] == [
        227126,
        227127,
        227128,
    ]
    (diagnostic,) = caught.value.diagnostics
    assert "227134" in diagnostic["error"] and "227128" in diagnostic["error"]


@pytest.mark.parametrize("header_only", [False, True])
def test_truncated_cli_publishes_only_if_any_recovered(
    tmp_path, monkeypatch, capsys, header_only
):
    source = tmp_path / "truncated.evtx"
    target = source.with_suffix(".jsonl")
    data = declared_log(next_id=227135, chunks=2)
    source.write_bytes(data[:4096] if header_only else data)
    target.write_bytes(b"prior output")
    monkeypatch.setattr(
        sys, "argv", ["evtx2json", "-q", "--format", "jsonl", str(source)]
    )
    with pytest.raises(SystemExit) as caught:
        entry_point()
    assert caught.value.code == 1
    assert "Truncated EVTX" in capsys.readouterr().err
    if header_only:
        assert target.read_bytes() == b"prior output"
    else:
        lines = target.read_bytes().splitlines()
        assert [json.loads(line)["winlog"]["record_id"] for line in lines] == [
            227126,
            227127,
            227128,
        ]


def test_end_of_used_space_excludes_padding_but_includes_record_trailer(tmp_path):
    source = tmp_path / "short.evtx"
    data = FIXTURE.read_bytes()
    (chunk,) = PyEvtxParser(FIXTURE).chunks()
    used = chunk.offset + chunk.free_space_offset
    source.write_bytes(data[:used])
    assert len(evtx2json(str(source))) == 3
    # The parser can decode all records even if the final size marker is gone.
    source.write_bytes(data[: used - 4])
    with pytest.raises(PartialExtractionError) as caught:
        evtx2json(str(source))
    assert len(caught.value.records) == 3
    assert "Truncated EVTX" in caught.value.diagnostics[0]["error"]


def test_missing_unused_chunk_and_genuinely_empty_log_succeed(tmp_path):
    source = tmp_path / "short.evtx"
    source.write_bytes(declared_log(next_id=227129, chunks=2))
    assert len(evtx2json(str(source))) == 3
    source.write_bytes(declared_log(next_id=1, chunks=1)[:4096])
    assert evtx2json(str(source)) == []


@pytest.mark.parametrize("offset", [120, 124], ids=["dirty", "invalid-checksum"])
def test_unreliable_file_header_cannot_establish_record_loss(tmp_path, offset):
    source = tmp_path / "short.evtx"
    data = declared_log(next_id=227135, chunks=2)
    data[offset] ^= 1
    source.write_bytes(data)
    assert len(evtx2json(str(source))) == 3
