"""Check package exports in a fresh process, before pytest imports the ES client."""

from pathlib import Path
import runpy
import subprocess
import sys


def test_json_api_and_cli_defer_elasticsearch_until_presenter_access(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / ".github/artifact_fixture.py"
    source = runpy.run_path(str(fixture))["create_artifact"](tmp_path)
    output = tmp_path / "records.json"
    probe = """
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import evtx2es as api
from evtx2es.views.Evtx2jsonView import entry_point

assert "Evtx2esPresenter" in dir(api)
assert not hasattr(api, "MissingPresenter")
records = api.evtx2json(sys.argv[1])
entry_point()
assert records and json.loads(Path(sys.argv[3]).read_bytes()) == records
assert "elasticsearch" not in sys.modules and "elastic_transport" not in sys.modules

# Block the real client even if the package-level override stops working.
with patch.dict(sys.modules, elasticsearch=None):
    api.Evtx2esPresenter = Mock()
    api.evtx2es(sys.argv[1])
    api.Evtx2esPresenter.return_value.bulk_import.assert_called_once_with()
    del api.Evtx2esPresenter
assert "elasticsearch" not in sys.modules

from evtx2es import *
assert Evtx2esPresenter is api.Evtx2esPresenter
from evtx2es import Evtx2esPresenter
from evtx2es.presenters.Evtx2esPresenter import Evtx2esPresenter as original
assert api.Evtx2esPresenter is Evtx2esPresenter is original
assert "elasticsearch" in sys.modules
"""
    subprocess.run(
        [sys.executable, "-c", probe, str(source), "-o", str(output), "-q"],
        check=True,
        timeout=30,
    )
