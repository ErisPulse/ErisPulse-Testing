"""
适配器契约断言

覆盖入口点注册、类属性元信息、声明式配置 schema、动作声明与 call_api
行为一致性、OneBot12 事件转换不变量，以及 2.13 文件/媒体分层语义。
实例化按 SDK AdapterManager 注入契约执行；未知码归一化映射经
``ERROR_CODE_NORMALIZATION`` 类属性声明并逐项校验。
全部探针离线运行：出站经 :class:`OutboundGuard` 阻断并记录。
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Iterable
from typing import Any

from .._compat import HAS_FILE_MODEL
from ._entrypoints import ADAPTER_GROUP, entry_points_for_group, resolve_component
from ._events import media_segments, sdk_event_schema_has_sub_type, validate_event
from ._guards import OutboundGuard
from ._report import ContractReport
from ._schema import check_config_class

STANDARD_ACTIONS = frozenset(
    {
        "get_self_info",
        "get_user_info",
        "get_friend_list",
        "get_group_info",
        "get_group_list",
        "get_group_member_info",
        "get_group_member_list",
        "set_group_name",
        "leave_group",
        "send_message",
        "delete_message",
        "get_guild_info",
        "get_guild_list",
        "set_guild_name",
        "get_guild_member_info",
        "get_guild_member_list",
        "leave_guild",
        "get_channel_info",
        "get_channel_list",
        "set_channel_name",
        "get_channel_member_info",
        "get_channel_member_list",
        "leave_channel",
        "upload_file",
        "get_file",
        "upload_file_fragmented",
        "get_file_fragmented",
        "get_latest_events",
        "get_supported_actions",
        "get_status",
        "get_version",
    }
)
FRAGMENT_ACTIONS = frozenset(
    {
        "upload_file_fragmented_prepare",
        "upload_file_fragmented_transfer",
        "upload_file_fragmented_finish",
        "get_file_fragmented_prepare",
        "get_file_fragmented_transfer",
    }
)
KNOWN_ACTION_NAMES = STANDARD_ACTIONS | FRAGMENT_ACTIONS
META_ACTIONS = frozenset({"get_supported_actions", "get_status", "get_version"})
FILE_ACTIONS = frozenset(
    {
        "upload_file",
        "get_file",
        "upload_file_fragmented",
        "get_file_fragmented",
        *FRAGMENT_ACTIONS,
    }
)
CALL_TIMEOUT = 3.0
_OUTBOUND_PROBE_CODE = 49001
NORMALIZATION_ATTR = "ERROR_CODE_NORMALIZATION"
_DUMMY_PARAMS: dict[str, Any] = {
    "user_id": "1",
    "group_id": "1",
    "guild_id": "1",
    "channel_id": "1",
    "message_id": "1",
    "target_type": "user",
    "target_id": "1",
    "chat_id": "1",
    "chat_type": "user",
    "type": "data",
    "name": "conformance.bin",
    "file_id": "ep:" + "0" * 64,
}


async def _call_api(instance: Any, action: str, **params: Any) -> Any:
    """
    在超时上限内调用适配器 call_api

    :raises asyncio.TimeoutError: 调用超时
    """
    return await asyncio.wait_for(instance.call_api(action, **params), timeout=CALL_TIMEOUT)


def _retcode(result: Any) -> int | None:
    """提取标准响应 retcode（非 dict 或无 retcode 时为 None）"""
    if isinstance(result, dict) and isinstance(result.get("retcode"), int):
        return result["retcode"]
    return None


def _code_int(value: Any) -> int | None:
    """整数或十进制数字串 → int；其他类型返回 None"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _result_problem(result: Any) -> str | None:
    """校验标准响应形态，返回问题描述或 None"""
    if not isinstance(result, dict):
        return f"call_api returned {type(result).__name__}, expected dict"
    if not isinstance(result.get("retcode"), int):
        return f"response missing integer retcode: keys={sorted(result)}"
    return None


