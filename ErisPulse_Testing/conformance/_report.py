"""
契约检查结果与断言报告

逐项记录 pass / fail / skip，断言函数在存在失败项时抛出 AssertionError，
消息包含全部失败详情与跳过原因，便于商店矩阵直接展示。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PASS = "pass"
FAIL = "fail"
SKIP = "skip"


@dataclass(frozen=True)
class CheckResult:
    """
    单项契约检查结果

    :ivar name: 检查项名称
    :ivar status: ``pass`` / ``fail`` / ``skip``
    :ivar detail: 失败原因或跳过说明
    """

    name: str
    status: str
    detail: str = ""


@dataclass
class ContractReport:
    """
    单个组件的契约检查报告

    :ivar subject: 被检查对象（组件类 / 入口点 / 脚手架类目）
    :ivar checks: 检查结果列表（按执行顺序）
    """

    subject: str
    checks: list[CheckResult] = field(default_factory=list)

    def record(self, name: str, passed: bool, detail: str = "") -> None:
        """
        记录一项检查结果

        :param name: 检查项名称
        :param passed: 是否通过
        :param detail: 失败原因（passed=False 时必填）
        """
        self.checks.append(CheckResult(name, PASS if passed else FAIL, detail))

    def skip(self, name: str, reason: str) -> None:
        """
        记录一项跳过检查

        :param name: 检查项名称
        :param reason: 跳过原因（版本门槛 / 无样本等）
        """
        self.checks.append(CheckResult(name, SKIP, reason))

    @property
    def failures(self) -> list[CheckResult]:
        """全部失败项"""
        return [item for item in self.checks if item.status == FAIL]

    @property
    def skips(self) -> list[CheckResult]:
        """全部跳过项"""
        return [item for item in self.checks if item.status == SKIP]

    @property
    def ok(self) -> bool:
        """是否存在失败项"""
        return not self.failures

    def format(self) -> str:
        """
        生成人类可读报告

        :return: 多行文本（失败项在前，随后跳过项，最后统计）
        """
        lines = [f"conformance report: {self.subject}"]
        lines.extend(f"  FAIL {item.name}: {item.detail}" for item in self.failures)
        lines.extend(f"  SKIP {item.name}: {item.detail}" for item in self.skips)
        passed = sum(1 for item in self.checks if item.status == PASS)
        lines.append(
            f"  {passed} passed, {len(self.failures)} failed, {len(self.skips)} skipped"
        )
        return "\n".join(lines)

    def raise_for_failures(self) -> ContractReport:
        """
        存在失败项时抛出 AssertionError

        :return: 自身（全部通过时便于链式使用）
        :raises AssertionError: 存在失败项时，消息为完整报告
        """
        if not self.ok:
            raise AssertionError(self.format())
        return self
