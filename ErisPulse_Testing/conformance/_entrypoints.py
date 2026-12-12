"""
入口点解析与组件类定位

统一 erispulse.adapter / erispulse.module / erispulse.cli.commands 三组入口点
的发现、加载与目标匹配；加载失败保留逐条诊断，不吞异常信息。
"""

from __future__ import annotations

import importlib
import importlib.metadata as metadata
from typing import Any

ADAPTER_GROUP = "erispulse.adapter"
MODULE_GROUP = "erispulse.module"
CLI_COMMANDS_GROUP = "erispulse.cli.commands"
STORAGE_DRIVER_GROUP = "erispulse.driver.storage"


def entry_points_for_group(group: str) -> list[Any]:
    """
    获取指定组的入口点列表

    :param group: 入口点组名
    :return: EntryPoint 列表；元数据不可用时为空列表
    """
    try:
        return list(metadata.entry_points(group=group))
    except Exception:
        return []


def load_entry_point(entry_point: Any) -> Any:
    """
    加载入口点对象

    :param entry_point: EntryPoint
    :return: 加载结果
    :raises RuntimeError: 加载失败时携带入口点名与原始异常
    """
    try:
        return entry_point.load()
    except Exception as e:
        raise RuntimeError(f"entry point {entry_point.name!r} failed to load: {e}") from e


def import_target(path: str) -> Any:
    """
    导入 ``"pkg.mod:Attr"`` 或 ``"pkg.mod"`` 形式的导入路径

    :param path: 导入路径
    :return: 导入对象
    """
    module_path, _, attr = path.partition(":")
    module = importlib.import_module(module_path)
    return getattr(module, attr) if attr else module


def find_entry_point_for_class(
    cls: type,
    group: str,
) -> tuple[Any | None, list[str]]:
    """
    查找可加载出指定类的入口点

    :param cls: 组件类
    :param group: 入口点组名
    :return: (命中的 EntryPoint 或 None, 加载失败诊断列表)
    """
    errors: list[str] = []
    for entry_point in entry_points_for_group(group):
        try:
            loaded = entry_point.load()
        except Exception as e:
            errors.append(f"{entry_point.name}: {e}")
            continue
        if loaded is cls or (isinstance(loaded, type) and issubclass(loaded, cls)):
            return entry_point, errors
        if isinstance(loaded, type) and cls.__module__ == loaded.__module__:
            return entry_point, errors
        if not isinstance(loaded, type) and cls.__name__ == type(loaded).__name__:
            return entry_point, errors
    return None, errors


def resolve_component(
    target: type | Any,
    group: str,
    *,
    entry_point: str | None = None,
) -> tuple[type, Any | None]:
    """
    解析契约目标为组件类

    ``target`` 可以是类、实例、无参工厂，或入口点名 / 导入路径字符串。
    工厂与实例通过 ``type(target)`` 取得组件类。

    :param target: 组件类 / 实例 / 工厂 / 入口点名 / 导入路径
    :param group: 入口点组名
    :param entry_point: 指定入口点名（None 时按目标自动匹配）
    :return: (组件类, 命中的 EntryPoint 或 None)
    :raises TypeError: 目标无法解析为类时
    :raises ValueError: 指定入口点不存在时
    """
    if isinstance(target, str):
        if ":" in target:
            resolved = import_target(target)
            cls = resolved if isinstance(resolved, type) else type(resolved)
            found, _ = find_entry_point_for_class(cls, group)
            return cls, found
        candidates = [
            item
            for item in entry_points_for_group(group)
            if item.name == target or item.name == entry_point
        ]
        if not candidates:
            raise ValueError(
                f"no entry point named {target!r} in group {group!r}; "
                f"available: {[item.name for item in entry_points_for_group(group)]!r}"
            )
        loaded = load_entry_point(candidates[0])
        cls = loaded if isinstance(loaded, type) else type(loaded)
        return cls, candidates[0]

    cls = target if isinstance(target, type) else type(target)
    if entry_point is not None:
        matches = [
            item for item in entry_points_for_group(group) if item.name == entry_point
        ]
        if not matches:
            raise ValueError(
                f"no entry point named {entry_point!r} in group {group!r}; "
                f"available: {[item.name for item in entry_points_for_group(group)]!r}"
            )
        loaded = load_entry_point(matches[0])
        loaded_cls = loaded if isinstance(loaded, type) else type(loaded)
        return loaded_cls, matches[0]
    found, _ = find_entry_point_for_class(cls, group)
    return cls, found


def command_classes_from_entry_point(entry_point: Any) -> list[type]:
    """
    从 CLI 入口点提取 Command 子类（与 epsdk 发现逻辑同构）

    入口点可指向 Command 子类，或指向含 Command 子类的模块。

    :param entry_point: EntryPoint
    :return: Command 子类列表
    """
    loaded = load_entry_point(entry_point)
    if isinstance(loaded, type):
        return [loaded]
    found: list[type] = []
    for name in dir(loaded):
        attr = getattr(loaded, name)
        if isinstance(attr, type):
            found.append(attr)
    return found
