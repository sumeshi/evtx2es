"""Stream a single export and publish only complete or recovered output."""

from contextlib import closing, ExitStack, nullcontext
from pathlib import Path
from tempfile import NamedTemporaryFile

from tqdm import tqdm

from ..models.ExtractionUtils import PartialExtractionError
from .JsonOutput import array_end, encode_record, publish_output


def encode_chunk(records, *, output_format: str) -> bytes:
    """Encode in a worker. Only the writer knows which nonempty chunk comes first."""
    return b"".join(encode_record(record, output_format) for record in records)


def _write_encoded(output, chunk, output_format, first):
    if output_format == "json" and first:
        # Replace the initial comma without copying the whole buffer.
        output.write(b"[")
        output.write(memoryview(chunk)[1:])
    else:
        output.write(chunk)


def export_records(path: Path, output_format: str, records, check_output, quiet: bool):
    """Own a lazy chunk generator. Recheck aliases after the last chunk."""
    partial = None
    written = False
    with ExitStack() as stack:
        check_output()
        with NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            stack.callback(temporary.unlink, missing_ok=True)
            with (
                closing(records),
                nullcontext(records) if quiet else tqdm(records) as progress,
            ):
                try:
                    for chunk in progress:
                        if isinstance(chunk, bytes):
                            if chunk:
                                _write_encoded(output, chunk, output_format, not written)
                                written = True
                        else:
                            for record in chunk:
                                output.write(
                                    encode_record(record, output_format, not written)
                                )
                                written = True
                        output.flush()
                except PartialExtractionError as error:
                    if not written:
                        raise
                    partial = error
            if output_format == "json":
                output.write(array_end(written))
        check_output()
        publish_output(temporary, path)
    if partial is not None:
        raise partial