async def _declared_actions(report: ContractReport, instance: Any) -> list[str] | None:
    """
    读取并校验 get_supported_actions 声明

    优先走 Api DSL（adapter.Api.get_supported_actions），回退 raw call_api。
    """
    result: Any = None
    api_error: str | None = None
    with OutboundGuard() as guard:
        try:
            result = await asyncio.wait_for(
                instance.Api.get_supported_actions(), timeout=CALL_TIMEOUT
            )
        except Exception as e:
            api_error = f"Api.get_supported_actions 抛出 {type(e).__name__}: {e}"
    if guard.triggered:
        report.record(
            "actions.supported_actions_local",
            False,
            f"get_supported_actions 产生出站调用: {guard.summary}",
        )
        return None
    if _retcode(result) != 0:
        with OutboundGuard() as raw_guard:
            try:
                result = await _call_api(instance, "get_supported_actions")
            except Exception as e:
                report.record(
                    "actions.supported_actions_local",
                    False,
                    f"{api_error or 'Api 调用失败'}；raw call_api 抛出 {type(e).__name__}: {e}",
                )
                return None
        if raw_guard.triggered:
            report.record(
                "actions.supported_actions_local",
                False,
                f"raw call_api 产生出站调用: {raw_guard.summary}",
            )
            return None
    problem = _result_problem(result)
    if problem:
        report.record("actions.supported_actions_local", False, problem)
        return None
    if _retcode(result) != 0:
        report.record(
            "actions.supported_actions_local",
            False,
            f"get_supported_actions 返回 retcode={_retcode(result)}"
            + (f"（Api: {api_error}）" if api_error else ""),
        )
        return None
    data = result.get("data")
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        report.record(
            "actions.supported_actions_shape",
            False,
            f"data 应为动作名数组，实际为 {type(data).__name__}",
        )
        return None
    report.record("actions.supported_actions_local", True)
    report.record("actions.supported_actions_shape", True)
    return sorted(set(data))


async def _check_meta_actions(
    report: ContractReport, instance: Any, declared: list[str]
) -> None:
    """校验声明的元动作本地应答、绝不出站"""
    for action in sorted(META_ACTIONS & set(declared)):
        method = getattr(instance.Api, action, None)
        if not callable(method):
            report.record(f"actions.meta.{action}", False, "Api DSL 缺少该方法")
            continue
        with OutboundGuard() as guard:
            try:
                result = await asyncio.wait_for(method(), timeout=CALL_TIMEOUT)
            except Exception as e:
                report.record(
                    f"actions.meta.{action}",
                    False,
                    f"调用抛出 {type(e).__name__}: {e}",
                )
                continue
        if guard.triggered:
            report.record(
                f"actions.meta.{action}",
                False,
                f"声明为本地动作但产生出站调用: {guard.summary}",
            )
            continue
        problem = _result_problem(result)
        if problem:
            report.record(f"actions.meta.{action}", False, problem)
            continue
        if _retcode(result) != 0:
            report.record(
                f"actions.meta.{action}",
                False,
                f"元动作本地应答 retcode={_retcode(result)}",
            )
            continue
        report.record(f"actions.meta.{action}", True)


async def _check_declared_actions(
    report: ContractReport, instance: Any, declared: list[str]
) -> None:
    """声明的非元动作必须被 Api DSL 或 raw call_api 识别（不得直接回 10002）"""
    offenders: list[str] = []
    for action in declared:
        if action in META_ACTIONS or action == "send_message":
            continue
        api_verdict = await _probe_api_method(instance, action)
        if api_verdict is None:
            # 账户未配置等本地前置校验：动作已被识别，出站前中止
            continue
        if api_verdict:
            continue
        with OutboundGuard() as guard:
            try:
                result = await _call_api(instance, action, **_DUMMY_PARAMS)
            except ValueError:
                continue
            except Exception as e:
                offenders.append(f"{action}: {type(e).__name__}: {e}")
                continue
        problem = _result_problem(result)
        if problem:
            offenders.append(f"{action}: {problem}")
            continue
        if _retcode(result) == 10002:
            offenders.append(f"{action}: declared but Api / call_api both returned 10002")
        elif not guard.triggered and _retcode(result) != 0:
            # 本地参数校验错误（10001/10003/10004 等）同样证明动作已接线
            continue
    report.record(
        "actions.declared_recognized",
        not offenders,
        "; ".join(offenders) if offenders else "",
    )


def _dummy_kwargs(method: Any) -> dict[str, Any]:
    """按方法签名构造占位实参（未知名称回退字符串 "1"）"""
    try:
        signature = inspect.signature(method)
    except (TypeError, ValueError):
        return {}
    kwargs: dict[str, Any] = {}
    for name, parameter in signature.parameters.items():
        if name in ("self", "cls"):
            continue
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        kwargs[name] = _DUMMY_PARAMS.get(name, "1")
    return kwargs


