# CHG-20261204-005 — CI 使用声明支持 Node.js 24 的 Actions

| 字段 | 记录 |
| --- | --- |
| 日期与时区 | 2026-12-04，Asia/Shanghai |
| 类型 | ci / maintenance |
| 流程版本 | [Workflow v0.28](../v0.28/README.md) |
| 软件版本 | 0.3.0a1 |
| Git / PR | 核查基线为 `a2cc506`。本记录撰写时尚未提交本批变更。 |
| 需求来源 | 工程维护，处理 GitHub 托管 CI 的 Node.js 20 弃用告警 |
| 影响节点 | 项目 CI 的代码检出和工具安装，覆盖 Python 检查矩阵及 Docker 验收任务 |

## 问题与预期效果

基线 CI 的四项作业均通过，Docker 作业仍报告旧 Actions 声明使用 Node.js 20，托管 runner 实际强制使用 Node.js 24。更新固定依赖，让声明与实际执行环境一致。[基线 CI](https://github.com/Rainyyyyyyy111/autonomous-oss-contributor/actions/runs/47266025440)

## 修改前后

| 操作 | 旧引用 | 新引用 |
| --- | --- | --- |
| 检出仓库 | checkout v4，`11d5960` | checkout v7.0.1，`3d3c42e` |
| 安装 uv | setup-uv v6，`d0cc045` | setup-uv v10.4.2，`36300ba` |

[CI 配置](../../../.github/workflows/ci.yml)在两个作业中均固定完整提交 SHA。新版 setup-uv 默认优先使用 Astral 镜像，两处显式指定 `download-from-astral-mirror: false`，继续从 GitHub 获取 uv。两个作业都安装 uv 0.12.1，工作流沿用只读权限、关闭凭据持久化及 uv 缓存的设置。[checkout 官方发布](https://github.com/actions/checkout/releases/tag/v7.0.1) · [setup-uv 官方发布](https://github.com/astral-sh/setup-uv/releases/tag/v10.4.2)

## 验证与证据

- 通过 GitHub API 核实两个发布标签的完整提交 SHA，提交签名均获验证。逐个读取新旧 SHA 的 `action.yml`，新版本的 `runs.using` 均为 `node24`，旧版本均为 `node20`。[checkout 元数据](https://github.com/actions/checkout/blob/3d3c42e5aac5ba805825da76410c181273ba90b1/action.yml) · [setup-uv 元数据](https://github.com/astral-sh/setup-uv/blob/36300bab3f61b84e19f32b6bd26b7897f3c7e951/action.yml)
- 用 Ruby Psych 解析 CI 及两个新版 Action 的 YAML，核对全部四个调用的输入名和必填项。与基线逐项比较，差异仅有引用和镜像选择。新版 setup-uv 内置清单含 uv 0.12.1 的 Linux x86-64 和 macOS ARM64 校验值。[上游校验清单](https://github.com/astral-sh/setup-uv/blob/36300bab3f61b84e19f32b6bd26b7897f3c7e951/src/download/checksum/known-checksums.json)
- `git diff --check` 通过。本次本地检查验证了依赖和工作流结构，托管执行结果需以新提交的 CI 记录核对。

## 风险与回滚

新版 Actions 需要支持 Node.js 24 的 runner。项目使用 GitHub 托管 runner。若升级导致检出或工具安装失败，可恢复基线中四处固定引用，同时移除新版专有的镜像选择输入。

## 待观察与结果

首轮推送后按提交记录四项 CI 作业的完成状态、是否仍有 Node.js 20 弃用告警，以及工具安装是否成功。基线通过 4/4 项作业，新依赖的托管结果待观察。

2026-12-04 复核：提交 `fc27798` 的托管作业全部通过（Linux 两种 Python 版本、macOS 和 Docker）。读取四个作业的全部注解，Node.js 20 弃用告警为 0 条。macOS 的队列容量提示为普通通知。[本次 CI 运行](https://github.com/Rainyyyyyyy111/autonomous-oss-contributor/actions/runs/47267160940)
