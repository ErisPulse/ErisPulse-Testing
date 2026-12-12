"""
CLI 扩展契约断言

覆盖 ``erispulse.cli.commands`` 入口点加载、Command 子类契约（name / help /
execute 与 add_arguments 签名），以及 ``epsdk --help`` / ``epsdk <command>
--help`` 退出码与未知命令非零退出。旧版 SDK 无 CLI 扩展发现能力时，帮助
集成检查降级为根帮助检查，不抛 ImportError。
"""

from __future__ import annotations

import importlib
import inspect
import os
import subprocess
import sys
from argparse import ArgumentParser
from collections.abc import Iterable
from typing import Any

from .._compat import has_cli_command_entry_points
from ._entrypoints import (
    CLI_COMMANDS_GROUP,
    entry_points_for_group,
    import_target,
    load_entry_point,
)
from ._report import ContractReport

HELP_TIMEOUT = 60.0
UNKNOWN_COMMAND = "ep-conformance-unknown-command"


def _run_cli(
    args: list[str],
    *,
    timeout: float = HELP_TIMEOUT,
    extra_path: str | None = None,
) -> subprocess.CompletedProcess:
    """
    以当前解释器运行 ``ErisPulse`` CLI

    :param args: CLI 参数（不含解释器）
    :param timeout: 超时秒数
    :param extra_path: 追加到 PYTHONPATH 的目录
    :return: 完成进程
    """
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if extra_path:
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = extra_path + (os.pathsep + existing if existing else "")
    return subprocess.run(
        [sys.executable, "-m", "ErisPulse", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


def _command_base() -> type | None:
    """导入 CLI Command 基类（旧版 SDK 缺失时为 None）"""
    try:
        from ErisPulse.CLI.base import Command
    except Exception:
        return None
    return Command


def _is_entry_point_like(item: Any) -> bool:
    """对象是否形如 EntryPoint（可 load 且带 name）"""
    return callable(getattr(item, "load", None)) and isinstance(getattr(item, "name", None), str)


def _command_classes(obj: Any, command_base: type | None) -> list[type]:
    """
    从目标（类 / 入口点 / 模块）提取 Command 子类

    :param obj: 已加载对象
    :param command_base: Command 基类
    :return: Command 子类列表
    :raises RuntimeError: 入口点加载失败时
    """
    if isinstance(obj, type):
        candidates = [obj]
    elif _is_entry_point_like(obj):
        return _command_classes(load_entry_point(obj), command_base)
    else:
        candidates = [getattr(obj, name) for name in dir(obj)]
    if command_base is None:
        return []
    return [
        item
        for item in candidates
        if isinstance(item, type) and issubclass(item, command_base) and item is not command_base
    ]


def _resolve_targets(
    targets: Iterable[str | Any] | None,
) -> tuple[list[tuple[str, Any]], list[str], list[str]]:
    """
    解析契约目标

    字符串按以下顺序解析：入口点名 → 含 ``":"`` 的导入路径 → 模块路径。
    非字符串按 EntryPoint / 类 / 模块对象原样使用。

    :param targets: 入口点名 / 导入路径 / 入口点对象 / 类 / 模块；None 表示全组
    :return: (已解析的 (标签, 对象) 列表, 未找到的名称列表, 导入错误列表)
    """
    available = entry_points_for_group(CLI_COMMANDS_GROUP)
    if targets is None:
        return [(item.name, item) for item in available], [], []
    by_name = {item.name: item for item in available}
    resolved: list[tuple[str, Any]] = []
    missing: list[str] = []
    errors: list[str] = []
    for item in targets:
        if isinstance(item, str):
            if item in by_name:
                resolved.append((item, by_name[item]))
            elif ":" in item:
                try:
                    resolved.append((item, import_target(item)))
                except Exception as e:
                    errors.append(f"{item}: {type(e).__name__}: {e}")
            else:
                try:
                    resolved.append((item, importlib.import_module(item)))
                except Exception:
                    missing.append(item)
        else:
            label = item.name if _is_entry_point_like(item) else getattr(item, "__name__", type(item).__name__)
            resolved.append((str(label), item))
    return resolved, missing, errors


def assert_cli_contract(
    targets: Iterable[str | Any] | None = None,
    *,
    check_help: bool = True,
    timeout: float = HELP_TIMEOUT,
) -> ContractReport:
    """
    断言 CLI 扩展与 ``epsdk`` 帮助契约

    目标可为 ``erispulse.cli.commands`` 入口点名、``"pkg.mod:Attr"`` 导入路径
    或命令类本身；每个命令须可无参实例化、具备非空 ``name`` / ``help``，
    且 ``execute(args)`` / ``add_arguments(parser)`` 签名只接收一个位置参数。
    ``check_help`` 为真时运行 ``epsdk --help``（退出码 0）、未知命令（退出码
    非零），并在 SDK 支持外部命令发现（2.13 起）时校验命令已注册且
    ``epsdk <name> --help`` 退出码为 0。

    :param targets: 入口点名 / 导入路径 / 入口点对象 / 命令类；None 表示全组
    :param check_help: 是否执行 CLI 子进程帮助与退出码检查
    :param timeout: 单次 CLI 子进程超时秒数
    :return: 契约报告
    :raises AssertionError: 存在失败项时，消息为完整报告
    """
    report = ContractReport(subject="erispulse.cli.commands")
    command_base = _command_base()
    report.record(
        "cli.command_base",
        command_base is not None,
        "无法导入 ErisPulse.CLI.base.Command",
    )

    resolved, missing, errors = _resolve_targets(targets)
    if missing:
        available = sorted(item.name for item in entry_points_for_group(CLI_COMMANDS_GROUP))
        report.record(
            "entry_points.present",
            False,
            f"未找到入口点或模块: {missing}（可用: {available}）",
        )
    elif targets is None and not resolved:
        report.skip("entry_points.present", "当前环境未安装 erispulse.cli.commands 入口点")

    loaded: list[tuple[str, Any]] = []
    load_errors = list(errors)
    for label, item in resolved:
        try:
            classes = _command_classes(item, command_base)
        except Exception as e:
            load_errors.append(f"{label}: {type(e).__name__}: {e}")
            continue
        if not classes:
            load_errors.append(f"{label}: 未包含 Command 子类")
            continue
        for command_cls in classes:
            try:
                instance = command_cls()
            except Exception as e:
                load_errors.append(
                    f"{label}.{command_cls.__name__}: 实例化失败 {type(e).__name__}: {e}"
                )
                continue
            command_name = getattr(instance, "name", "")
            check_label = command_name if isinstance(command_name, str) and command_name.strip() else label
            loaded.append((check_label, instance))
    if resolved or errors:
        report.record("entry_points.loadable", not load_errors, "; ".join(load_errors))

    for label, instance in loaded:
        _check_command_instance(report, label, instance)

    if check_help:
        _check_help_contract(report, loaded, timeout=timeout)
    return report.raise_for_failures()


def _check_command_instance(report: ContractReport, label: str, instance: Any) -> None:
    """校验 Command 实例的注册元信息、方法签名与参数解析"""
    name = getattr(instance, "name", "")
    report.record(
        f"cli.command.{label}.name",
        isinstance(name, str) and bool(name.strip()),
        f"name 必须为非空字符串，实际 {name!r}",
    )
    try:
        help_text = instance.help
    except Exception as e:
        report.record(
            f"cli.command.{label}.help",
            False,
            f"访问 help 抛出 {type(e).__name__}: {e}",
        )
    else:
        report.record(
            f"cli.command.{label}.help",
            isinstance(help_text, str) and bool(help_text.strip()),
            f"help 必须为非空字符串，实际 {help_text!r}",
        )
    _check_signature(
        report,
        f"cli.command.{label}.execute",
        getattr(instance, "execute", None),
        expected="execute(args)",
    )
    _check_signature(
        report,
        f"cli.command.{label}.add_arguments",
        getattr(instance, "add_arguments", None),
        expected="add_arguments(parser)",
    )
    try:
        parser = ArgumentParser(prog=str(name) or label)
        instance.add_arguments(parser)
    except SystemExit as e:
        report.record(
            f"cli.command.{label}.parse",
            False,
            f"add_arguments 触发 SystemExit({e.code})",
        )
    except Exception as e:
        report.record(
            f"cli.command.{label}.parse",
            False,
            f"add_arguments 抛出 {type(e).__name__}: {e}",
        )
    else:
        report.record(f"cli.command.{label}.parse", True)


def _check_signature(
    report: ContractReport,
    key: str,
    func: Any,
    *,
    expected: str,
) -> None:
    """校验可调用对象只接收一个位置参数（args / parser）"""
    if not callable(func):
        report.record(key, False, f"缺少 {expected}")
        return
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError) as e:
        report.record(key, False, f"无法读取签名: {e}")
        return
    params = list(signature.parameters.values())
    positional = [
        p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    required = [p for p in positional if p.default is p.empty]
    report.record(
        key,
        bool(positional) and len(required) <= 1,
        f"期望 {expected}，实际 {signature}",
    )


def _check_help_contract(
    report: ContractReport,
    loaded: list[tuple[str, Any]],
    *,
    timeout: float,
) -> None:
    """校验根帮助 / 未知命令退出码，以及命令注册与子命令帮助"""
    root = _check_root_help(report, timeout=timeout)
    _check_unknown_command(report, timeout=timeout)
    if not loaded:
        return
    if not has_cli_command_entry_points():
        report.skip(
            "cli.help_integration",
            "当前 SDK 的 epsdk 不发现 erispulse.cli.commands（2.13 起），仅验证入口点可加载",
        )
        return
    root_output = ((root.stdout or "") + (root.stderr or "")) if root else ""
    for label, instance in loaded:
        command_name = getattr(instance, "name", "")
        if not command_name:
            continue
        if command_name not in root_output:
            report.record(
                f"cli.discovered.{command_name}",
                False,
                f"命令 {command_name!r}（{label}）未出现在 epsdk --help",
            )
            continue
        report.record(f"cli.discovered.{command_name}", True)
        try:
            result = _run_cli([command_name, "--help"], timeout=timeout)
        except Exception as e:
            report.record(
                f"cli.help.{command_name}",
                False,
                f"{type(e).__name__}: {e}",
            )
            continue
        report.record(
            f"cli.help.{command_name}",
            result.returncode == 0,
            f"epsdk {command_name} --help 退出码 {result.returncode}: {(result.stderr or '')[-400:]}",
        )


def _check_root_help(
    report: ContractReport,
    *,
    timeout: float,
) -> subprocess.CompletedProcess | None:
    """校验 ``epsdk --help`` 退出码为 0"""
    try:
        result = _run_cli(["--no-banner", "--no-color", "--help"], timeout=timeout)
    except Exception as e:
        report.record("cli.help.root", False, f"{type(e).__name__}: {e}")
        return None
    report.record(
        "cli.help.root",
        result.returncode == 0,
        f"epsdk --help 退出码 {result.returncode}: {(result.stderr or '')[-400:]}",
    )
    return result


def _check_unknown_command(report: ContractReport, *, timeout: float) -> None:
    """校验未知命令以非零退出码结束"""
    try:
        result = _run_cli([UNKNOWN_COMMAND], timeout=timeout)
    except Exception as e:
        report.record("cli.unknown_command", False, f"{type(e).__name__}: {e}")
        return
    report.record(
        "cli.unknown_command",
        result.returncode != 0,
        f"未知命令 {UNKNOWN_COMMAND!r} 退出码为 0，应为非零",
    )


__all__ = ["HELP_TIMEOUT", "assert_cli_contract"]
