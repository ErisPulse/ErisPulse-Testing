"""
模块契约断言

覆盖入口点注册、ModuleMeta 元信息、services 白名单可调用性、ConfigClass
schema 可消费性，以及经 TestBot 完成的装 / 卸生命周期与框架全局状态复位。
"""

from __future__ import annotations

from typing import Any

from ..bot import TestBot
from ._entrypoints import MODULE_GROUP, entry_points_for_group, resolve_component
from ._report import ContractReport
from ._schema import check_config_class

_META_FIELDS = ("name", "version", "description", "author", "min_sdk_version")


def _normalize_meta(meta: Any) -> dict[str, Any]:
    """把 ModuleMeta 实例或 dict 归一为 dict"""
    if isinstance(meta, dict):
        return dict(meta)
    to_dict = getattr(meta, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    return getattr(meta, "__dict__", {}) or {}


def _meta_value_present(value: Any) -> bool:
    """元信息字段是否非空（支持 i18n 描述字典）"""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return bool(value.get("default") or value.get("i18n") or value)
    if isinstance(value, (list, tuple, set)):
        return True
    return True


def _service_names(services: Any) -> list[str]:
    """归一 services 声明为方法名列表"""
    if not isinstance(services, list):
        return []
    names: list[str] = []
    for item in services:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
    return names


def _snapshot() -> dict[str, set[str]]:
    """
    采集框架全局注册表快照

    字典容器取键，列表容器取长度占位，集合容器取成员；用于比较模块卸载
    前后是否有残留或误删。
    """
    from ErisPulse import adapter, i18n, lifecycle, module, router
    from ErisPulse.Core.Event import interaction
    from ErisPulse.Core.Event.command import command
    from ErisPulse.Core.Event.message import message

    snapshot: dict[str, set[str]] = {}

    def collect(label: str, value: Any) -> None:
        if isinstance(value, dict):
            snapshot[label] = {str(key) for key in value}
        elif isinstance(value, (set, frozenset)):
            snapshot[label] = {str(item) for item in value}
        elif isinstance(value, (list, tuple)):
            snapshot[label] = {f"#{index}" for index in range(len(value))}

    collect("command.commands", getattr(command, "commands", {}))
    collect("command.aliases", getattr(command, "aliases", {}))
    collect("command.groups", getattr(command, "groups", {}))
    collect("command.permissions", getattr(command, "permissions", {}))
    collect("message.handlers", getattr(getattr(message, "handler", None), "handlers", {}))
    collect("adapter.onebot_handlers", getattr(adapter, "_onebot_handlers", {}))
    collect("adapter.raw_handlers", getattr(adapter, "_raw_handlers", {}))
    collect("adapter.middlewares", getattr(adapter, "_onebot_middlewares", {}))
    collect("adapter.bots", getattr(adapter, "_bots", {}))
    collect("interaction.entries", getattr(interaction, "_entries", {}))
    collect("i18n.domains", getattr(i18n, "_domains", {}))
    collect("router.http", getattr(router, "_http_routes", {}))
    collect("router.websocket", getattr(router, "_websocket_routes", {}))
    collect("router.sse", getattr(router, "_sse_routes", {}))
    collect("module.loaded", getattr(module, "_loaded_modules", set()))
    collect("module.instances", getattr(module, "_modules", {}))

    hooks = getattr(lifecycle, "_hooks", {})
    if isinstance(hooks, dict):
        snapshot["lifecycle.hooks"] = {
            f"{name}#{index}"
            for name, handlers in hooks.items()
            for index in range(len(handlers) if isinstance(handlers, list) else 0)
        }
    return snapshot


def _diff(before: dict[str, set[str]], after: dict[str, set[str]]) -> tuple[list[str], list[str]]:
    """返回 (新增残留, 误删基线) 描述列表"""
    leaked: list[str] = []
    removed: list[str] = []
    for label in sorted(set(before) | set(after)):
        added = after.get(label, set()) - before.get(label, set())
        missing = before.get(label, set()) - after.get(label, set())
        leaked.extend(f"{label}: {item}" for item in sorted(added))
        removed.extend(f"{label}: {item}" for item in sorted(missing))
    return leaked, removed


async def _check_services(report: ContractReport, instance: Any, services: Any) -> None:
    """services 白名单中的方法必须可调用"""
    names = _service_names(services)
    if services is None:
        report.skip("services.whitelist", "未声明 services（框架默认公开全部方法）")
        return
    if not isinstance(services, list):
        report.record("services.shape", False, f"services 应为列表，实际 {type(services).__name__}")
        return
    missing = [name for name in names if not callable(getattr(instance, name, None))]
    report.record(
        "services.whitelist",
        not missing,
        f"services 方法不存在或不可调用: {missing}",
    )


async def assert_module_contract(
    module_cls: type | Any | str,
    *,
    entry_point: str | None = None,
    config: dict[str, Any] | None = None,
    require_entry_point: bool = True,
    exercise_lifecycle: bool = True,
) -> ContractReport:
    """
    断言模块符合 ErisPulse 组件契约

    检查入口点注册、ModuleMeta 字段、services 白名单可调用、ConfigClass
    schema，并经 TestBot 完成加载 / 卸载：卸载后框架命令、消息处理器、
    交互、路由、i18n 域与模块实例表应回到加载前状态。

    :param module_cls: 模块类、入口点名或导入路径
    :param entry_point: 指定入口点名（默认按类自动匹配）
    :param config: 加载期配置覆写（点分键 → 值，透传 TestBot）
    :param require_entry_point: 是否要求类在 erispulse.module 组注册
    :param exercise_lifecycle: 是否执行装 / 卸生命周期检查
    :return: 契约报告
    :raises AssertionError: 存在失败项时，消息为完整报告
    """
    report = ContractReport(subject=getattr(module_cls, "__name__", str(module_cls)))

    load_errors: list[str] = []
    for item in entry_points_for_group(MODULE_GROUP):
        try:
            item.load()
        except Exception as e:
            load_errors.append(f"{item.name}: {e}")
    report.record(
        "entry_point.group_loadable",
        not load_errors,
        "; ".join(load_errors) if load_errors else "",
    )

    cls, found_entry_point = resolve_component(
        module_cls, MODULE_GROUP, entry_point=entry_point
    )
    report.subject = f"{cls.__name__} ({found_entry_point.name if found_entry_point else 'unregistered'})"
    if found_entry_point is not None:
        report.record("entry_point.registered", True)
    else:
        report.record(
            "entry_point.registered",
            not require_entry_point,
            f"{cls.__module__}.{cls.__name__} 未在 {MODULE_GROUP} 组注册",
        )

    try:
        from ErisPulse.Core.Bases import BaseModule
    except Exception:
        from ErisPulse.Core.Bases.module import BaseModule

    is_module = isinstance(cls, type) and issubclass(cls, BaseModule)
    report.record("class.base_module", is_module, f"{cls.__name__} 不是 BaseModule 子类")
    if not is_module:
        return report.raise_for_failures()

    meta = _check_meta(report, cls)
    check_config_class(report, "ConfigClass", getattr(cls, "ConfigClass", None))

    if not exercise_lifecycle:
        report.skip("lifecycle.load_unload", "调用方关闭了生命周期检查")
        return report.raise_for_failures()

    await _check_lifecycle(report, cls, found_entry_point, meta, config)
    return report.raise_for_failures()


def _check_meta(report: ContractReport, cls: type) -> dict[str, Any]:
    """校验 ModuleMeta 字段齐备"""
    get_meta = getattr(cls, "get_meta", None)
    if not callable(get_meta):
        report.record("meta.get_meta", False, "模块未提供 get_meta()")
        return {}
    try:
        meta = get_meta()
    except Exception as e:
        report.record("meta.get_meta", False, f"get_meta 抛出 {type(e).__name__}: {e}")
        return {}
    report.record("meta.get_meta", True)
    data = _normalize_meta(meta)
    if not data:
        report.record("meta.fields", False, "get_meta() 返回空元信息")
        return data
    missing = [
        field
        for field in _META_FIELDS
        if not _meta_value_present(data.get(field))
        and not _meta_value_present(getattr(cls, field, None))
    ]
    report.record(
        "meta.fields",
        not missing,
        f"ModuleMeta 缺少必填字段（get_meta 与类属性均未声明）: {missing}",
    )
    return data


async def _check_lifecycle(
    report: ContractReport,
    cls: type,
    found_entry_point: Any,
    meta: dict[str, Any],
    config: dict[str, Any] | None,
) -> None:
    """经 TestBot 加载 / 卸载模块并比较全局状态"""
    from ErisPulse import module as module_mgr

    name = (
        found_entry_point.name
        if found_entry_point is not None
        else (meta.get("name") if isinstance(meta.get("name"), str) else cls.__name__)
    )
    name = str(name)

    async with TestBot(config=config) as bot:
        baseline = _snapshot()
        try:
            module_mgr.register(name, cls)
        except Exception as e:
            report.record("lifecycle.register", False, f"{type(e).__name__}: {e}")
            return
        report.record("lifecycle.register", True)
        try:
            await bot.load_module(name)
        except Exception as e:
            report.record("lifecycle.load", False, f"{type(e).__name__}: {e}")
            return
        instance = module_mgr.get(name)
        report.record(
            "lifecycle.load",
            instance is not None,
            f"module.load({name!r}) 后模块实例不存在",
        )
        if instance is None:
            return
        await _check_services(report, instance, meta.get("services"))

        try:
            await bot.unload_module(name)
            unloaded = module_mgr.get(name) is None
        except Exception as e:
            report.record("lifecycle.unload", False, f"{type(e).__name__}: {e}")
            unloaded = False
        if "lifecycle.unload" not in {item.name for item in report.checks}:
            report.record("lifecycle.unload", unloaded, "卸载后模块实例仍存在")

        after = _snapshot()
        leaked, removed = _diff(baseline, after)
        report.record(
            "lifecycle.global_state_reset",
            not leaked and not removed,
            "; ".join([f"leaked {item}" for item in leaked] + [f"removed {item}" for item in removed]),
        )

    # TestBot.shutdown 已执行框架复位；复检运行时注册表为空。
    # message.handlers / adapter.onebot_handlers 中保留的命令分发器是 TestBot
    # 复位流程主动重挂的框架条目，不属于模块残留。
    final = _snapshot()
    leftovers = {
        label: sorted(items)
        for label, items in final.items()
        if label
        in {
            "command.commands",
            "command.aliases",
            "command.groups",
            "command.permissions",
            "adapter.bots",
            "interaction.entries",
            "module.loaded",
            "module.instances",
        }
        and items
    }
    report.record(
        "lifecycle.framework_reset",
        not leftovers,
        f"TestBot 复位后仍有残留: {leftovers}",
    )
