"""
OneBot12 事件与消息段不变量

对适配器转换产物做结构级校验：基本字段、self 标识、平台扩展原始数据，
以及消息段数组的 ``type`` / ``data`` 形态。平台字段语义不在此判定。
"""

from __future__ import annotations

from functools import cache
from typing import Any

EVENT_TYPES = frozenset({"meta", "message", "notice", "request"})
MEDIA_SEGMENT_TYPES = frozenset(
    {"image", "voice", "video", "file", "record", "audio"}
)


@cache
def sdk_event_schema_has_sub_type() -> bool:
    """
    当前 SDK 的事件基座是否含 ``sub_type``（2.9 起）

    以框架自带 BaseConverter 的 ``build_base_event`` 产物为准，探测失败时
    按不含处理（避免旧版腿误报）。
    """
    try:
        from ErisPulse.Core.Bases.converter import BaseConverter

        probe = BaseConverter("conformance").build_base_event({}, "")
    except Exception:
        return False
    return "sub_type" in probe


def validate_event(event: Any) -> list[str]:
    """
    校验单个 OneBot12 事件的必填字段与类型

    :param event: 转换产物
    :return: 违规描述列表（空列表表示通过）
    """
    if not isinstance(event, dict):
        return [f"converted event is not a dict: {type(event).__name__}"]
    required = ["id", "time", "type", "detail_type", "platform"]
    if sdk_event_schema_has_sub_type():
        required.append("sub_type")
    problems: list[str] = [f"missing field {key!r}" for key in required if key not in event]
    if isinstance(event.get("id"), (int, float)):
        problems.append("field 'id' must be a string")
    time_value = event.get("time")
    if not isinstance(time_value, (int, float)) or isinstance(time_value, bool):
        problems.append("field 'time' must be a numeric Unix timestamp in seconds")
    event_type = event.get("type")
    if event_type not in EVENT_TYPES:
        problems.append(f"field 'type' must be one of {sorted(EVENT_TYPES)}, got {event_type!r}")
    if not isinstance(event.get("detail_type"), str) or not event.get("detail_type"):
        problems.append("field 'detail_type' must be a non-empty string")
    if "sub_type" in event and not isinstance(event.get("sub_type"), str):
        problems.append("field 'sub_type' must be a string")

    self_info = event.get("self")
    if not isinstance(self_info, dict):
        problems.append("field 'self' must be an object")
    else:
        problems.extend(
            f"field 'self.{key}' must be a string"
            for key in ("platform", "user_id")
            if not isinstance(self_info.get(key), str)
        )

    platform = event.get("platform")
    if (
        isinstance(platform, str)
        and isinstance(self_info, dict)
        and self_info.get("platform") != platform
    ):
        problems.append(
            f"top-level platform {platform!r} differs from self.platform "
            f"{self_info.get('platform')!r}"
        )

    raw_key = f"{platform}_raw" if isinstance(platform, str) else None
    if raw_key and raw_key in event and not isinstance(event[raw_key], dict):
        problems.append(f"extension field {raw_key!r} must be an object (deep-copied raw event)")

    if event_type == "message":
        problems.extend(_validate_message_event(event))
    return problems


def _validate_message_event(event: dict[str, Any]) -> list[str]:
    """校验消息事件字段与消息段数组"""
    problems: list[str] = [
        f"message event field {key!r} must be a string"
        for key in ("message_id", "user_id")
        if not isinstance(event.get(key), str)
    ]
    segments = event.get("message")
    if not isinstance(segments, list):
        problems.append("message event field 'message' must be an array of segments")
        return problems
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            problems.append(f"message[{index}] is not an object")
            continue
        seg_type = segment.get("type")
        seg_data = segment.get("data")
        if not isinstance(seg_type, str) or not seg_type:
            problems.append(f"message[{index}].type must be a non-empty string")
        if not isinstance(seg_data, dict):
            problems.append(f"message[{index}].data must be an object")
    return problems


def media_segments(event: dict[str, Any]) -> list[dict[str, Any]]:
    """
    提取消息事件中的媒体段（图片 / 语音 / 视频 / 文件）

    :param event: OneBot12 消息事件
    :return: 媒体消息段列表
    """
    segments = event.get("message")
    if not isinstance(segments, list):
        return []
    return [
        segment
        for segment in segments
        if isinstance(segment, dict) and segment.get("type") in MEDIA_SEGMENT_TYPES
    ]
