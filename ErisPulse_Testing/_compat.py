"""
版本特性探测层

ErisPulse-Testing 的核心功能（TestBot 生命周期、事件工厂、dispatch 免 sleep
drain、出站捕获与断言、wait_reply 模拟、模块加载）兼容 ErisPulse 2.8.5+；
以下高级能力依赖 2.9.0-dev 引入的 SDK 特性，运行时按探测结果降级：

- 分发决策链（DispatchTrace 因果链）→ ``ErisPulse.Core.Event.trace``
- 依赖替换（patch_dependency）→ ``ErisPulse.Core.di``（Depends 体系）
- 命令装饰器 ``args=`` / ``cooldown=`` 等治理参数 → 2.9 命令治理
- 中间件否决观测（adapter.event.blocked）→ 2.9 的 False 否决契约

探测用 find_spec / hasattr / 签名检查而非版本号解析：对 dev 版本后缀
天然免疫，也不依赖 runtime/version（2.8.5 才引入，不够通用）。

{!--< tips >!--}
1. 核心功能无版本门槛；高级特性缺失时经 require_ep29 抛出明确错误
2. 测试用例可用这些标志做 skipif 门禁（tests/test_testbot.py 同款）
{!--< /tips >!--}
"""

from __future__ import annotations

import importlib.util
import inspect
from functools import cache
from typing import Any

EP29_REQUIRED = "2.9.0-dev"


def _has_module(name: str) -> bool:
    """模块是否存在（find_spec 探测，不实际执行模块代码）"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


HAS_DISPATCH_TRACE = _has_module("ErisPulse.Core.Event.trace")
HAS_DI = _has_module("ErisPulse.Core.di")
# 框架文件模型（ep: file_id / FileManager / [ErisPulse.file] 配置节）为 2.13 起
HAS_FILE_MODEL = _has_module("ErisPulse.Core.file")


@cache
def has_command_decorator_kwarg(name: str) -> bool:
    """
    命令注册装饰器是否支持指定参数（``args`` / ``cooldown`` 等，2.9.0-dev 起）

    :param name: 参数名
    :return: 装饰器签名中包含该参数时 True
    """
    try:
        from ErisPulse.Core.Event.command import command

        params = inspect.signature(command.__call__).parameters
    except Exception:
        return False
    return name in params


@cache
def has_event_veto() -> bool:
    """中间件 False 否决契约（adapter.event.blocked，2.9.0-dev 起）是否存在"""
    try:
        from ErisPulse.Core import constants
    except Exception:
        return False
    return hasattr(constants, "EVENT_ADAPTER_EVENT_BLOCKED")


def sdk_version() -> str:
    """当前安装的 ErisPulse 版本（获取失败时为 'unknown'）"""
    try:
        import ErisPulse

        return getattr(ErisPulse, "__version__", "unknown")
    except Exception:
        return "unknown"


def require_ep29(feature: str) -> None:
    """
    高级特性门禁：当前 SDK 不具备该特性时抛 RuntimeError

    :param feature: 特性名称（用于错误信息）
    :raises RuntimeError: 特性不可用时
    """
    raise RuntimeError(
        f"{feature} 需要 ErisPulse>={EP29_REQUIRED}，当前安装版本为 {sdk_version()}。"
        f"核心测试功能（dispatch / 出站断言 / wait_reply / 模块加载）在当前版本仍可使用。"
    )


# ---- CLI 扩展与脚手架类目探测（2.13 起） ----


@cache
def _create_parser() -> Any | None:
    """解析 epsdk create 的参数定义；命令不可导入时为 None"""
    try:
        from argparse import ArgumentParser

        from ErisPulse.CLI.commands.create import CreateCommand

        parser = ArgumentParser()
        CreateCommand().add_arguments(parser)
    except Exception:
        return None
    return parser


@cache
def create_types() -> frozenset[str]:
    """
    epsdk create 支持的脚手架类目

    2.13 起为 module / adapter / cli / driver（+ pack）；更早版本仅
    module / adapter / pack。

    :return: 类目名集合；create 命令不可用时为空集合
    """
    parser = _create_parser()
    if parser is None:
        return frozenset()
    for action in parser._actions:
        if action.dest == "create_type":
            return frozenset(action.choices or ())
    return frozenset()


@cache
def has_driver_category_option() -> bool:
    """epsdk create 是否支持 ``--driver-category``（2.13 起）"""
    parser = _create_parser()
    return parser is not None and any(
        action.dest == "driver_category" for action in parser._actions
    )


def has_cli_command_entry_points() -> bool:
    """当前 SDK 的 epsdk 是否经 erispulse.cli.commands 入口点发现外部命令（2.13 起）"""
    try:
        from ErisPulse.CLI.cli import CLI
    except Exception:
        return False
    return hasattr(CLI, "_discover_external_commands")
