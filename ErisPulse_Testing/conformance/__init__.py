"""
组件一致性契约套件

商店矩阵安装组件后调用：适配器 / 模块的官方一致性用例。
断言函数离线运行，失败时抛出带逐项诊断的 AssertionError。

{!--< tips >!--}
1. ``await assert_adapter_contract(AdapterClass, raw_events=[...])``
2. ``await assert_module_contract(ModuleClass)``
3. 2.13-only 断言在旧版 SDK 上自动降级为 skip，不抛 ImportError
{!--< /tips >!--}
"""

from ._report import CheckResult, ContractReport
from .adapter import assert_adapter_contract
from .module import assert_module_contract

__all__ = [
    "CheckResult",
    "ContractReport",
    "assert_adapter_contract",
    "assert_module_contract",
]
