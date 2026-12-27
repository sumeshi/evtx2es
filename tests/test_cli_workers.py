"""Run the command lines up to, but not including, evidence parsing."""

import importlib
from pathlib import Path
import sys

import pytest


PACKAGE = next(
    path.name
    for path in (Path(__file__).resolve().parents[1] / "src").iterdir()
    if (path / "models" / "MultiprocessingUtils.py").is_file()
)
utils = importlib.import_module(f"{PACKAGE}.models.MultiprocessingUtils")
THRESHOLD = {"evtx2es": 16 * 1024**2, "mft2es": 8 * 1024**2, "prefetch2es": 256}[PACKAGE]


def run_command(monkeypatch, tmp_path, size, *args, es=False):
    command = PACKAGE if es else PACKAGE.replace("2es", "2json")
    label = command.capitalize()
    module = importlib.import_module(f"{PACKAGE}.views.{label}View")
    source = tmp_path / "input.evtx"
    if PACKAGE == "prefetch2es":
        # Input enumeration has already resolved and deduplicated these paths.
        files = [tmp_path / f"{i}.pf" for i in range(size)]
        monkeypatch.setattr(module, "get_prefetch_files", lambda *a: files)
    else:
        with source.open("wb") as f:
            f.truncate(size)

    observed = []

    class Presenter:
        def __init__(self, **options):
            observed.append(options["workers"])

        def export_json(self):
            pass

        bulk_import = export_json

    monkeypatch.setattr(module, label + "Presenter", Presenter)
    monkeypatch.setattr(utils, "available_cpus", lambda: 8)
    monkeypatch.setattr(sys, "argv", [command, str(source), "-q", *args])
    module.entry_point()
    assert len(observed) == 1
    return observed[0]


def test_auto_selects_large_json_exports_only(tmp_path, monkeypatch):
    assert run_command(monkeypatch, tmp_path, THRESHOLD - 1) == 1
    assert run_command(monkeypatch, tmp_path, THRESHOLD) == 4
    assert run_command(monkeypatch, tmp_path, THRESHOLD, es=True) == 1
    if PACKAGE != "prefetch2es":
        assert run_command(monkeypatch, tmp_path, THRESHOLD, "-s", "1") == 1
    if PACKAGE == "mft2es":
        assert run_command(monkeypatch, tmp_path, THRESHOLD, "--no-timeline") == 1


@pytest.mark.parametrize("es", [True, False])
def test_cli_overrides_and_positive_worker_count(tmp_path, monkeypatch, es):
    assert run_command(monkeypatch, tmp_path, 10, "-m", es=es) == 4
    assert run_command(monkeypatch, tmp_path, 10, "-j", "3", es=es) == 3
    assert run_command(monkeypatch, tmp_path, THRESHOLD, "-m", "--workers=1", es=es) == 1
    for flag in ("-M", "--no-multiprocess"):
        assert run_command(monkeypatch, tmp_path, THRESHOLD, flag, es=es) == 1
    assert run_command(
        monkeypatch, tmp_path, THRESHOLD, "--no-multiprocess", "-j1", es=es
    ) == 1
    for invalid in ["0", "-2", "1.5", "bad"]:
        with pytest.raises(SystemExit) as error:
            run_command(monkeypatch, tmp_path, 10, "-j", invalid, es=es)
        assert error.value.code == 2


@pytest.mark.parametrize("es", [True, False])
@pytest.mark.parametrize("flags", [
    ["-m", "-M"],
    ["-M", "-j2"],
    ["-m", "--no-multiprocess"],
    ["--no-multiprocess", "--multiprocess"],
    ["--no-multiprocess", "-j", "2"],
    ["--workers=3", "--no-multiprocess"],
])
def test_reject_conflicting_modes_before_reading_inputs(monkeypatch, tmp_path, es, flags):
    with pytest.raises(SystemExit) as error:
        run_command(monkeypatch, tmp_path, 10, *flags, es=es)
    assert error.value.code == 2
