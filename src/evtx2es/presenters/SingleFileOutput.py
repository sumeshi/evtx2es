"""Stream a single export and publish only complete or recovered output."""

from contextlib import closing, ExitStack, nullcontext
from pathlib import Path
from tempfile import NamedTemporaryFile

from tqdm import tqdm

from ..models.ExtractionUtils import PartialExtractionError
from .JsonOutput import array_end, encode_record, publish_output


def export_records(path: Path, output_format: str, records, check_output, quiet: bool):
    """Own a lazy chunk generator. Recheck aliases after the last chunk."""
    partial = None
    count = 0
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
                        for record in chunk:
                            output.write(
                                encode_record(record, output_format, count == 0)
                            )
                            count += 1
                        output.flush()
                except PartialExtractionError as error:
                    if count == 0:
                        raise
                    partial = error
            if output_format == "json":
                output.write(array_end(count > 0))
        check_output()
        publish_output(temporary, path)
    if partial is not None:
        raise partial