async def _probe_api_method(instance: Any, action: str) -> bool | None:
    """
    经 Api DSL 探测声明动作是否已实现

    :return: True=已应答（retcode != 10002）；False=未实现或方法缺失；
        None=本地前置校验（ValueError）中止，视为已接线
    """
    method = getattr(instance.Api, action, None)
    if not callable(method):
        return False
    try:
        with OutboundGuard():
            result = await asyncio.wait_for(method(**_dummy_kwargs(method)), timeout=CALL_TIMEOUT)
    except ValueError:
        return None
    except Exception:
        return False
    problem = _result_problem(result)
    if problem:
        return False
    return _retcode(result) != 10002


async def _check_undeclared_actions(
    report: ContractReport, instance: Any, declared: list[str]
) -> None:
    """未声明的标准动作必须本地返回 10002，且不得出站"""
    offenders: list[str] = []
    account_gated: list[str] = []
    declared_set = set(declared)
    for action in sorted(STANDARD_ACTIONS - declared_set - {"send_message"}):
        with OutboundGuard() as guard:
            try:
                result = await _call_api(instance, action)
            except ValueError as e:
                account_gated.append(f"{action}: {e}")
                continue
            except Exception as e:
                offenders.append(f"{action}: raised {type(e).__name__}: {e}")
                continue
        if guard.triggered:
            offenders.append(f"{action}: undeclared action attempted outbound ({guard.summary})")
            continue
        code = _retcode(result)
        if code != 10002:
            offenders.append(f"{action}: expected retcode 10002, got {code}")
    if account_gated:
        offenders.append(
            f"{len(account_gated)} undeclared action(s) raised before local 10002 "
            f"(account not configured?): {account_gated[:3]}"
        )
    report.record(
        "actions.undeclared_return_10002",
        not offenders,
        "; ".join(offenders) if offenders else "",
    )


async def _check_send_message(report: ContractReport, instance: Any, declared: list[str]) -> None:
    """send_message 经 Send.Raw_ob12；未声明时不得被 raw call_api 误触发"""
    if "send_message" in declared:
        report.skip(
            "actions.send_message",
            "send_message 经 Send DSL，call_api 一致性由 Raw_ob12 契约覆盖",
        )
        return
    error: BaseException | None = None
    with OutboundGuard() as guard:
        try:
            result = await _call_api(instance, "send_message", **_DUMMY_PARAMS)
        except Exception as e:
            error = e
    if error is not None:
        report.record(
            "actions.send_message_undeclared",
            False,
            f"call_api('send_message') 抛出 {type(error).__name__}: {error}，应本地返回 10002",
        )
        return
    code = _retcode(result)
    report.record(
        "actions.send_message_undeclared",
        code == 10002 and not guard.triggered,
        f"未声明 send_message 时应回 10002 且不出站，实际 retcode={code}, outbound={guard.summary}",
    )


def _send_class(instance: Any) -> type | None:
    """取实例化后的 Send DSL 类"""
    send = getattr(instance, "Send", None)
    return type(send) if send is not None else None


def _raw_ob12_implemented(instance: Any) -> bool:
    """Send 类是否实现了 Raw_ob12（不依赖基类占位实现）"""
    send_cls = _send_class(instance)
    if send_cls is None:
        return False
    try:
        from ErisPulse.Core.Bases import adapter as send_module
    except Exception:
        send_module = None
    base_send_dsl = getattr(send_module, "SendDSL", None)
    for klass in inspect.getmro(send_cls):
        if "Raw_ob12" in vars(klass):
            return base_send_dsl is None or klass is not base_send_dsl
    return False


