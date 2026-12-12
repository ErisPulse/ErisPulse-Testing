"""conformance CLI 契约自测（离线，绿 / 红两路）"""

from __future__ import annotations

from argparse import ArgumentParser, Namespace
from typing import Any

import pytest

from ErisPulse_Testing.conformance import _entrypoints as entrypoints_mod
from ErisPulse_Testing.conformance import assert_cli_contract
from ErisPulse_Testing.conformance import cli as cli_mod


class FakeEntryPoint:
    """最小入口点桩"""

    def __init__(self, name: str, obj: Any):
        self.name = name
        self._obj = obj

    def load(self) -> Any:
        return self._obj


@pytest.fixture
def fake_cli_entry_points(monkeypatch):
    """注入 fake CLI 扩展入口点"""

    def _install(mapping: dict[str, Any]) -> None:
        def _fake(_group: str):
            return [FakeEntryPoint(name, obj) for name, obj in mapping.items()]

        monkeypatch.setattr(cli_mod, "entry_points_for_group", _fake)
        monkeypatch.setattr(entrypoints_mod, "entry_points_for_group", _fake)

    return _install


def _command_base():
    from ErisPulse.CLI.base import Command

    return Command


def _good_command_class():
    command_base = _command_base()

    class GoodCommand(command_base):
        name = "conformance-good"
        description = "conformance self-test command"

        def add_arguments(self, parser: ArgumentParser) -> None:
            parser.add_argument("--name", default="world")

        def execute(self, args: Namespace) -> None:
            print(f"hello {args.name}")

    return GoodCommand


def test_root_help_exit_code():
    report = assert_cli_contract([], check_help=True)
    assert report.ok
    assert any(item.name == "cli.help.root" and item.status == "pass" for item in report.checks)
    assert any(
        item.name == "cli.unknown_command" and item.status == "pass" for item in report.checks
    )


def test_good_cli_entry_point(fake_cli_entry_points):
    fake_cli_entry_points({"conformance-good": _good_command_class()})
    report = assert_cli_contract(check_help=False)
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert "entry_points.loadable" in passed
    assert "cli.command.conformance-good.name" in passed
    assert "cli.command.conformance-good.help" in passed
    assert "cli.command.conformance-good.execute" in passed


def test_class_target_is_validated(fake_cli_entry_points):
    fake_cli_entry_points({})
    report = assert_cli_contract([_good_command_class()], check_help=False)
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert "cli.command.conformance-good.name" in passed


def test_import_path_target(tmp_path, monkeypatch):
    module_path = tmp_path / "conf_cli_probe_mod.py"
    module_path.write_text(
        """
from argparse import ArgumentParser, Namespace

from ErisPulse.CLI.base import Command


class ProbeCommand(Command):
    name = "conf-probe"
    description = "probe command"

    def add_arguments(self, parser: ArgumentParser) -> None:
        return None

    def execute(self, args: Namespace) -> None:
        return None
""",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(cli_mod, "entry_points_for_group", lambda _group: [])
    report = assert_cli_contract(
        [f"{module_path.stem}:ProbeCommand"], check_help=False
    )
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert "cli.command.conf-probe.name" in passed


def test_bad_cli_command_is_reported(fake_cli_entry_points):
    command_base = _command_base()

    class BadCommand(command_base):
        name = ""
        description = ""

        def add_arguments(self, parser: ArgumentParser) -> None:
            return None

        def execute(self, args: Namespace) -> None:
            return None

    fake_cli_entry_points({"bad": BadCommand})
    with pytest.raises(AssertionError) as caught:
        assert_cli_contract(check_help=False)
    message = str(caught.value)
    assert "cli.command.bad.name" in message
    assert "cli.command.bad.help" in message


def test_wrong_execute_signature_is_reported(fake_cli_entry_points):
    command_base = _command_base()

    class NoArgsCommand(command_base):
        name = "no-args"
        description = "execute without args"

        def add_arguments(self, parser: ArgumentParser) -> None:
            return None

        def execute(self) -> None:
            return None

    fake_cli_entry_points({"no-args": NoArgsCommand})
    with pytest.raises(AssertionError) as caught:
        assert_cli_contract(check_help=False)
    assert "cli.command.no-args.execute" in str(caught.value)


def test_missing_entry_point_is_reported(fake_cli_entry_points):
    fake_cli_entry_points({"good": _good_command_class})
    with pytest.raises(AssertionError) as caught:
        assert_cli_contract(["does-not-exist"], check_help=False)
    assert "entry_points.present" in str(caught.value)


def test_entry_point_without_command_is_reported(fake_cli_entry_points):
    fake_cli_entry_points({"plain": object()})
    with pytest.raises(AssertionError) as caught:
        assert_cli_contract(check_help=False)
    assert "entry_points.loadable" in str(caught.value)
