# coding: utf-8
import sys

from evtx2es.models.MultiprocessingUtils import multiprocessing_message
from evtx2es.models.Evtx2es import PartialExtractionError
from evtx2es.views.BaseView import BaseView
from evtx2es.presenters.Evtx2jsonPresenter import Evtx2jsonPresenter


class Evtx2jsonView(BaseView):

    def __init__(self):
        super().__init__()
        self.define_options()
        self.args = self.parser.parse_args()

    def define_options(self):
        self._define_json_options()
        self.parser.add_argument(
            "evtx_file", type=str, help="Input Windows Event Log file."
        )

    def run(self):
        try:
            shift, additional_tags = self.get_shift_and_tags()

            self.log(f"Converting {self.args.evtx_file}.", self.args.quiet)

            if self.args.multiprocess:
                self.log(multiprocessing_message(), self.args.quiet)

            Evtx2jsonPresenter(
                input_path=self.args.evtx_file,
                output_path=self.args.output_file,
                shift=shift,
                is_quiet=self.args.quiet,
                multiprocess=self.args.multiprocess,
                chunk_size=int(self.args.size),
                additional_tags=additional_tags,
                output_format=self.args.format,
            ).export_json()
        except Exception as error:
            if isinstance(error, PartialExtractionError):
                details = "; ".join(
                    f"{item['source_file']}: {item['error']}"
                    for item in error.diagnostics
                )
                print(f"Error: {details}", file=sys.stderr)
            else:
                print(f"Error: {error}", file=sys.stderr)
            raise SystemExit(1) from None

        self.log("Conversion completed successfully.", self.args.quiet)


def entry_point():
    from evtx2es.views.BaseView import BaseView
    BaseView.run_entry_point(Evtx2jsonView)


if __name__ == "__main__":
    entry_point()
