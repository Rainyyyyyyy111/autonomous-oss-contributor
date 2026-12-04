# 项目展示与简历：Autonomous OSS Contributor

项目定位：**面向开源缺陷修复的自动化 Agent 系统**。一次配置仓库与预算后，自动筛选 Issue、调度独立修复会话、验证补丁、发布 PR，并跟进 CI 与维护者反馈。Python 控制器负责确定性的权限、预算、状态和质量门槛，模型负责分析与代码修改。

技术栈：Python 3.12、Pydantic、Typer、SQLite WAL、Docker、GitHub CLI、Codex 原生会话与 heartbeat、pytest、GitHub Actions。可选本地 Web UI 以标准库 HTTP 服务提供状态查看与首次配置。

## 简历可用版本

**Autonomous OSS Contributor｜自动化开源贡献 Agent｜个人项目**

- 设计并实现配置驱动的自动化贡献闭环，覆盖 Issue 发现与排序、独立修复会话调度、容器验证、PR 发布和 CI/Review 跟进，正常流程无需逐 Issue 人工派单。
- 基于 SQLite 构建持久化任务状态、会话租约、检查点与额度账本，支持重启续接、发布中断对账、幂等结算及有限修订；取消任务需确认会话终止后才释放执行位。
- 实现独立 Docker 质量门槛：原始基线通过、新回归在原代码断言失败、修复后回归与完整测试通过；结合白名单、受保护文件、补丁规模、工具调用与每日预算约束自动化执行。
- 建立版本化反馈记忆、调用溯源及固定评测体系，并提供 10 场景自动化验收演练，覆盖故障恢复、重复提交防护、质量拦截、权限范围及反馈修订，可在 CI 中重复执行。

压缩成两条时：

> 构建面向开源缺陷修复的自动化 Agent，贯通 Issue 筛选、独立会话调度、Docker 红绿验证、PR 发布与反馈修订；以 SQLite 持久化状态和预算，实现重启续接、发布恢复、幂等结算及确认停止。
>
> 建立白名单与工具调用约束、受保护文件和独立回归门槛，并实现 14 案例固定控制器评测与 10 场景自动化验收演练，支持 CI 重复验证与可审计证据输出。

一句话版本：

> 开发自动化开源贡献 Agent，实现从 Issue 到经独立验证的 PR 及反馈修订闭环，具备持久化调度、故障恢复、预算控制和容器隔离。

如果需要量化，使用下方实际验收报告中的分子/分母及执行范围。已有三个上游 PR 及各自验证记录见[验证文档](validation.md)；它们属于先前的桌面协调贡献，不能写成当前封装调度器全自动运行的三次成功，也不能把提交数量写成合并数量。

## 五分钟演示

先准备本地环境与 runner。以下命令在本仓库运行，不需要 GitHub/Codex 登录；Docker 必须运行。

```sh
uv sync --locked --extra dev
docker build -t oss-contributor-runner:0.1 src/oss_contributor/runtime
uv run oss-contributor rehearse --output /tmp/autopilot-rehearsal.json
uv run oss-contributor evaluate --output /tmp/controller-evaluation.json
uv run oss-contributor ui --demo
```

镜像已经准备好时跳过构建。也可向两个验收命令传 `--image sha256:实际本地镜像摘要`。命令只查本地镜像，不自动拉取或改动已配置的生产镜像。验收任一场景/案例未通过会返回非零退出码；JSON 保留逐项观测值与预期值。

| 时间 | 展示内容 | 要讲清的设计 |
| --- | --- | --- |
| 0–1 分钟 | UI 演示态中的队列、状态、预算、验证和反馈 | 一次配置后自动执行；演示态使用合成数据 |
| 1–2 分钟 | `rehearse` 的 restart_and_idempotency 与 lost_publication_response | 真实关闭并重新打开 SQLite；保留聊天标识/游标；已创建 PR 的丢失响应不会导致重复 PR |
| 2–3 分钟 | wrong_patch、protected_file 和独立验证的退出码 `[0,1,0,0]` | 工作者的“已修好”只作为输入；控制器独立证明红→绿及全套通过 |
| 3–4 分钟 | 三种预算、暂停/停止确认、固定 PR 范围 | 恢复运行不清预算、不提前释放未确认停止的会话、不扩大任务范围 |
| 4–5 分钟 | feedback_revision、固定评测与 CI 配置 | 反馈触发新任务、再次验证；持续集成重复验收系统契约 |