async def _check_failure_passthrough(
    report: ContractReport,
    instance: Any,
    declared: list[str],
    platform: str,
    normalization: dict[int, int] | None = None,
) -> None:
    """平台失败原始码透传（出站桩优先，normalize 钩子回退；声明归一化的码按声明断言）"""
    expected = _OUTBOUND_PROBE_CODE
    note = ""
    if normalization and _OUTBOUND_PROBE_CODE in normalization:
        expected = normalization[_OUTBOUND_PROBE_CODE]
        note = f"（适配器声明归一化为 {expected}）"
    candidates = [
        action
        for action in declared
        if action not in META_ACTIONS and action != "send_message"
    ]
    candidates.extend(
        [
            f"{platform}.__conformance_probe__",
            "/__conformance_probe__",
            "__conformance_probe__",
        ]
    )
    for action in candidates:
        with OutboundGuard(retcode=_OUTBOUND_PROBE_CODE) as guard:
            try:
                result = await _call_api(instance, action, **_DUMMY_PARAMS)
            except Exception:
                if guard.triggered:
                    report.record(
                        "actions.failure_passthrough",
                        False,
                        f"{action}: 出站桩触发后调用抛出异常，未返回标准响应",
                    )
                    return
                continue
        if not guard.triggered:
            continue
        code = _retcode(result)
        report.record(
            "actions.failure_passthrough",
            code == expected,
            f"{action}: 平台原始码 {_OUTBOUND_PROBE_CODE} -> 返回 retcode={code}{note}",
        )
        return

    normalizer = _find_normalizer(instance)
    if normalizer is None:
        report.skip(
            "actions.failure_passthrough",
            "无可安全触发的出站路径，且适配器未暴露 normalize 钩子",
        )
        return
    try:
        result = normalizer(
            {"code": _OUTBOUND_PROBE_CODE, "retcode": _OUTBOUND_PROBE_CODE, "message": "probe"}, 200
        )
    except Exception as e:
        report.record(
            "actions.failure_passthrough",
            False,
            f"normalize 钩子抛出 {type(e).__name__}: {e}",
        )
        return
    code = _retcode(result)
    report.record(
        "actions.failure_passthrough",
        code == expected,
        f"normalize 钩子将平台原始码 {_OUTBOUND_PROBE_CODE} 映射为 retcode={code}{note}",
    )


def _find_normalizer(instance: Any) -> Callable[..., Any] | None:
    """查找适配器可将原始平台响应标准化的私有钩子"""
    preferred = ("_normalize_api_result", "_normalize_result", "_normalize_response")
    for name in preferred:
        method = getattr(instance, name, None)
        if callable(method):
            try:
                signature = inspect.signature(method)
            except (TypeError, ValueError):
                continue
            if len(signature.parameters) >= 1:
                return method
    return None


def _check_error_code_normalization(
    report: ContractReport, instance: Any
) -> dict[int, int] | None:
    """
    读取并校验适配器声明的错误码归一化映射

    ``ERROR_CODE_NORMALIZATION`` 声明平台码 → 归一化码；声明项在未知码探测中
    豁免透传要求。暴露 normalize 钩子时逐项验证声明与钩子行为一致。

    :return: 归一化映射 ``{平台码: 归一化码}``；未声明或声明非法时为 None
    """
    declared = getattr(instance, NORMALIZATION_ATTR, None)
    if declared is None:
        report.skip(
            "actions.error_code_normalization",
            f"未声明 {NORMALIZATION_ATTR}；未知平台码须原样透传",
        )
        return None
    if not isinstance(declared, dict):
        report.record(
            "actions.error_code_normalization",
            False,
            f"{NORMALIZATION_ATTR} 必须为 dict[int, int]，实际 {type(declared).__name__}",
        )
        return None
    mapping: dict[int, int] = {}
    problems: list[str] = []
    for key, value in declared.items():
        source = _code_int(key)
        target = _code_int(value)
        if source is None or target is None:
            problems.append(f"非整数键值 {key!r} -> {value!r}")
            continue
        mapping[source] = target
    if not mapping and not problems:
        problems.append("映射表为空")
    normalizer = _find_normalizer(instance) if not problems else None
    if normalizer is not None:
        for source, target in sorted(mapping.items()):
            try:
                result = normalizer(
                    {"code": source, "retcode": source, "message": "probe"}, 200
                )
            except Exception as e:
                problems.append(
                    f"{source}: normalize 钩子抛出 {type(e).__name__}: {e}"
                )
                continue
            actual = _retcode(result)
            if actual != target:
                problems.append(
                    f"{source}: 声明归一化为 {target}，normalize 钩子返回 {actual}"
                )
    if problems:
        report.record("actions.error_code_normalization", False, "; ".join(problems))
        return None
    detail = f"declared {mapping}"
    if normalizer is not None:
        detail += "；normalize 钩子逐项一致"
    report.record("actions.error_code_normalization", True, detail)
    return mapping


