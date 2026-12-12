"""
组件一致性契约套件

商店矩阵安装组件后调用：适配器 / 模块的官方一致性用例。
断言函数离线运行，失败时抛出带逐项诊断的 AssertionError。

{!--< tips >!--}
1. ``await assert_adapter_contract(AdapterClass, raw_events=[...])``
2. ``await assert_module_contract(ModuleClass)``
3. ``assert_cli_contract("entry-name")`` / ``assert_scaffold_contract(epsdk_create, "module")``
4. 2.13-only 断言在旧版 SDK 上自动降级为 skip，不抛 ImportError
{!--< /tips >!--}
"""

from ._report import CheckResult, ContractReport
from .adapter import assert_adapter_contract
from .cli import assert_cli_contract
from .module import assert_module_contract
from .scaffold import ScaffoldResult, assert_scaffold_contract, epsdk_create, run_scaffold_checks

__all__ = [
    "CheckResult",
    "ContractReport",
    "ScaffoldResult",
    "assert_adapter_contract",
    "assert_cli_contract",
    "assert_module_contract",
    "assert_scaffold_contract",
    "epsdk_create",
    "run_scaffold_checks",
]
