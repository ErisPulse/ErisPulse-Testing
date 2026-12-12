"""conformance 脚手架契约自测（离线，绿 / 红两路）"""

from __future__ import annotations

from pathlib import Path

import pytest

from ErisPulse_Testing._compat import create_types
from ErisPulse_Testing.conformance import (
    assert_scaffold_contract,
    epsdk_create,
    run_scaffold_checks,
)
from ErisPulse_Testing.conformance import scaffold as scaffold_mod

MODULE_ENTRY = ("erispulse.module", "ProbeModule", "confpkg:Main")
ADAPTER_ENTRY = ("erispulse.adapter", "ProbeAdapter", "confpkg:Adapter")
CLI_ENTRY = ("erispulse.cli.commands", "conf-probe", "confpkg:ProbeCommand")
DRIVER_ENTRY = ("erispulse.driver.storage", "probe_driver", "confpkg")


def _write_fake_project(
    workdir: Path,
    name: str,
    *,
    body: str,
    entry: tuple[str, str, str] | None,
) -> Path:
    """生成最小 hatchling 项目（可选声明入口点）"""
    project = workdir / name
    package = project / "confpkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(body, encoding="utf-8")
    entry_block = ""
    if entry is not None:
        group, entry_name, entry_value = entry
        entry_block = (
            f'\n[project.entry-points."{group}"]\n{entry_name} = "{entry_value}"\n'
        )
    (project / "pyproject.toml").write_text(
        f"""[project]
name = "ErisPulse-{name}"
version = "1.0.0"
description = "conformance scaffold probe"
requires-python = ">=3.10"
{entry_block}
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["confpkg"]
""",
        encoding="utf-8",
    )
    return project


def _fake_create(body: str, entry: tuple[str, str, str] | None):
    def _create(kind: str, name: str, workdir: Path) -> Path:
        return _write_fake_project(workdir, name, body=body, entry=entry)

    return _create


@pytest.fixture
def all_kinds_supported(monkeypatch):
    """跳过 SDK 类目探测，允许 fake 创建函数覆盖四类"""
    monkeypatch.setattr(scaffold_mod, "create_types", lambda: frozenset(scaffold_mod.KINDS))


def _has_storage_registry() -> bool:
    try:
        from ErisPulse.Core.storage import register_storage_backend  # noqa: F401

        return True
    except Exception:
        return False


MODULE_BODY = "class Main:\n    pass\n"
ADAPTER_BODY = 'class Adapter:\n    _platform = "conf"\n'
CLI_BODY = '''
from argparse import ArgumentParser, Namespace

from ErisPulse.CLI.base import Command


class ProbeCommand(Command):
    name = "conf-probe"
    description = "probe command"

    def add_arguments(self, parser: ArgumentParser) -> None:
        return None

    def execute(self, args: Namespace) -> None:
        return None
'''
DRIVER_BODY = '''
from ErisPulse.Core.storage import register_storage_backend


class ProbeStorage:
    pass


register_storage_backend("probe_driver", ProbeStorage)
'''


# ---- 绿路：假创建函数走完整 构建 → 安装 → 加载 ----


def test_module_scaffold_passes():
    pytest.importorskip("hatchling")
    report = assert_scaffold_contract(_fake_create(MODULE_BODY, MODULE_ENTRY), "module")
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert {"scaffold.create", "scaffold.build", "scaffold.install"} <= passed
    assert {"scaffold.entry_point", "scaffold.instantiate"} <= passed


def test_adapter_scaffold_passes():
    pytest.importorskip("hatchling")
    report = assert_scaffold_contract(_fake_create(ADAPTER_BODY, ADAPTER_ENTRY), "adapter")
    assert report.ok


def test_cli_scaffold_passes(all_kinds_supported):
    pytest.importorskip("hatchling")
    report = assert_scaffold_contract(_fake_create(CLI_BODY, CLI_ENTRY), "cli")
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert "scaffold.command_name" in passed