async def _check_conversion(
    report: ContractReport, instance: Any, raw_events: Iterable[Any] | None
) -> None:
    """事件转换：基础字段与消息段不变量"""
    convert = getattr(instance, "convert", None)
    if not callable(convert):
        report.record("events.convert", False, "适配器未暴露 convert(raw) 转换入口")
        return
    report.record("events.convert", True)

    samples = list(raw_events or [])
    if samples:
        problems: list[str] = []
        media_count = 0
        for index, raw in enumerate(samples):
            try:
                converted = convert(raw)
                if inspect.isawaitable(converted):
                    converted = await asyncio.wait_for(converted, timeout=CALL_TIMEOUT)
            except Exception as e:
                problems.append(f"sample[{index}]: convert raised {type(e).__name__}: {e}")
                continue
            if converted is None:
                problems.append(f"sample[{index}]: convert returned None")
                continue
            problems.extend(
                f"sample[{index}]: {problem}" for problem in validate_event(converted)
            )
            if isinstance(converted, dict):
                media_count += len(media_segments(converted))
        report.record(
            "events.onebot12_invariants",
            not problems,
            "; ".join(problems) if problems else "",
        )
        if media_count:
            report.record("events.media_segments_mapped", True, f"{media_count} media segments")
        else:
            report.skip("events.media_segments_mapped", "样本中无媒体段")
        return

    converter = getattr(convert, "__self__", None)
    builder = getattr(converter, "build_base_event", None) if converter is not None else None
    if not callable(builder):
        report.skip(
            "events.onebot12_invariants",
            "未提供 raw_events 样本，且转换器未暴露 build_base_event 骨架入口",
        )
        return
    base = builder({}, "")
    problems = []
    required_keys = ["id", "time", "platform", "self"]
    if sdk_event_schema_has_sub_type():
        required_keys.append("sub_type")
    for key in required_keys:
        if key not in base:
            problems.append(f"base event missing field {key!r}")
    if not isinstance(base.get("id"), str):
        problems.append("base event 'id' must be a string")
    if not isinstance(base.get("time"), (int, float)):
        problems.append("base event 'time' must be numeric")
    if "sub_type" in base and not isinstance(base.get("sub_type"), str):
        problems.append("base event 'sub_type' must be a string")
    if not isinstance(base.get("self"), dict):
        problems.append("base event 'self' must be an object")
    report.record(
        "events.onebot12_invariants",
        not problems,
        "; ".join(problems) if problems else "",
    )


async def _check_file_contract(
    report: ContractReport, instance: Any, declared: list[str]
) -> None:
    """2.13 文件/媒体契约（旧版 SDK 自动跳过）"""
    if not HAS_FILE_MODEL:
        report.skip(
            "file.contract",
            "当前 SDK 无文件模型（2.13 起），2.13-only 断言已降级跳过",
        )
        return
    try:
        from ErisPulse.Core import file as file_module
        from ErisPulse.Core.constants import FILE_ID_PREFIX
        from ErisPulse.Core.file import FileConfig
    except Exception as e:
        report.skip("file.contract", f"文件模型导入失败: {type(e).__name__}: {e}")
        return
    report.record(
        "file.file_id_prefix",
        isinstance(FILE_ID_PREFIX, str) and bool(FILE_ID_PREFIX),
        f"FILE_ID_PREFIX={FILE_ID_PREFIX!r}",
    )
    check_config_class(report, "file.FileConfig", FileConfig)
    manager = getattr(file_module, "file", file_module)
    report.record(
        "file.manager",
        callable(getattr(manager, "store", None))
        and callable(getattr(manager, "resolve", None)),
        "FileManager 缺少 store/resolve",
    )
    report.record(
        "file.api_actions",
        callable(getattr(instance.Api, "upload_file", None))
        and callable(getattr(instance.Api, "get_file", None)),
        "Api DSL 缺少 upload_file / get_file",
    )
    report.record(
        "file.attachment_path",
        _raw_ob12_implemented(instance),
        "Send.Raw_ob12 未实现，消息附件路径不可用（与资源动作声明无关）",
    )
    declared_files = sorted(FILE_ACTIONS & set(declared))
    if declared_files:
        report.record(
            "file.resource_actions_declared",
            True,
            f"declared file actions: {declared_files}",
        )
    else:
        report.skip(
            "file.resource_actions_declared",
            "未声明平台资源动作；消息附件仍由 Send.Raw_ob12 承担",
        )


