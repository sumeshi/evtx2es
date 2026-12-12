"""Behavior shared by the four artifact command lines."""

import importlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

PACKAGE = next(
    path.name
    for path in (Path(__file__).resolve().parents[1] / "src").iterdir()
    if (path / "__about__.py").is_file()
)
BaseView = importlib.import_module(f"{PACKAGE}.views.BaseView").BaseView


class View(BaseView):
    def define_options(self):
        pass


def test_common_options_and_tag_parsing():
    view = View()
    view.args = view.parser.parse_args(
        ["--size", "7", "--tags", "one, two,,one", "--quiet"]
    )
    assert view.args.size == 7
    assert view.args.quiet is True
    assert view.parse_tags() == ["one", "two", "one"]
    assert View().parser.parse_args([]).size == 500


@pytest.mark.parametrize("size", ["0", "-1", "abc"])
def test_common_size_validation(size):
    with pytest.raises(SystemExit) as raised:
        View().parser.parse_args(["--size", size])
    assert raised.value.code == 2


def test_multiprocessing_option_follows_artifact_capability():
    view = View()
    if view.supports_multiprocessing:
        assert view.parser.parse_args(["--multiprocess"]).multiprocess is True
    else:
        with pytest.raises(SystemExit) as raised:
            view.parser.parse_args(["--multiprocess"])
        assert raised.value.code == 2


def test_frozen_helper_dispatch_rejects_arbitrary_code(tmp_path):
    marker = tmp_path / "executed"
    command = (
        "from multiprocessing.spawn import spawn_main\n"
        f"open({str(marker)!r}, 'w').close()"
    )
    assert BaseView._dispatch_python_command(command) is False
    assert not marker.exists()


def test_frozen_resource_tracker_dispatch(monkeypatch):
    called = []
    tracker = SimpleNamespace(main=called.append)
    monkeypatch.setattr(importlib, "import_module", lambda name: tracker)
    assert (
        BaseView._dispatch_python_command(
            "from multiprocessing.resource_tracker import main\nmain(3)"
        )
        is True
    )
    assert called == [3]


def test_entry_point_initializes_multiprocessing_before_view(monkeypatch):
    import multiprocessing

    called = []
    monkeypatch.setattr(sys, "argv", [PACKAGE])
    monkeypatch.setattr(
        multiprocessing, "freeze_support", lambda: called.append("freeze")
    )

    class Command:
        def run(self):
            called.append("run")

    BaseView.run_entry_point(Command)
    assert called == ["freeze", "run"]


@pytest.mark.parametrize("custom", [False, True])
def test_api_and_cli_use_same_elasticsearch_options(tmp_path, monkeypatch, custom):
    api = importlib.import_module(PACKAGE)
    view_name = PACKAGE.capitalize() + "View"
    view = importlib.import_module(f"{PACKAGE}.views.{view_name}")
    presenter = importlib.import_module(
        f"{PACKAGE}.presenters.{PACKAGE.capitalize()}Presenter"
    )
    captured = []

    class Client:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        def close(self):
            pass

    monkeypatch.setattr(presenter, "ElasticsearchUtils", Client)
    monkeypatch.setattr(
        getattr(presenter, PACKAGE.capitalize() + "Presenter"),
        PACKAGE,
        lambda self: iter(()),
    )
    source = tmp_path / "sample"
    argv = [PACKAGE, str(source)]
    kwargs = {}
    if custom:
        argv += [
            "--host",
            "es.local",
            "--port",
            "9243",
            "--scheme",
            "https",
            "--ca-certs",
            "ca.pem",
            "--login",
            "analyst",
            "--pwd",
            "test",
        ]
        kwargs = dict(
            host="es.local",
            port=9243,
            scheme="https",
            ca_certs="ca.pem",
            login="analyst",
            pwd="test",
        )
    monkeypatch.setattr(sys, "argv", argv)
    options = getattr(view, view_name)()._elasticsearch_options()
    getattr(api, PACKAGE)(str(source), **kwargs)
    assert options.pop("index") == PACKAGE
    assert options.pop("pipeline") == ""
    assert options["verify_certs"] is True
    assert options["ca_certs"] == ("ca.pem" if custom else None)
    assert all(options[key] == value for key, value in kwargs.items())
    options["hostname"] = options.pop("host")
    assert captured == [options]
