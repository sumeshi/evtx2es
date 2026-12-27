"""Process setup and bounded, ordered task submission shared by the tools."""

from collections import deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
import multiprocessing as mp
import os
import sys


class SafeMultiprocessingMixin:
    """Choose the process context and CPU fallback consistently."""

    # An optional per-parser cap. The Python API keeps its original defaults.
    worker_cap: int | None = None

    @staticmethod
    def get_multiprocessing_context() -> mp.context.BaseContext:
        if sys.version_info >= (3, 13) or "pytest" in sys.modules:
            try:
                return mp.get_context("spawn")
            except RuntimeError:
                return mp.get_context()
        return mp.get_context()

    @staticmethod
    def get_cpu_count() -> int:
        try:
            return mp.cpu_count()
        except NotImplementedError:
            return os.cpu_count() or 1

    @contextmanager
    def process_results(self, process, items, *, max_workers=None):
        """Keep the executor alive only while the caller consumes results."""
        workers = worker_limit(self.get_cpu_count(), self.worker_cap)
        workers = worker_limit(workers, max_workers)
        # Unlike multiprocessing.Pool, the executor fails outstanding futures
        # with BrokenProcessPool when a worker exits without returning a result.
        with ProcessPoolExecutor(
            max_workers=workers, mp_context=self.get_multiprocessing_context()
        ) as executor:
            yield ordered_pool_results(executor, process, items, workers * 2)


def worker_limit(cpu_count: int, max_workers: int | None = None) -> int:
    """Apply input and platform limits to the executor and CLI alike."""
    workers = max(1, cpu_count)
    if max_workers is not None:
        workers = min(workers, max_workers)
    if sys.platform == "win32":
        # ProcessPoolExecutor uses WaitForMultipleObjects on Windows.
        workers = min(workers, 61)
    return workers


def available_cpus() -> int:
    """Respect CPU affinity on older Python and interpreter CPU overrides."""
    cpus = SafeMultiprocessingMixin.get_cpu_count()
    try:
        cpus = min(cpus, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        pass
    return max(1, cpus)


def automatic_workers() -> int:
    """Bound memory use and process startup even on large hosts."""
    return min(4, available_cpus())


def cli_workers(requested: int | None, force: bool, *, auto: bool = False) -> int:
    """Resolve CLI options. One means run on the caller, without a pool."""
    if requested == 1:
        return 1
    if requested is not None:
        return worker_limit(available_cpus(), requested)
    if force or auto:
        return automatic_workers()
    return 1


def multiprocessing_message(max_workers: int | None = None) -> str:
    if max_workers == 0:
        return "No input files to process."
    if max_workers == 1:
        return "One input file; processing serially."
    workers = worker_limit(SafeMultiprocessingMixin.get_cpu_count(), max_workers)
    return f"Multiprocessing enabled (up to {workers} workers)."


def ordered_pool_results(executor, process, items, max_pending):
    """Consume inputs on the caller thread and yield at most bounded FIFO work.

    The caller owns the executor and its lifetime. Only materialized items are sent
    to workers; native iterators stay on the thread that advances this iterator.
    """
    if type(max_pending) is not int or max_pending <= 0:
        raise ValueError("max_pending must be a positive integer")
    pending = deque()
    for item in items:
        pending.append(executor.submit(process, item))
        if len(pending) >= max_pending:
            yield pending.popleft().result()
    while pending:
        yield pending.popleft().result()
