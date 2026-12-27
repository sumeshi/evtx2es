# coding: utf-8
from contextlib import closing
from functools import partial
from datetime import timedelta
from itertools import chain
from pathlib import Path
from typing import List, Union, Optional, Sequence

from .JsonOutput import check_output_path, output_suffix
from .SingleFileOutput import encode_chunk, export_records
from evtx2es.models.Evtx2es import (
    Evtx2es,
    PartialExtractionError,
    normalize_shift,
    validate_chunk_size,
)
from tqdm import tqdm


class Evtx2jsonPresenter:
    def __init__(
        self,
        input_path: str,
        output_path: str,
        shift: Union[str, timedelta, None] = "0",
        is_quiet: bool = False,
        multiprocess: bool = False,
        chunk_size: int = 500,
        additional_tags: Optional[Union[str, Sequence[str]]] = None,
        output_format: str = "json",
        workers: int | None = None,
    ):
        validate_chunk_size(chunk_size)
        suffix = output_suffix(output_format)
        self.output_format = output_format
        self.input_path = Path(input_path).resolve()
        self.output_path = (
            Path(output_path) if output_path else self.input_path.with_suffix(suffix)
        )
        self.shift = normalize_shift(shift)
        self.is_quiet = is_quiet
        self.workers = workers
        self.multiprocess = multiprocess if workers is None else workers > 1
        self.chunk_size = chunk_size
        self.additional_tags = additional_tags
        self.parse_diagnostics = []

    def evtx2json(self) -> List[dict]:
        r = Evtx2es(self.input_path)
        r.worker_cap = self.workers
        records = None
        progress = None
        try:
            records = r.gen_records(
                self.shift,
                self.multiprocess,
                self.chunk_size,
                self.additional_tags,
            )
            progress = records if self.is_quiet else tqdm(records)
            buffer: List[dict] = list(chain.from_iterable(progress))
            self.parse_diagnostics = r.diagnostics
            return buffer
        finally:
            try:
                if progress is not None and progress is not records:
                    progress.close()
            finally:
                try:
                    if records is not None:
                        records.close()
                finally:
                    r.close()

    def export_json(self) -> None:
        self.parse_diagnostics = []
        export_records(
            self.output_path,
            self.output_format,
            self._chunks(),
            partial(check_output_path, self.output_path, [self.input_path]),
            self.is_quiet,
        )

    def _chunks(self):
        with closing(Evtx2es(self.input_path)) as parser:
            parser.worker_cap = self.workers
            options = {}
            if self.multiprocess:
                options["worker_collect"] = partial(
                    encode_chunk, output_format=self.output_format
                )
            yield from parser.gen_records(
                self.shift, self.multiprocess, self.chunk_size, self.additional_tags,
                **options,
            )
            self.parse_diagnostics = parser.diagnostics
            if self.parse_diagnostics:
                raise PartialExtractionError(self.parse_diagnostics)
