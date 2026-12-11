# ErisPulse-Testing 开发事项

你必须遵守以下规则：

## 协议与兼容
- 1. 官方测试工具包：TestBot、事件工厂、mock 适配器、回复记录与断言；经入口点组 `pytest11`（`erispulse_testing = ErisPulse_Testing.pytest_plugin`）自动注册 pytest 插件
- 2. 兼容承诺分层：核心功能兼容 `ErisPulse>=2.8.5`（PyPI 稳定版）；分发决策链/patch_dependency/中间件否决观测等高级功能需 2.9.0-dev+，经 `_compat.py` 特性探测自动降级，不得让稳定版腿 ImportError
- 3. CI 双版本腿（PyPI 稳定版 + Develop/v2 源码）持续验证兼容承诺；改动兼容面必须两腿都绿；required check job 名不得改名
- 4. 本包随 ErisPulse 2.9 正式发包，当前不单独发布；开发环境 SDK 取同级 Develop/v2 工作树 editable（`tool.uv.sources`），不被 PyPI 旧稳定版遮蔽

## 代码与测试
- 5. 公共方法完整 docstring（:param/:return/:raises）与类型标注；注释只写客观事实，不写设计缘由与历史叙事
- 6. 测试离线运行，禁止真实网络请求与读取用户 config；TestBot 复位框架全局单例状态，用例间不得残留状态
- 7. 修 bug 先有红测试；异常路径与正常路径同等对待；行为参数集中定义，不散落硬编码
- 8. 提交前通过 `ruff check .` 与 `pytest`（ruff 规则集见 pyproject.toml，与 CI 门禁一致）；uv.lock 随依赖变更提交

## 文档与发布
- 9. 用户可感知变更更新 CHANGELOG（净差异，不记过程）；版本号三处一致：pyproject.toml、包内 `__version__`、CHANGELOG
- 10. README 分语言（英 README.md + 中 README.zh-CN.md + 繁中/日/俄），简洁事实式；用法示例只走工具包公共 API，不展示绕过插件机制的内部 import

## 提交信息
- 11. 一行主题：Conventional Commits 类型前缀 + 中文概述；禁括号副标题、禁过程状态注记；细节归 CHANGELOG