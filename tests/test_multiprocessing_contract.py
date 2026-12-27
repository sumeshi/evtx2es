"""Shared process contracts: lazy owner-thread input and ordered bounded work."""

import importlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import subprocess
import sys
import threading

import pytest

PACKAGE = next(
    path.name
    for path in (Path(__file__).resolve().parents[1] / "src").iterdir()
    if (path / "models" / "MultiprocessingUtils.py").is_file()
)
shared = importlib.import_module(f"{PACKAGE}.models.MultiprocessingUtils")


def test_ordered_work_consumes_native_style_input_lazily_on_owner_thread():
    owner = threading.get_ident()
    consumed = []
    second_finished = threading.Event()

    def items():
        for value in range(12):
            assert threading.get_ident() == owner
            consumed.append(value)
            yield value

    def process(value):
        assert threading.get_ident() != owner
        if value == 0:
            assert second_finished.wait(timeout=5)
        elif value == 1:
            second_finished.set()
        return value

    with ThreadPoolExecutor(2) as pool:
        results = shared.ordered_pool_results(pool, process, items(), 4)
        assert consumed == []
        assert next(results) == 0
        assert consumed == [0, 1, 2, 3]
        assert [0, *results] == list(range(12))


def test_unexpected_task_error_is_raised_in_input_order():
    def process(value):
        if value == 1:
            raise RuntimeError("task failed")
        return value

    with ThreadPoolExecutor(2) as pool:
        results = shared.ordered_pool_results(pool, process, range(6), 4)
        try:
            assert next(results) == 0
            with pytest.raises(RuntimeError, match="task failed"):
                next(results)
        finally:
            results.close()


@pytest.mark.parametrize("max_pending", [0, -1, False, 1.5, None])
def test_invalid_pending_bound_fails_before_inputs_are_consumed(max_pending):
    def items():
        pytest.fail("invalid bound consumed the input")
        yield None

    with pytest.raises(ValueError, match="max_pending"):
        next(shared.ordered_pool_results(None, None, items(), max_pending))


def test_abrupt_worker_exit_fails_instead_of_waiting_forever():
    # Bound the test process, not the production task. os._exit is importable
    # under spawn and exits before returning anything to the result queue.
    probe = f"""
import multiprocessing as mp
import os
from concurrent.futures.process import BrokenProcessPool
from {PACKAGE}.models.MultiprocessingUtils import SafeMultiprocessingMixin

class Runner(SafeMultiprocessingMixin):
    @staticmethod
    def get_multiprocessing_context():
        return mp.get_context("spawn")

try:
    with Runner().process_results(os._exit, [7], max_workers=1) as results:
        list(results)
except BrokenProcessPool:
    assert not mp.active_children()
    print("worker failure detected")
else:
    raise AssertionError("missing worker failure")
"""
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr
    assert "worker failure detected" in result.stdout


def test_windows_worker_limit_and_cli_agree(monkeypatch):
    monkeypatch.setattr(shared.sys, "platform", "win32")
    monkeypatch.setattr(shared.mp, "cpu_count", lambda: 128)
    assert shared.worker_limit(128) == 61
    assert shared.worker_limit(128, 3) == 3
    assert "up to 61 workers" in shared.multiprocessing_message()
    assert "up to 3 workers" in shared.multiprocessing_message(3)
    assert "serially" in shared.multiprocessing_message(1)


def test_worker_selection_respects_affinity_and_explicit_precedence(monkeypatch):
    monkeypatch.setattr(shared.mp, "cpu_count", lambda: 32)
    monkeypatch.setattr(shared.os, "sched_getaffinity", lambda pid: set(range(8)), raising=False)
    assert shared.cli_workers(None, False) == 1
    assert shared.cli_workers(None, False, auto=True) == 4
    assert shared.cli_workers(None, True) == 4
    assert shared.cli_workers(1, True, auto=True) == 1
    assert shared.cli_workers(3, False) == 3
    assert shared.cli_workers(20, True) == 8
    monkeypatch.setattr(shared.mp, "cpu_count", lambda: 1)
    assert shared.cli_workers(None, False, auto=True) == 1


def test_forced_serial_never_probes_the_worker_environment(monkeypatch):
    monkeypatch.setattr(shared, "available_cpus", lambda: pytest.fail("CPU probe"))
    assert shared.cli_workers(1, False, auto=True) == 1
    assert shared.cli_workers(1, True) == 1


def test_worker_cap_is_per_parser_and_obeys_input_limit(monkeypatch):
    sizes = []

    def factory(*, max_workers, mp_context):
        sizes.append(max_workers)
        return ThreadPoolExecutor(max_workers)

    monkeypatch.setattr(shared, "ProcessPoolExecutor", factory)
    monkeypatch.setattr(shared.mp, "cpu_count", lambda: 8)
    first = shared.SafeMultiprocessingMixin()
    second = shared.SafeMultiprocessingMixin()
    first.worker_cap = 3
    for runner, limit in [(first, None), (first, 2), (second, None)]:
        with runner.process_results(abs, [-3, 4], max_workers=limit) as results:
            assert list(results) == [3, 4]
    assert sizes == [3, 2, 8]


def test_export_without_worker_support(tmp_path, monkeypatch, capsys):
    """A failed pool must not publish output or prevent a forced serial run."""
    fixture = runpy.run_path(str(Path(__file__).parents[1] / ".github/artifact_fixture.py"))
    source = fixture["create_artifact"](tmp_path / "input")
    paths = [source]
    if PACKAGE == "prefetch2es":
        fixture["create_artifact"](source.parent / "other")
        paths = [source.parent]
    if PACKAGE == "reg2es":
        paths.append(fixture["create_artifact"](tmp_path / "other"))
    destination = tmp_path / "events.jsonl"
    destination.write_bytes(b"previous export")
    command = fixture["JSON_COMMAND"]
    view = importlib.import_module(f"{PACKAGE}.views.{command.capitalize()}View")

    def run(*flags):
        argv = [
            command, *map(str, paths), *fixture["CLI_ARGS"], "-q",
            "--format", "jsonl", "-o", str(destination), *flags,
        ]
        monkeypatch.setattr(sys, "argv", argv)
        view.entry_point()

    def unavailable(**kwargs):
        raise PermissionError("worker creation denied")

    monkeypatch.setattr(shared, "available_cpus", lambda: 2)
    monkeypatch.setattr(shared, "ProcessPoolExecutor", unavailable)
    with pytest.raises(SystemExit) as error:
        run("-m")
    assert error.value.code == 1
    assert "worker creation denied" in capsys.readouterr().err
    assert destination.read_bytes() == b"previous export"
    assert not list(tmp_path.glob(".events.jsonl.*.tmp"))

    run("--no-multiprocess")
    serial = destination.read_bytes()
    assert serial.startswith(b"{")
    for flags in [("-M",), ("-j", "1")]:
        run(*flags)
        assert destination.read_bytes() == serial
