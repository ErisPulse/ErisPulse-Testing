"""
离线出站守卫

契约探针在进程内调用适配器 call_api。守卫把 SDK HTTP 客户端替换为记录型
失败响应桩，并阻断 DNS / 事件循环建连，从而区分「本地应答」与「外发」：
本地动作不应触发任何出站，平台失败透传则以外发桩的原始码为期望值。

{!--< internal-use >!--}
仅供 conformance 断言使用，不修改任何组件文件。
"""

from __future__ import annotations

import asyncio
import socket
from typing import Any, ClassVar


class OutboundBlockedError(RuntimeError):
    """出站被守卫阻断时抛出的异常"""


class _StubResponse:
    """
    模拟 SDK ``HttpResponse`` 的失败响应桩

    :param retcode: 平台原始错误码（写入响应体的多个常见字段）
    :param message: 平台错误消息
    """

    status = 200
    ok = True
    headers: ClassVar[dict[str, str]] = {}
    url = "https://conformance.invalid/"
    cookies: ClassVar[dict[str, str]] = {}

    def __init__(self, retcode: int, message: str):
        self._retcode = retcode
        self._message = message
        self._payload = {
            "code": retcode,
            "retcode": retcode,
            "err_code": retcode,
            "error_code": retcode,
            "message": message,
            "msg": message,
        }

    @property
    def text(self) -> str:
        """响应文本（JSON 形态）"""
        return str(self._payload)

    @property
    def content(self) -> bytes:
        """响应字节"""
        return self.text.encode()

    async def json(self, **_kwargs: Any) -> dict[str, Any]:
        """解析响应体"""
        return dict(self._payload)

    async def read(self) -> bytes:
        """读取响应体"""
        return self.content

    def raise_for_status(self) -> None:
        """桩响应始终视为 HTTP 成功（错误经响应体表达）"""


class OutboundGuard:
    """
    离线出站守卫

    进入上下文时替换 ``ErisPulse.client`` 的 HTTP 方法并阻断 DNS / 建连；
    退出时逐项还原。

    :param retcode: 出站桩返回的平台错误码
    :param stub_message: 出站桩错误消息
    """

    def __init__(self, *, retcode: int = 49001, stub_message: str = "conformance probe"):
        self.retcode = retcode
        self.stub_message = stub_message
        self.client_calls: list[str] = []
        self.blocked_calls: list[str] = []
        self._restore: list[tuple[Any, str, Any, bool]] = []

    @property
    def triggered(self) -> bool:
        """是否发生任何出站尝试"""
        return bool(self.client_calls or self.blocked_calls)

    @property
    def summary(self) -> str:
        """出站尝试摘要（错误消息用）"""
        return ", ".join([*self.client_calls, *self.blocked_calls]) or "none"

    def _patch_attr(self, owner: Any, name: str, value: Any) -> None:
        had_own = name in getattr(owner, "__dict__", {})
        previous = getattr(owner, name, None)
        setattr(owner, name, value)
        self._restore.append((owner, name, previous, had_own))

    def _make_client_method(self, method: str):
        async def _stub(url: str = "", *_args: Any, **_kwargs: Any) -> _StubResponse:
            self.client_calls.append(f"client.{method}: {url}")
            return _StubResponse(self.retcode, self.stub_message)

        return _stub

    def _install_client_stub(self) -> None:
        try:
            import ErisPulse

            client = getattr(ErisPulse, "client", None)
        except Exception:
            client = None
        if client is None:
            return
        for method in ("request", "get", "post", "put", "delete", "patch"):
            if callable(getattr(client, method, None)):
                self._patch_attr(client, method, self._make_client_method(method))

    def _install_network_block(self) -> None:
        original_getaddrinfo = socket.getaddrinfo

        def _blocked_getaddrinfo(host: Any, *_args: Any, **_kwargs: Any):
            self.blocked_calls.append(f"dns: {host}")
            raise OutboundBlockedError(f"network access blocked by conformance guard: {host}")

        self._patch_attr(socket, "getaddrinfo", _blocked_getaddrinfo)
        original_create_connection = asyncio.BaseEventLoop.create_connection

        async def _blocked_create_connection(_loop: Any, *_args: Any, **_kwargs: Any):
            self.blocked_calls.append("loop.create_connection")
            raise OutboundBlockedError("network access blocked by conformance guard")

        self._patch_attr(asyncio.BaseEventLoop, "create_connection", _blocked_create_connection)
        # 保留原函数引用，避免 linter 误判未使用
        del original_getaddrinfo, original_create_connection

    def __enter__(self) -> OutboundGuard:
        self._install_client_stub()
        self._install_network_block()
        return self

    def __exit__(self, *_exc_info: Any) -> None:
        for owner, name, previous, had_own in reversed(self._restore):
            if had_own:
                setattr(owner, name, previous)
            else:
                try:
                    delattr(owner, name)
                except AttributeError:
                    pass
        self._restore.clear()
