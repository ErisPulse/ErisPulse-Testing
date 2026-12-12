"""
声明式配置（ConfigClass）schema 消费检查

对组件声明的配置类调用框架 ``get_config_schema`` 与
``dataclass_to_defaults_dict``，确认 WebUI / 配置模板 / 默认值生成路径可用。
"""

from __future__ import annotations

from typing import Any

from ._report import ContractReport


def config_schema_tools() -> tuple[Any, Any]:
    """
    获取框架的 schema 生成函数（兼容不同导出路径）

    :return: (get_config_schema, dataclass_to_defaults_dict)
    :raises ImportError: 当前 SDK 不提供声明式配置 schema 工具时
    """
    try:
        from ErisPulse.Core.Bases.config_schema import (
            dataclass_to_defaults_dict,
            get_config_schema,
        )
    except ImportError:
        from ErisPulse.runtime.config_schema import (  # type: ignore[no-redef]
            dataclass_to_defaults_dict,
            get_config_schema,
        )
    return get_config_schema, dataclass_to_defaults_dict


def check_config_class(
    report: ContractReport,
    label: str,
    config_class: type | None,
) -> dict[str, Any] | None:
    """
    检查一个 ConfigClass 的 schema 可消费性与默认值生成

    :param report: 结果收集器
    :param label: 检查项前缀（如 ``ConfigClass`` / ``AccountConfigClass``）
    :param config_class: 声明的配置类；None 表示未声明
    :return: 生成的 schema（失败时为 None）
    """
    if config_class is None:
        report.skip(f"{label}.schema", "组件未声明该配置类")
        return None
    try:
        get_config_schema, dataclass_to_defaults_dict = config_schema_tools()
    except ImportError as e:
        report.record(f"{label}.schema", False, f"SDK 缺少声明式配置 schema 工具: {e}")
        return None
    try:
        schema = get_config_schema(config_class)
    except Exception as e:
        report.record(f"{label}.schema", False, f"get_config_schema 抛出 {type(e).__name__}: {e}")
        return None
    fields = schema.get("fields") if isinstance(schema, dict) else None
    if not isinstance(fields, dict):
        actual = sorted(schema) if isinstance(schema, dict) else type(schema).__name__
        report.record(
            f"{label}.schema",
            False,
            f"schema 缺少 fields 字典，实际键为 {actual}",
        )
        return schema
    report.record(f"{label}.schema", True)
    try:
        defaults = dataclass_to_defaults_dict(config_class)
    except Exception as e:
        report.record(
            f"{label}.defaults",
            False,
            f"dataclass_to_defaults_dict 抛出 {type(e).__name__}: {e}",
        )
        return schema
    if not isinstance(defaults, dict):
        report.record(
            f"{label}.defaults",
            False,
            f"默认值应为 dict，实际为 {type(defaults).__name__}",
        )
    else:
        report.record(f"{label}.defaults", True)
    return schema