`rehearse` 使用真实 Desktop/Engine/Store/WorkerTools；源代码与测试在真实 Docker 中执行。GitHub 是内存替身，原生聊天是脚本化交接，评审也是合成输入。它不演示真实模型解题质量、真实 App 聊天终止或外部 CI，也不创建上游 PR。临时状态逐场景隔离并自动清理，报告仅保留合成观测值。`ui --demo` 与验收报告独立，界面数据不会冒充本次验收结果。

## 面试时可展开的设计

```mermaid
flowchart LR
    A[一次配置 白名单与预算] --> B[候选发现与排序]
    B --> C[SQLite 任务与会话租约]
    C --> D[新原生修复会话]
    D --> E[干净 Docker 独立红绿与全套验证]
    E --> F[发布意图与远端对账]
    F --> G[PR 与当前 Head 的 CI/Review]
    G --> H[有界修订与反馈记忆]
    H --> C
```

**如何避免模型自己给自己打分？** 模型交接只包含评估、补丁和解释。控制器绑定基准与配置，重新取得源码、在干净容器运行回归和完整测试，验证报告由控制器生成。源码、配置或上游发生变化时不能直接沿用旧报告。

**为什么 PR 发布不能简单重试？** 网络超时可能发生在远端已经创建 PR 之后。本地先保存发布意图，恢复时查询远端状态并对账。重试次数和窗口受限，外部 Head 变化会阻断自动覆盖。

**如何处理取消竞态？** 暂停会阻止新增工作；活动原生会话先进入取消状态。即使重启或恢复，执行位与预留仍保留到协调器确认原会话停止。原生终止确认由 App 协调器提供，Python 无法独立证明宿主会话已结束。

**“学习”具体改变什么？** 反馈按来源、版本、时效与处理状态归档，后续任务获得相关预防检查项；已观测的合并记录只提供有上限的仓库排序加分。不会让原始评论改写权限、代码或验证政策。

**自动化的运行条件是什么？** 操作人员先配置仓库政策、命令、范围和预算，并启动原生协调 heartbeat。桌面 App 与机器需保持运行和唤醒。长期无人值守稳定性及真实远端 CI 失败后的完整修订尚待实测。

## 代码与证据入口

2026-11-02 本批实际验收：默认全套 **428 passed / 9 skipped**；另行 Docker 集成 **8 passed**；[自动化演练](workflows/evidence/2026-11-02-autopilot-rehearsal-v1.json) **10/10 场景、78/78 检查通过**；[固定评测](workflows/evidence/2026-11-02-showcase-controller-eval-v1.json) **14/14 决策符合预期**。默认跳过项含上述 8 个 Docker 测试及 1 个未运行的真实模型集成；不要把两次测试相加为互不重叠的样本。

| 要讲的能力 | 可核对的实现/资料 |
| --- | --- |
| 自动发现与筛选 | `src/oss_contributor/selection.py`、`engine.py` |
| 持久化调度与恢复 | `desktop.py`、`store.py`、`tests/test_desktop.py` |
| 独立验证与容器边界 | `engine.py`、`sandbox.py`、`runtime/`、`tests/test_docker.py` |
| 原生工具约束与重试 | `worker_tools.py`、`tool_guard.py`、`retries.py` |
| 反馈与溯源 | `learning.py`、`accounting.py` |
| 10 场景验收 | `rehearsal.py`、`tests/test_rehearsal.py` |
| 固定 14 案例评测 | [评测说明](evaluation.md)、`resources/controller-eval-v1.json` |
| CI 与发布包 | `.github/workflows/ci.yml`、`scripts/smoke_wheel.py` |
| 当前流程与历次演变 | [Workflow 档案](workflows/README.md) |

本次开发与验收记录见 [CHG-20261102-004](workflows/changes/2026-11-02-004-autopilot-rehearsal.md)。包仍为实验性 `0.3.0a1`，Workflow v0.7；本页没有声称新发行、真实模型成功率、节省工时比例或维护者合并率。
