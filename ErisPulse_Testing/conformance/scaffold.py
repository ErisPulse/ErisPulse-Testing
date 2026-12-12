"""
``epsdk create`` 脚手架契约断言

在临时目录生成脚手架（module / adapter / cli / driver.storage）→ 本地
构建 wheel → 离线安装到独立 target → 子进程验证入口点加载与最小实例化
→ 清理。构建后端缺失等依赖网络的环节记录为 skip 并注明原因。

{!--< tips >!--}
1. ``assert_scaffold_contract(epsdk_create, "module")``
2. 安装固定 ``--no-index --no-deps``，断言过程不访问网络
{!--< /tips >!--}
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .._compat import create_types, has_driver_category_option
from ._report import ContractReport

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - 3.10 走 tomli（SDK 依赖）
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None  # type: ignore[assignment]

KINDS = ("module", "adapter", "cli", "driver")
ENTRY_POINT_GROUPS = {
    "module": "erispulse.module",
    "adapter": "erispulse.adapter",
    "cli": "erispulse.cli.commands",
    "driver": "erispulse.driver.storage",
}
DEFAULT_TIMEOUT = 300.0


@dataclass(frozen=True)
class ScaffoldResult:
    """
    单个脚手架类目的检查结果

    :ivar kind: 脚手架类目
    :ivar status: ``pass`` / ``skip`` / ``fail``
    :ivar detail: 结果说明
    """

    kind: str
    status: str
    detail: str = ""


def _run(
    cmd: list[str],
    *,
    cwd: Path,
    timeout: float = DEFAULT_TIMEOUT,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """运行子进程并捕获输出（pip/uv 强制离线环境变量）"""
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["PIP_NO_INDEX"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )


def _module_available(name: str) -> bool:
    """当前解释器是否可导入指定模块"""
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _project_name(kind: str) -> str:
    """生成唯一 PascalCase 组件名"""
    return f"Conf{kind.capitalize()}{uuid.uuid4().hex[:8]}"


def _snake(name: str) -> str:
    """PascalCase → snake_case（与 CLI 脚手架同一规则）"""
    value = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name)
    value = re.sub(r"(?<=[A-Z])([A-Z])(?=[a-z])", r"_\1", value)
    return value.lower().lstrip("_")


def _read_pyproject(project_dir: Path) -> dict[str, Any]:
    """读取脚手架 pyproject.toml；不可解析时返回空字典"""
    if tomllib is None:
        return {}
    try:
        with (project_dir / "pyproject.toml").open("rb") as fh:
            data = tomllib.load(fh)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _entry_point_name(project_dir: Path, kind: str, name: str) -> str:
    """从 pyproject 读取脚手架声明的入口点名，读不到时按命名规则推导"""
    groups = _read_pyproject(project_dir).get("project", {}).get("entry-points", {})
    mapping = groups.get(ENTRY_POINT_GROUPS[kind]) if isinstance(groups, dict) else None
    if isinstance(mapping, dict) and mapping:
        return str(next(iter(mapping)))
    return name if kind in ("module", "adapter") else _snake(name)


def epsdk_create(kind: str, name: str, workdir: Path) -> Path:
    """
    调用 ``epsdk create`` 生成脚手架项目

    :param kind: 脚手架类目（module / adapter / cli / driver）
    :param name: 组件名（PascalCase）
    :param workdir: 输出目录
    :return: 项目目录
    :raises RuntimeError: 生成失败或未产出 pyproject.toml 时
    """
    cmd = [
        sys.executable,
        "-m",
        "ErisPulse",
        "--no-banner",
        "--no-color",
        "create",
        kind,
        "--name",
        name,
        "--description",
        "conformance scaffold",
        "--author",
        "ErisPulse",
        "--email",
        "dev@example.invalid",
        "--homepage",
        "https://example.invalid",
        "--output",
        str(workdir),
    ]
    if kind == "driver":
        if not has_driver_category_option():
            raise RuntimeError("当前 SDK 的 create driver 不支持 --driver-category")
        cmd.extend(["--driver-category", "storage"])
    result = _run(cmd, cwd=workdir)
    if result.returncode != 0:
        raise RuntimeError(
            f"epsdk create {kind} 退出码 {result.returncode}: "
            f"{(result.stdout or '')[-800:]}{(result.stderr or '')[-800:]}"
        )
    project_dir = workdir / name
    if not (project_dir / "pyproject.toml").is_file():
        raise RuntimeError(f"脚手架未生成 pyproject.toml: {project_dir}")
    return project_dir


def _build_wheel(project_dir: Path, timeout: float) -> tuple[Path | None, str]:
    """
    本地构建 wheel（无构建隔离、无网络）

    :param project_dir: 脚手架项目目录
    :param timeout: 子进程超时秒数
    :return: (wheel 路径, skip 原因)；构建成功时原因为空串
    """
    backend = (
        _read_pyproject(project_dir).get("build-system", {}).get("build-backend")
        or "setuptools.build_meta:__legacy__"
    )
    backend = str(backend)
    backend_module = backend.split(".")[0].split(":")[0] or "setuptools"
    if not _module_available(backend_module):
        return None, f"构建后端 {backend_module} 未安装，离线模式跳过 wheel 构建"
    attempts: list[list[str]] = []
    if backend.startswith("hatchling"):
        attempts.append([sys.executable, "-m", "hatchling", "build", "-t", "wheel"])
    if _module_available("pip"):
        attempts.append(
            [
                sys.executable,
                "-m",
                "pip",
                "wheel",
                "--no-build-isolation",
                "--no-deps",
                "-w",
                "dist",
                ".",
            ]
        )
    if not attempts:
        return None, "无可用构建器（hatchling CLI 与 pip 均不可用），跳过 wheel 构建"
    errors: list[str] = []
    for cmd in attempts:
        result = _run(cmd, cwd=project_dir, timeout=timeout)
        wheels = sorted((project_dir / "dist").glob("*.whl"))
        if result.returncode == 0 and wheels:
            return wheels[0], ""
        errors.append(
            f"{' '.join(cmd[1:])} 退出码 {result.returncode}: "
            f"{(result.stderr or result.stdout or '')[-400:]}"
        )
    raise RuntimeError(f"wheel 构建失败: {'; '.join(errors)}")


def _install_wheel(wheel: Path, target: Path, timeout: float) -> str:
    """
    离线安装 wheel 到独立 target

    依次尝试 ``uv pip install`` / ``pip install``（均 ``--no-index --no-deps``），
    两者都不可用时按 wheel 格式直接解包。

    :param wheel: wheel 路径
    :param target: 安装目录
    :param timeout: 子进程超时秒数
    :return: 实际使用的安装方式
    :raises RuntimeError: 安装器失败且无法解包时
    """
    target.mkdir(parents=True, exist_ok=True)
    attempts: list[tuple[list[str], str]] = []
    uv = shutil.which("uv")
    if uv:
        attempts.append(
            (
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    sys.executable,
                    "--no-index",
                    "--no-deps",
                    "--target",
                    str(target),
                    str(wheel),
                ],
                "uv pip install",
            )
        )
    if _module_available("pip"):
        attempts.append(
            (
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--no-deps",
                    "--target",
                    str(target),
                    str(wheel),
                ],
                "pip install",
            )
        )
    errors: list[str] = []
    for cmd, label in attempts:
        result = _run(cmd, cwd=target.parent, timeout=timeout)
        if result.returncode == 0:
            return label
        errors.append(f"{label} 退出码 {result.returncode}: {(result.stderr or '')[-300:]}")
    try:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(target)
    except Exception as e:
        raise RuntimeError(f"wheel 安装失败: {'; '.join(errors)}; 解包失败 {e}") from e
    return "zip 解包" + (f"（{'；'.join(errors)}）" if errors else "")


_VERIFY_SCRIPT = r'''
import importlib.metadata as md
import json
import sys

group, name, kind = sys.argv[1], sys.argv[2], sys.argv[3]
entries = [item for item in md.entry_points(group=group) if item.name == name]
if not entries:
    raise SystemExit("missing entry point %r in group %r" % (name, group))
loaded = entries[0].load()
result = {"kind": kind, "entry": name, "loaded": True}


class _StubLogger:
    """模块脚手架构造期所需的最小 logger 桩"""

    def get_child(self, *_args, **_kwargs):
        return self

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


class _StubSDK:
    """模块脚手架构造期所需的最小 SDK 桩"""

    logger = _StubLogger()
    storage = None
    adapter = None
    client = None


def _instantiate(obj, kind):
    cls = obj if isinstance(obj, type) else type(obj)
    factories = [cls, lambda: cls(None)]
    if kind == "module":
        factories.append(lambda: cls(_StubSDK()))
    errors = []
    for factory in factories:
        try:
            return cls, factory()
        except Exception as e:
            errors.append("%s: %s" % (type(e).__name__, e))
    raise SystemExit("instantiation failed: %s" % "; ".join(errors))


if kind in ("module", "adapter"):
    cls, instance = _instantiate(loaded, kind)
    result["class"] = cls.__name__
    if kind == "module":
        meta = cls.get_meta() if hasattr(cls, "get_meta") else None
        result["meta"] = None if meta is None else type(meta).__name__
    else:
        result["platform"] = getattr(cls, "_platform", None)
elif kind == "cli":
    cls, instance = _instantiate(loaded, kind)
    result["class"] = cls.__name__
    result["command"] = getattr(instance, "name", None)
elif kind == "driver":
    from ErisPulse.Core.storage import get_registered_backends
    backends = get_registered_backends()
    result["backends"] = sorted(backends)
    result["registered"] = name in backends
print(json.dumps(result, ensure_ascii=False))
'''


def _verify_install(
    target: Path,
    group: str,
    name: str,
    kind: str,
    timeout: float,
) -> dict[str, Any]:
    """
    子进程验证入口点可加载与最小实例化

    :param target: wheel 安装目录
    :param group: 入口点组
    :param name: 入口点名
    :param kind: 脚手架类目
    :param timeout: 子进程超时秒数
    :return: 验证脚本输出的 JSON 负载
    :raises RuntimeError: 验证失败或输出不可解析时
    """
    existing = os.environ.get("PYTHONPATH")
    python_path = str(target) + (os.pathsep + existing if existing else "")
    result = _run(
        [sys.executable, "-c", _VERIFY_SCRIPT, group, name, kind],
        cwd=target.parent,
        timeout=timeout,
        env_overrides={"PYTHONPATH": python_path},
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"入口点验证失败: {(result.stdout or '')[-800:]}{(result.stderr or '')[-800:]}"
        )
    try:
        return json.loads((result.stdout or "").strip().splitlines()[-1])
    except Exception as e:
        raise RuntimeError(f"验证脚本输出不可解析: {result.stdout!r}") from e


def _check_minimal_instance(
    report: ContractReport,
    kind: str,
    entry_name: str,
    payload: dict[str, Any],
) -> None:
    """校验验证负载中的最小实例化结果"""
    if kind == "driver":
        report.record(
            "scaffold.instantiate",
            bool(payload.get("registered")),
            f"存储后端未注册，已注册: {payload.get('backends')}",
        )
        return
    report.record(
        "scaffold.instantiate",
        bool(payload.get("class")),
        f"未返回实例化类: {payload}",
    )
    if kind == "cli":
        report.record(
            "scaffold.command_name",
            payload.get("command") == entry_name,
            f"命令名 {payload.get('command')!r} 与入口点 {entry_name!r} 不一致",
        )


def _run_contract(
    report: ContractReport,
    create_fn: Any,
    kind: str,
    workdir: Path,
    timeout: float,
) -> None:
    """执行生成 / 构建 / 安装 / 验证闭环，结果写入报告"""
    name = _project_name(kind)
    try:
        project_dir = Path(create_fn(kind, name, workdir) or (workdir / name))
    except Exception as e:
        report.record("scaffold.create", False, f"{type(e).__name__}: {e}")
        return
    pyproject = project_dir / "pyproject.toml"
    report.record(
        "scaffold.create",
        pyproject.is_file(),
        f"未生成 pyproject.toml: {project_dir}",
    )
    if not pyproject.is_file():
        return

    wheel, skip_reason = _build_wheel(project_dir, timeout)
    if wheel is None:
        report.skip("scaffold.build", skip_reason)
        return
    report.record("scaffold.build", True, wheel.name)

    target = workdir / f"site-{kind}"
    try:
        method = _install_wheel(wheel, target, timeout)
    except Exception as e:
        report.record("scaffold.install", False, f"{type(e).__name__}: {e}")
        return
    report.record("scaffold.install", True, method)

    group = ENTRY_POINT_GROUPS[kind]
    entry_name = _entry_point_name(project_dir, kind, name)
    try:
        payload = _verify_install(target, group, entry_name, kind, timeout)
    except Exception as e:
        report.record("scaffold.entry_point", False, f"{type(e).__name__}: {e}")
        return
    report.record("scaffold.entry_point", True, f"{group}:{entry_name}")
    _check_minimal_instance(report, kind, entry_name, payload)


def assert_scaffold_contract(
    create_fn: Any,
    kind: str,
    *,
    workdir: Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> ContractReport:
    """
    断言 ``epsdk create`` 单类脚手架端到端契约

    流程：临时目录生成项目 → 本地构建 wheel → 离线安装到独立 target →
    子进程加载入口点并最小实例化 → 清理。当前 SDK 不支持该类目（如
    ``cli`` / ``driver`` 为 2.13 起）时记录 skip；构建后端未安装等依赖
    网络的环节记录 skip 并注明原因。

    :param create_fn: 脚手架生成函数，签名 ``(kind, name, workdir) -> 项目目录或 None``
    :param kind: 脚手架类目（module / adapter / cli / driver）
    :param workdir: 工作目录（None 时创建临时目录并在结束后删除）
    :param timeout: 单次子进程超时秒数
    :return: 契约报告（全部通过时可通过 ``report.format()`` 查看明细）
    :raises ValueError: kind 不是四类脚手架之一时
    :raises AssertionError: 存在失败项时，消息为完整报告
    """
    if kind not in KINDS:
        raise ValueError(f"unknown scaffold kind {kind!r}; expected one of {KINDS}")
    report = ContractReport(subject=f"epsdk create {kind}")
    supported = create_types()
    if kind not in supported:
        report.skip(
            "scaffold.supported",
            f"当前 SDK 的 epsdk create 不支持 {kind!r}（支持: {sorted(supported)}）",
        )
        return report.raise_for_failures()
    owns_dir = workdir is None
    base = workdir or Path(tempfile.mkdtemp(prefix="ep-conformance-scaffold-"))
    try:
        _run_contract(report, create_fn, kind, base, timeout)
    finally:
        if owns_dir:
            shutil.rmtree(base, ignore_errors=True)
    return report.raise_for_failures()


def run_scaffold_checks(
    create_fn: Any = epsdk_create,
    kinds: tuple[str, ...] = KINDS,
    *,
    workdir: Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[ScaffoldResult]:
    """
    运行四类脚手架契约检查并汇总结果

    :param create_fn: 脚手架生成函数（签名同 :func:`assert_scaffold_contract`）
    :param kinds: 待检查类目（默认四类）
    :param workdir: 工作目录（None 时逐类目使用临时目录）
    :param timeout: 单次子进程超时秒数
    :return: 每个类目的结果
    """
    results: list[ScaffoldResult] = []
    for kind in kinds:
        try:
            report = assert_scaffold_contract(create_fn, kind, workdir=workdir, timeout=timeout)
        except AssertionError as e:
            results.append(ScaffoldResult(kind, "fail", str(e)))
            continue
        if report.checks and all(item.status == "skip" for item in report.checks):
            results.append(ScaffoldResult(kind, "skip", report.checks[0].detail))
        else:
            passed = [item for item in report.checks if item.status == "pass"]
            detail = passed[-1].name if passed else ""
            results.append(ScaffoldResult(kind, "pass", detail))
    return results


__all__ = [
    "DEFAULT_TIMEOUT",
    "ENTRY_POINT_GROUPS",
    "KINDS",
    "ScaffoldResult",
    "assert_scaffold_contract",
    "epsdk_create",
    "run_scaffold_checks",
]