@pytest.mark.skipif(not _has_storage_registry(), reason="SDK 无存储后端注册表")
def test_driver_scaffold_passes(all_kinds_supported):
    pytest.importorskip("hatchling")
    report = assert_scaffold_contract(_fake_create(DRIVER_BODY, DRIVER_ENTRY), "driver")
    assert report.ok
    assert any(item.name == "scaffold.instantiate" for item in report.checks)


# ---- 红路：失败 / 跳过 ----


def test_create_failure_is_reported():
    def _create(_kind: str, _name: str, _workdir: Path) -> Path:
        raise RuntimeError("scaffold boom")

    with pytest.raises(AssertionError) as caught:
        assert_scaffold_contract(_create, "module")
    assert "scaffold.create" in str(caught.value)
    assert "scaffold boom" in str(caught.value)


def test_missing_entry_point_is_reported():
    pytest.importorskip("hatchling")
    with pytest.raises(AssertionError) as caught:
        assert_scaffold_contract(_fake_create(MODULE_BODY, None), "module")
    assert "scaffold.entry_point" in str(caught.value)


def test_cli_name_mismatch_is_reported(all_kinds_supported):
    pytest.importorskip("hatchling")
    mismatch = ("erispulse.cli.commands", "conf-probe", "confpkg:ProbeCommand")
    body = CLI_BODY.replace('name = "conf-probe"', 'name = "other-command"')
    with pytest.raises(AssertionError) as caught:
        assert_scaffold_contract(_fake_create(body, mismatch), "cli")
    assert "scaffold.command_name" in str(caught.value)


@pytest.mark.skipif(not _has_storage_registry(), reason="SDK 无存储后端注册表")
def test_driver_not_registered_is_reported(all_kinds_supported):
    pytest.importorskip("hatchling")
    body = "print('no registration')\n"
    with pytest.raises(AssertionError) as caught:
        assert_scaffold_contract(_fake_create(body, DRIVER_ENTRY), "driver")
    assert "scaffold.instantiate" in str(caught.value)


def test_missing_build_backend_is_skipped(monkeypatch):
    monkeypatch.setattr(scaffold_mod, "_module_available", lambda _name: False)
    report = assert_scaffold_contract(_fake_create(MODULE_BODY, MODULE_ENTRY), "module")
    assert report.ok
    skipped = {item.name: item.detail for item in report.checks if item.status == "skip"}
    assert "scaffold.build" in skipped
    assert "构建后端" in skipped["scaffold.build"]


def test_unsupported_kind_is_skipped(monkeypatch):
    monkeypatch.setattr(scaffold_mod, "create_types", lambda: frozenset({"module"}))
    report = assert_scaffold_contract(_fake_create(CLI_BODY, CLI_ENTRY), "cli")
    assert report.ok
    skipped = {item.name for item in report.checks if item.status == "skip"}
    assert "scaffold.supported" in skipped


def test_unknown_kind_raises_value_error():
    with pytest.raises(ValueError):
        assert_scaffold_contract(_fake_create(MODULE_BODY, MODULE_ENTRY), "pack")


def test_run_scaffold_checks_reports_skip(monkeypatch):
    monkeypatch.setattr(scaffold_mod, "create_types", lambda: frozenset({"module"}))
    results = run_scaffold_checks(
        _fake_create(MODULE_BODY, MODULE_ENTRY), kinds=("cli",)
    )
    assert [(item.kind, item.status) for item in results] == [("cli", "skip")]


# ---- 真实 epsdk create 集成（2.13 类目随版本探测） ----


@pytest.mark.parametrize("kind", ["module", "adapter"])
def test_epsdk_scaffold_end_to_end(kind):
    pytest.importorskip("hatchling")
    if kind not in create_types():
        pytest.skip(f"当前 SDK 的 epsdk create 不支持 {kind}")
    report = assert_scaffold_contract(epsdk_create, kind, timeout=600)
    assert report.ok, report.format()


@pytest.mark.parametrize("kind", ["cli", "driver"])
def test_epsdk_scaffold_end_to_end_213(kind):
    pytest.importorskip("hatchling")
    if kind not in create_types():
        pytest.skip(f"当前 SDK 的 epsdk create 不支持 {kind}")
    report = assert_scaffold_contract(epsdk_create, kind, timeout=600)
    assert report.ok, report.format()
