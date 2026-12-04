# CHG-20261203-002 — 将 JavaScript 纳入源码修复

| 字段 | 记录 |
| --- | --- |
| 日期与时区 | 2026-12-03，Asia/Singapore |
| 类型 | feature / policy / test |
| 流程版本 | [v0.26](../v0.26/README.md) → [v0.27](../v0.27/README.md) |
| 软件版本 | 当前包版本 `0.3.0a1`，本批无软件发行 |
| Git / PR | 本批未提交或打标签 |
| 需求来源 | 操作者要求长期支持能在现有隔离条件下验证的 JavaScript 修复 |
| 影响节点 | WF-04 准入、WF-05–08 派工与修订、WF-09 验证 |

## 问题与预期效果

Python 项目也可能在 JavaScript 前端出现独立缺陷。旧控制器拒绝这些源码改动，且默认容器缺少 Node.js。新增的 Node.js 路径以可复现的原版断言失败和修复后通过为发布依据。

## 修改前后

| 对象 | 修改前 | 修改后 |
| --- | --- | --- |
| 文件范围 | Python 源码和预留的 pytest 回归 | 增加 `.js`、`.mjs`、`.cjs` 源码。新票据可选一个预留 Node.js 回归路径。 |
| 独立复验 | 以 pytest 的退出码和 JUnit 为依据 | JS 改动需要 `node:test` 回归。控制器检查真实测试事件和改动文件语法，复跑仓库预设测试和检查。 |
| 镜像 | Python 和 pytest | 默认镜像同时提供 Python、pytest 与 Node.js 22。 |

## 验证与证据

- 默认 Docker 构建完成，断网容器实测 Node.js 22.23.5 可用。
- `uv run --no-sync --with pytest-xdist pytest -n 6 -q -m 'not docker and not live'` 通过 556 项。
- `OSS_TEST_DOCKER=1 OSS_TEST_RUNNER_IMAGE=oss-contributor-runner:0.1-javascript-verify .venv/bin/pytest -q tests/test_docker.py` 通过 10 项，覆盖真实容器隔离、Python 和 JavaScript 独立复验，以及 Node.js 回归拒绝运行时错误和空测试。原生聊天和 GitHub 发布使用合成替身。
- 在启用本机默认镜像后，`OSS_TEST_DOCKER=1 .venv/bin/pytest -q tests/test_docker.py -k 'javascript or node_regression'` 通过 2 项，包括最后补充的嵌套断言。
- 以真实 Docker 和合成模型、GitHub 适配器运行独立 CLI 的 JavaScript 路径，确认 ESM 源码修复能生成 Node.js 回归并完成独立验证。
- 已将通过验证的镜像切换到本机默认 runner 标签，保留先前镜像作回滚。已读回托管技能的源文件摘要、每日协调规则及暂停状态。
- 变更文件的 Ruff 检查及 7 个核心源码模块的定向 mypy 检查通过。全仓静态检查仍报告现有 CLI 默认参数和协调器类型问题。

## 风险与回滚

JavaScript 项目所需依赖应事先存在于经审查的镜像或离线工作区。仅 PyPI 安装流量可经现有代理。依赖尚未准备或需要额外浏览器环境的任务可能无法验证。维护者要求在现有测试中嵌入回归的授权仍使用 Python 专用入口。

回滚工作区源码、托管技能与默认 runner 镜像即可撤回功能。已有 JavaScript 补丁需在支持该验证器的版本复验后再发布或修订。历史终态不因支持语言变化而自动重排。

## 待观察与结果

记录符合范围的 JavaScript 候选数、独立复验通过数、因镜像或依赖受阻的数量及已发布 PR 数。实际贡献结果待观察。