def _check_class_meta(report: ContractReport, cls: type) -> str:
    """校验适配器类属性元信息，返回平台名"""
    platform = getattr(cls, "_platform", "")
    report.record(
        "meta.platform",
        isinstance(platform, str) and bool(platform),
        f"_platform 必须为非空字符串，实际 {platform!r}",
    )
    min_sdk = _resolve_min_sdk(cls)
    report.record(
        "meta.min_sdk_version",
        isinstance(min_sdk, str) and bool(min_sdk),
        "未声明类属性 min_sdk_version 或 get_meta().min_sdk_version",
    )
    get_meta = getattr(cls, "get_meta", None)
    if callable(get_meta):
        try:
            get_meta()
        except Exception as e:
            report.record("meta.get_meta", False, f"get_meta 抛出 {type(e).__name__}: {e}")
        else:
            report.record("meta.get_meta", True)
    else:
        report.skip("meta.get_meta", "适配器使用类属性声明元信息（无 get_meta）")
    return platform if isinstance(platform, str) else ""


def _resolve_min_sdk(cls: type) -> str | None:
    """读取 get_meta 或类属性的 min_sdk_version"""
    get_meta = getattr(cls, "get_meta", None)
    if callable(get_meta):
        try:
            meta = get_meta()
        except Exception:
            meta = None
        if isinstance(meta, dict) and meta.get("min_sdk_version"):
            return str(meta["min_sdk_version"])
        declared = getattr(meta, "min_sdk_version", None)
        if declared:
            return str(declared)
    value = getattr(cls, "min_sdk_version", None)
    return str(value) if value else None


