"""conformance 套件自测：适配器 / 模块契约断言（离线，绿 / 红两路）"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from ErisPulse import BaseAdapter
from ErisPulse.Core.Bases import BaseModule, ModuleMeta
from ErisPulse.Core.Bases.config_schema import BaseConfig
from ErisPulse.Core.Bases.converter import BaseConverter
from ErisPulse.Core.Event import command

from ErisPulse_Testing.conformance import _entrypoints as entrypoints_mod
from ErisPulse_Testing.conformance import adapter as adapter_mod
from ErisPulse_Testing.conformance import assert_adapter_contract, assert_module_contract
from ErisPulse_Testing.conformance import module as module_mod


class FakeEntryPoint:
    """最小入口点桩"""

    def __init__(self, name: str, obj: Any):
        self.name = name
        self._obj = obj

    def load(self) -> Any:
        return self._obj


@pytest.fixture
def fake_adapter_entry_points(monkeypatch):
    """把 fake 适配器注册进 erispulse.adapter 组"""

    def _install(mapping: dict[str, Any]) -> None:
        fake = lambda group: [FakeEntryPoint(name, obj) for name, obj in mapping.items()]  # noqa: E731
        monkeypatch.setattr(adapter_mod, "entry_points_for_group", fake)
        monkeypatch.setattr(entrypoints_mod, "entry_points_for_group", fake)

    return _install


@pytest.fixture
def fake_module_entry_points(monkeypatch):
    """把 fake 模块注册进 erispulse.module 组"""

    def _install(mapping: dict[str, Any]) -> None:
        def _fake(_group: str):
            return [FakeEntryPoint(name, obj) for name, obj in mapping.items()]

        monkeypatch.setattr(module_mod, "entry_points_for_group", _fake)
        monkeypatch.setattr(entrypoints_mod, "entry_points_for_group", _fake)

    return _install


# ---- 适配器契约 ----


class AdapterConfig(BaseConfig):
    """可消费的声明式配置"""

    enabled: bool = True
    retries: int = 3


class GoodConverter(BaseConverter):
    """合法 OneBot12 事件转换器"""

    def convert(self, raw_event: dict[str, Any]) -> dict[str, Any]:
        event = self.build_base_event(
            {"event_id": "e1", "timestamp": 1700000000.5, "bot_id": "bot"}, "message"
        )
        event.update(
            {
                "type": "message",
                "detail_type": "private",
                "message_id": "m1",
                "user_id": "u1",
                "message": [{"type": "text", "data": {"text": "hi"}}],
            }
        )
        return event


class GoodAdapter(BaseAdapter):
    """满足全部契约的假适配器"""

    _platform = "good"
    min_sdk_version = "2.8.5"
    ConfigClass = AdapterConfig

    class Api(BaseAdapter.Api):
        async def get_supported_actions(self):
            return self._adapter.make_response(data=sorted(_DECLARED))

        async def get_status(self):
            return self._adapter.make_response(data={"good": True, "bots": []})

        async def get_version(self):
            return self._adapter.make_response(
                data={"impl": "GoodAdapter", "version": "1.0", "onebot_version": "12"}
            )

    class Send(BaseAdapter.Send):
        def Raw_ob12(self, message, **kwargs):
            async def _done():
                return self._adapter.make_response(data={"message_id": "s1"})

            return asyncio.ensure_future(_done())

    def __init__(self, sdk=None):
        super().__init__(sdk)
        self.convert = GoodConverter("good").convert

    async def start(self):
        """无外部连接"""

    async def shutdown(self):
        """无外部连接"""

    async def call_api(self, endpoint: str, **params) -> dict:
        if endpoint == "get_supported_actions":
            return self.make_response(data=sorted(_DECLARED))
        if endpoint == "get_status":
            return self.make_response(data={"good": True, "bots": []})
        if endpoint == "get_version":
            return self.make_response(
                data={"impl": "GoodAdapter", "version": "1.0", "onebot_version": "12"}
            )
        if endpoint == "get_self_info":
            return self.make_response(data={"user_id": "bot", "user_name": "good"})
        return self.make_error(retcode=10002, message="unsupported")


_DECLARED = frozenset({"get_supported_actions", "get_status", "get_version", "get_self_info"})


async def test_good_adapter_passes(fake_adapter_entry_points):
    fake_adapter_entry_points({"good": GoodAdapter})
    report = await assert_adapter_contract(GoodAdapter)
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert "entry_point.registered" in passed
    assert "actions.declared_recognized" in passed
    assert "actions.undeclared_return_10002" in passed
    assert "events.onebot12_invariants" in passed


async def test_good_adapter_with_raw_events(fake_adapter_entry_points):
    fake_adapter_entry_points({"good": GoodAdapter})
    report = await assert_adapter_contract(GoodAdapter, raw_events=[{"event_id": "1"}])
    assert report.ok


async def test_sdk_required_constructor_gets_singleton_injected(fake_adapter_entry_points):
    """__init__ 需要参数时按 AdapterManager 契约注入 SDK 单例"""
    from ErisPulse import sdk as sdk_singleton

    class SdkRequired(GoodAdapter):
        _platform = "sdkreq"
        injected: Any = None

        def __init__(self, sdk):
            type(self).injected = sdk
            super().__init__(sdk)

    fake_adapter_entry_points({"sdkreq": SdkRequired})
    report = await assert_adapter_contract(SdkRequired)
    assert report.ok
    assert SdkRequired.injected is sdk_singleton


async def test_no_arg_constructor_instantiated_bare(fake_adapter_entry_points):
    """__init__ 无参数时无参构造，不注入 SDK"""

    class BareAdapter(GoodAdapter):
        _platform = "bare"
        constructed = False

        def __init__(self):
            type(self).constructed = True
            super().__init__()
            self.convert = GoodConverter("bare").convert

    fake_adapter_entry_points({"bare": BareAdapter})
    report = await assert_adapter_contract(BareAdapter)
    assert report.ok
    assert BareAdapter.constructed


def _make_normalizing_adapter(name: str, normalization: Any = None) -> type:
    """构造把未知码 49001 归一化为 34100 的假适配器"""

    class NormalizingAdapter(GoodAdapter):
        _platform = name

        def _normalize_api_result(self, raw: Any, status_code: int = 0) -> dict:
            code = raw.get("code", 0) if isinstance(raw, dict) else 0
            return self.make_error(retcode=34100, message=str(code), raw=raw)

    if normalization is not None:
        NormalizingAdapter.ERROR_CODE_NORMALIZATION = normalization
    return NormalizingAdapter


def test_undeclared_normalization_is_reported(fake_adapter_entry_points):
    """未声明 ERROR_CODE_NORMALIZATION 的归一化仍判失败（白名单须显式声明）"""
    adapter = _make_normalizing_adapter("undeclared_norm")
    fake_adapter_entry_points({"undeclared_norm": adapter})
    with pytest.raises(AssertionError) as caught:
        asyncio.run(assert_adapter_contract(adapter))
    message = str(caught.value)
    assert "actions.failure_passthrough" in message
    assert "34100" in message


async def test_declared_normalization_is_exempt_and_verified(fake_adapter_entry_points):
    """声明的归一化映射豁免未知码透传，且声明与 normalize 钩子逐项一致"""
    adapter = _make_normalizing_adapter("declared_norm", {"49001": 34100})
    fake_adapter_entry_points({"declared_norm": adapter})
    report = await assert_adapter_contract(adapter)
    assert report.ok
    passed = {item.name for item in report.checks if item.status == "pass"}
    assert "actions.error_code_normalization" in passed
    assert "actions.failure_passthrough" in passed


def test_malformed_normalization_is_reported(fake_adapter_entry_points):
    """归一化声明形态非法 -> 失败且不作豁免"""
    adapter = _make_normalizing_adapter("bad_norm", {"unknown": "error"})
    fake_adapter_entry_points({"bad_norm": adapter})
    with pytest.raises(AssertionError) as caught:
        asyncio.run(assert_adapter_contract(adapter))
    message = str(caught.value)
    assert "actions.error_code_normalization" in message
    assert "actions.failure_passthrough" in message


def test_declared_but_unimplemented_is_reported(fake_adapter_entry_points):
    """声明 get_user_info 但 call_api 回 10002 -> 失败并给出动作名"""

    class BadDeclared(GoodAdapter):
        _platform = "baddecl"

        class Api(GoodAdapter.Api):
            async def get_supported_actions(self):
                return self._adapter.make_response(
                    data=[*sorted(_DECLARED), "get_user_info"]
                )

    fake_adapter_entry_points({"baddecl": BadDeclared})
    with pytest.raises(AssertionError) as caught:
        asyncio.run(assert_adapter_contract(BadDeclared))
    assert "actions.declared_recognized" in str(caught.value)
    assert "get_user_info" in str(caught.value)


def test_undeclared_action_returns_success_is_reported(fake_adapter_entry_points):
    """未声明 get_group_list 却返回成功 -> 失败"""

    class BadUndeclared(GoodAdapter):
        _platform = "badund"

        async def call_api(self, endpoint: str, **params) -> dict:
            if endpoint == "get_group_list":
                return self.make_response(data=[])
            return await super().call_api(endpoint, **params)

    fake_adapter_entry_points({"badund": BadUndeclared})
    with pytest.raises(AssertionError) as caught:
        asyncio.run(assert_adapter_contract(BadUndeclared))
    assert "actions.undeclared_return_10002" in str(caught.value)
    assert "get_group_list" in str(caught.value)


def test_meta_action_outbound_is_reported(fake_adapter_entry_points):
    """get_status 出站 -> 失败（本地动作不得外发）"""

    class OutboundMeta(GoodAdapter):
        _platform = "outmeta"

        class Api(GoodAdapter.Api):
            async def get_status(self):
                return await self._adapter.call_api("get_status")

        async def call_api(self, endpoint: str, **params) -> dict:
            if endpoint == "get_status":
                from ErisPulse import client

                await client.get("https://example.invalid/status")
                return self.make_response(data={"good": True, "bots": []})
            return await super().call_api(endpoint, **params)

    fake_adapter_entry_points({"outmeta": OutboundMeta})
    with pytest.raises(AssertionError) as caught:
        asyncio.run(assert_adapter_contract(OutboundMeta))
    message = str(caught.value)
    assert "actions.meta.get_status" in message
    assert "出站" in message


def test_invalid_conversion_is_reported(fake_adapter_entry_points):
    """转换产物缺字段 -> 失败"""

    class BadEvent(GoodConverter):
        def convert(self, raw_event: dict[str, Any]) -> dict[str, Any]:
            return {"type": "message", "platform": "badevent"}

    class BadEventAdapter(GoodAdapter):
        _platform = "badevent"

        def __init__(self, sdk=None):
            super().__init__(sdk)
            self.convert = BadEvent("badevent").convert

    fake_adapter_entry_points({"badevent": BadEventAdapter})
    with pytest.raises(AssertionError) as caught:
        asyncio.run(
            assert_adapter_contract(BadEventAdapter, raw_events=[{"event_id": "x"}])
        )
    assert "events.onebot12_invariants" in str(caught.value)


def test_unregistered_adapter_without_requirement(fake_adapter_entry_points):
    fake_adapter_entry_points({})
    report = asyncio.run(
        assert_adapter_contract(GoodAdapter, require_entry_point=False)
    )
    assert report.ok


async def test_entry_point_name_target_passes(fake_adapter_entry_points):
    """以入口点名调用时按解析出的组件类实例化"""
    fake_adapter_entry_points({"good": GoodAdapter})
    report = await assert_adapter_contract("good")
    assert report.ok


async def test_invalid_config_schema_is_reported(fake_adapter_entry_points):
    """ConfigClass schema 生成失败 -> 失败"""

    class BrokenConfig:
        pass

    class BrokenConfigAdapter(GoodAdapter):
        _platform = "brokenconf"
        ConfigClass = BrokenConfig

    fake_adapter_entry_points({"brokenconf": BrokenConfigAdapter})
    with pytest.raises(AssertionError) as caught:
        await assert_adapter_contract(BrokenConfigAdapter)
    assert "ConfigClass.schema" in str(caught.value)


# ---- 模块契约 ----


class ModuleConfig(BaseConfig):
    """可消费的模块配置"""

    enabled: bool = True


async def _good_command(_event):
    return None


class GoodModule(BaseModule):
    """满足全部契约的假模块"""

    ConfigClass = ModuleConfig

    @staticmethod
    def get_meta() -> ModuleMeta:
        return ModuleMeta(
            name="GoodModule",
            description="contract test module",
            version="1.0.0",
            author="ErisPulse",
            min_sdk_version="2.8.5",
            services=["ping"],
        )

    async def on_load(self, event):
        command("conf_good")(_good_command)
        return True

    async def on_unload(self, event):
        command.unregister("conf_good")
        return True

    def ping(self) -> str:
        """测试服务方法"""
        return "pong"


async def test_good_module_passes(fake_module_entry_points):
    fake_module_entry_points({"GoodModule": GoodModule})
    report = await assert_module_contract(GoodModule)
    assert report.ok
    names = {item.name for item in report.checks}
    assert "meta.fields" in names
    assert "services.whitelist" in names
    assert "lifecycle.load" in names
    assert "lifecycle.global_state_reset" in names
    assert "lifecycle.framework_reset" in names


async def test_missing_meta_fields_are_reported(fake_module_entry_points):
    class NoMeta(BaseModule):
        async def on_load(self, event):
            return True

        async def on_unload(self, event):
            return True

    fake_module_entry_points({"NoMeta": NoMeta})
    with pytest.raises(AssertionError) as caught:
        await assert_module_contract(NoMeta)
    message = str(caught.value)
    assert "meta.fields" in message
    assert "name" in message


async def test_missing_service_method_is_reported(fake_module_entry_points):
    class BadService(GoodModule):
        @staticmethod
        def get_meta() -> ModuleMeta:
            return ModuleMeta(
                name="BadService",
                description="x",
                version="1.0.0",
                author="test",
                min_sdk_version="2.8.5",
                services=["missing_method"],
            )

    fake_module_entry_points({"BadService": BadService})
    with pytest.raises(AssertionError) as caught:
        await assert_module_contract(BadService)
    assert "services.whitelist" in str(caught.value)
    assert "missing_method" in str(caught.value)


async def test_command_leak_is_reported(fake_module_entry_points):
    class LeakyModule(GoodModule):
        @staticmethod
        def get_meta() -> ModuleMeta:
            return ModuleMeta(
                name="LeakyModule",
                description="x",
                version="1.0.0",
                author="test",
                min_sdk_version="2.8.5",
            )

        async def on_load(self, event):
            from ErisPulse.Core.Event.command import command as command_handler

            await super().on_load(event)
            command_handler.commands["manual_leak"] = {"name": "manual_leak"}
            return True

        async def on_unload(self, event):
            return True

    fake_module_entry_points({"LeakyModule": LeakyModule})
    with pytest.raises(AssertionError) as caught:
        await assert_module_contract(LeakyModule)
    message = str(caught.value)
    assert "lifecycle.global_state_reset" in message
    assert "manual_leak" in message


async def test_lifecycle_can_be_skipped(fake_module_entry_points):
    fake_module_entry_points({"GoodModule": GoodModule})
    report = await assert_module_contract(GoodModule, exercise_lifecycle=False)
    assert report.ok
    assert any(item.name == "lifecycle.load_unload" for item in report.skips)


def test_unregistered_module_without_requirement(fake_module_entry_points):
    fake_module_entry_points({})
    report = asyncio.run(
        assert_module_contract(GoodModule, require_entry_point=False)
    )
    assert report.ok


async def test_module_class_attributes_fill_meta(fake_module_entry_points):
    """get_meta 未声明的字段可由类属性补齐"""

    class AttrMetaModule(GoodModule):
        name = "AttrMetaModule"
        version = "1.0.0"
        description = "class attribute meta"
        author = "test"
        min_sdk_version = "2.8.5"

        @staticmethod
        def get_meta() -> ModuleMeta:
            return ModuleMeta(name="AttrMetaModule")

    fake_module_entry_points({"AttrMetaModule": AttrMetaModule})
    report = await assert_module_contract(AttrMetaModule)
    assert report.ok
    assert not any(item.name == "meta.fields" and item.status == "fail" for item in report.checks)