async def assert_adapter_contract(
    adapter_cls: type | Callable[[], Any] | Any | str,
    *,
    entry_point: str | None = None,
    raw_events: Iterable[Any] | None = None,
    require_entry_point: bool = True,
) -> ContractReport:
    """
    断言适配器符合 ErisPulse 组件契约

    检查入口点注册与加载、类属性元信息、ConfigClass schema、动作声明与
    call_api 一致性（声明动作被识别、未声明标准动作回 10002、平台失败
    原始码透传）、OneBot12 事件转换不变量，以及 2.13 文件/媒体分层。
    出站经桩阻断，测试不触网。

    :param adapter_cls: 适配器类、实例、无参工厂，或入口点名 / 导入路径
    :param entry_point: 指定入口点名（默认按类自动匹配）
    :param raw_events: 平台原始事件样本（提供时校验完整转换不变量）
    :param require_entry_point: 是否要求类在 erispulse.adapter 组注册
    :return: 契约报告（全部通过时可通过 ``report.format()`` 查看明细）
    :raises AssertionError: 存在失败项时，消息为完整报告
    """
    report = ContractReport(subject=getattr(adapter_cls, "__name__", str(adapter_cls)))

    # 入口点：全组可加载 + 目标类已注册
    load_errors: list[str] = []
    for item in entry_points_for_group(ADAPTER_GROUP):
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
        adapter_cls, ADAPTER_GROUP, entry_point=entry_point
    )
    report.subject = f"{cls.__name__} ({found_entry_point.name if found_entry_point else 'unregistered'})"
    if found_entry_point is not None:
        report.record("entry_point.registered", True)
    else:
        report.record(
            "entry_point.registered",
            not require_entry_point,
            f"{cls.__module__}.{cls.__name__} 未在 {ADAPTER_GROUP} 组注册",
        )

    try:
        from ErisPulse import BaseAdapter
    except Exception as e:
        report.record("class.base_adapter", False, f"无法导入 BaseAdapter: {e}")
        report.raise_for_failures()
        return report
    report.record(
        "class.base_adapter",
        isinstance(cls, type) and issubclass(cls, BaseAdapter),
        f"{cls.__name__} 不是 BaseAdapter 子类",
    )

    platform = _check_class_meta(report, cls)
    if found_entry_point is not None and platform:
        report.record(
            "meta.entry_point_matches_platform",
            found_entry_point.name == platform,
            f"入口点名 {found_entry_point.name!r} 与 _platform {platform!r} 不一致",
        )

    instance: Any
    check_config_class(report, "ConfigClass", getattr(cls, "ConfigClass", None))
    check_config_class(
        report, "AccountConfigClass", getattr(cls, "AccountConfigClass", None)
    )

    if isinstance(adapter_cls, BaseAdapter):
        instance = adapter_cls
    elif callable(adapter_cls) and not isinstance(adapter_cls, type):
        try:
            instance = adapter_cls()
        except Exception as e:
            report.record("instance.create", False, f"工厂抛出 {type(e).__name__}: {e}")
            report.raise_for_failures()
            return report
    else:
        # 类或入口点名 / 导入路径字符串：均以解析出的组件类实例化
        try:
            instance = _instantiate_adapter(report, cls)
        except Exception as e:
            report.record("instance.create", False, f"实例化抛出 {type(e).__name__}: {e}")
            report.raise_for_failures()
            return report
        if instance is None:
            # 无法按 SDK 注入契约构造：instance.create 已记 skip，实例级探测不可执行
            report.raise_for_failures()
            return report
    report.record(
        "instance.create",
        isinstance(instance, BaseAdapter),
        f"实例类型 {type(instance).__name__} 不是 BaseAdapter",
    )
    if not isinstance(instance, BaseAdapter):
        report.raise_for_failures()
        return report
    platform = getattr(instance, "_platform", platform) or platform

    task_before = set(asyncio.all_tasks())
    try:
        normalization = _check_error_code_normalization(report, instance)
        declared = await _declared_actions(report, instance)
        if declared is not None:
            # 平台扩展动作以 ``<platform>.<name>`` 命名，不属 OneBot12 标准动作集
            unknown = sorted(
                name for name in set(declared) - KNOWN_ACTION_NAMES if "." not in name
            )
            report.record(
                "actions.names_known",
                not unknown,
                f"get_supported_actions 含未知动作名: {unknown}",
            )
            report.record(
                "actions.self_declared",
                "get_supported_actions" in declared,
                "get_supported_actions 未声明自身（本地已实现）",
            )
            await _check_meta_actions(report, instance, declared)
            await _check_declared_actions(report, instance, declared)
            await _check_undeclared_actions(report, instance, declared)
            await _check_send_message(report, instance, declared)
            await _check_failure_passthrough(
                report, instance, declared, platform, normalization
            )
            await _check_file_contract(report, instance, declared)
        await _check_conversion(report, instance, raw_events)
    finally:
        await _shutdown_adapter(instance)
        _cancel_new_tasks(task_before)

    return report.raise_for_failures()


async def _shutdown_adapter(instance: Any) -> None:
    """尽力关闭探针实例，避免未启动实例的注册残留污染后续检查"""
    shutdown = getattr(instance, "shutdown", None)
    if not callable(shutdown):
        return
    try:
        await asyncio.wait_for(shutdown(), timeout=CALL_TIMEOUT)
    except Exception:
        pass


def _instantiate_adapter(report: ContractReport, cls: type) -> Any | None:
    """
    按 SDK AdapterManager.register 契约实例化适配器

    ``__init__`` 除 self 外有参数时注入 SDK 单例，无参数时无参构造。
    签名不可内省或 SDK 单例不可导入时记录 ``instance.create`` skip 并返回 None。

    :return: 适配器实例；无法按契约构造时为 None
    """
    try:
        params = [
            parameter
            for parameter in inspect.signature(cls.__init__).parameters.values()
            if parameter.name != "self"
        ]
    except (TypeError, ValueError) as e:
        report.skip(
            "instance.create",
            f"无法内省 {cls.__name__}.__init__ 签名（{type(e).__name__}: {e}），"
            "跳过实例级探测",
        )
        return None
    if not params:
        return cls()
    try:
        from ErisPulse import sdk as sdk_singleton
    except Exception as e:
        report.skip(
            "instance.create",
            f"无法导入 SDK 单例（{type(e).__name__}: {e}），跳过实例级探测",
        )
        return None
    return cls(sdk_singleton)


def _cancel_new_tasks(before: set[asyncio.Task]) -> None:
    """取消契约探针期间创建的后台任务，避免用例间残留"""
    for task in set(asyncio.all_tasks()) - before:
        if task.done():
            continue
        task.cancel()
