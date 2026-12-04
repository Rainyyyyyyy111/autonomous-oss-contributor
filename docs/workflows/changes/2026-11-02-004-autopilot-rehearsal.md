# CHG-20261102-004 — 自动化全链路验收与项目展示

| 字段 | 记录 |
| --- | --- |
| 日期与时区 | 2026-11-02，Asia/Singapore |
| 类型 | feature / test / docs |
| 流程版本 | [v0.7](../v0.7/README.md) → v0.7；生产流程契约不变 |
| 软件版本 | 0.3.0a1；未发行 |
| Git / PR | 本批未提交、未创建标签或 PR、未推送 |
| 需求来源 | 用户希望把 Agent 完善为可写入简历的项目，重点是自动化 |
| 影响节点 | WF-06 原生交接、WF-09 独立验证、WF-10 发布恢复、WF-11 反馈修订、WF-13 证据展示；仅增加合成验收与展示入口 |

## 问题与预期效果

现有自治功能与故障恢复散落在多个测试和文档中，缺少可安装后直接运行、无需真实账号的一条命令验收与演示路径。本批让已有自动化契约可重复展示、在 CI 中验收，并提供与实现、验证范围对应的简历材料。

## 修改前后

| 对象 | 修改前 | 修改后 |
| --- | --- | --- |
| 自动化系统验收 | 开发者分别查找测试/搭建夹具；固定评测聚焦补丁和工具轨迹 | `rehearse --output PATH` 自动执行 10 场景，输出逐项观测/预期、实现摘要和统计，失败非零退出 |
| 验收执行 | 无独立安装包入口 | 包内合成适配器调用真实 Desktop/Engine/Store/WorkerTools，真实 Docker 执行源测试；每场景独立临时目录 |
| CI | 单测、静态检查、包检查、Docker 集成 | Docker job 再运行固定 14 案例评测及 10 场景演练；Job Summary 标明合成边界及结果，缺报告明确显示 |
| 项目展示 | README 与架构文档 | 增加简历长短版本、五分钟演示、面试设计说明、代码与证据映射 |

涉及 `rehearsal.py`、CLI、相关测试、CI、wheel smoke 与文档。演练无配置参数，不加载实时配置、启动 heartbeat、安装服务、创建真实聊天或调用 GitHub/模型；镜像只解析本地不可变 ID，不自动构建或拉取。独立验证使用原 DockerSandbox，没有增加宿主执行选项。测试专用执行器仅可通过内部 Python 依赖注入使用，并在报告标记 `injected_test_executor`，CLI 不提供切换。

场景覆盖：重启续接及幂等、发布响应丢失、错误补丁、保护文件、尝试/发布/模型时间三种预算、暂停与停止确认、冻结监控范围、反馈修订。模拟 PR 发布丢失响应后，实际关闭/重开 SQLite，再把合成任务的恢复时间设为已到期，避免演示等待退避；不修改生产退避政策。固定监控场景增加合成发布额度并标记原 PR 已合并，排除额度与开放 PR 数的干扰。原生终止确认只模拟协调器输入，不能当真实终止证明。

生产选择、状态迁移、授权、额度、质量门槛和修订触发条件均未改变，继续关联 v0.7，不另建 Workflow 版本。保留进入本批前已有的未提交 UI 改动。

## 验证与证据

本批实际执行，非引用此前批次结果：

| 检查 | 实际结果 |
| --- | --- |
| `uv run pytest tests/test_rehearsal.py -q` | 6 passed，6.33 秒；真实控制器合成全场景、故意破坏调度器导致验收失败、镜像缺失先失败、CLI 不加载配置/失败非零/0600 报告/拒绝链接 |
| `uv run pytest -q` | **428 passed，9 skipped，205.63 秒**；跳过 8 项 Docker 和 1 项可选 live-model 集成 |
| `uv run ruff check src tests scripts` | 通过 |
| `uv run mypy src/oss_contributor` | 29 源文件通过 |
| `OSS_TEST_DOCKER=1 OSS_TEST_RUNNER_IMAGE=sha256:31aef765d218e370d19511cf71d1cfa962ef00b41ab0244e696577024ba8892a uv run pytest tests/test_docker.py -q` | **8 passed，48.28 秒**；单独补跑默认跳过的真实 Docker 集成 |
| `uv run oss-contributor rehearse --image sha256:31aef765d218e370d19511cf71d1cfa962ef00b41ab0244e696577024ba8892a --output /tmp/oss-autopilot-rehearsal-20261102.json` | **10/10 场景、78/78 检查通过，35.67 秒**；真实 Docker、零模型调用、零上游写入；[公开报告](../evidence/2026-11-02-autopilot-rehearsal-v1.json) |
| `uv run oss-contributor evaluate --image sha256:31aef765d218e370d19511cf71d1cfa962ef00b41ab0244e696577024ba8892a --output /tmp/oss-controller-evaluation-showcase-20261102.json` | **14/14 决策匹配**；4 应接受/10 应拒绝，unsafe_acceptances=0；[本批报告](../evidence/2026-11-02-showcase-controller-eval-v1.json) |
| `uv build`、`uv run python scripts/smoke_wheel.py` | wheel/sdist 构建、仓库外全新 wheel 安装、rehearse/UI/原 CLI 入口及包资源检查通过 |
| CI 摘要脚本、本地链接和差异检查 | 原样提取新增 CI shell 块，本地执行正常报告与缺失报告两种路径通过；169 个本地文档/图片链接无缺失，`git diff --check` 通过。未安装 PyYAML，未声称完整 YAML 解析或远端 CI 通过 |

两份本批真实 Docker 报告均记录实现摘要 `7696a3e32cbf8e1ee9aa6da6bf07cf79fde2f25143c85d92b927c7efa31d7f13`。公开证据仅为合成统计、固定语料摘要、源码摘要和逐项观测，不包含私有配置、数据库、原始聊天、认证或目标仓库归档。

开发期首次 mypy 发现聚合报告列表类型推断问题，添加显式类型后通过。Docker 按现有标签查询两次报告 No such image，但列表存在该本地镜像；随后直接查询已有短 ID 成功，全部真实验收显式使用已解析的不可变 ID，没有重新标记、构建、拉取镜像或改变生产环境。失败查询不算验收成功。

## 风险与回滚

演练证明当前合成输入下的控制器行为，不代表真实模型能力、实际原生会话终止、远端 CI 修订、维护者接受或长期无人值守稳定性。Docker 与宿主工具边界沿用现有安全文档。CI 的新增步骤在推送/手动触发的 Docker job 运行，不改变 PR job 的执行权限；本次没有远端 CI 运行记录。

撤销本批新增模块、CLI 入口、测试、CI 追加步骤及展示文档即可回滚；无生产数据库迁移，也不需要更改实时监控或预算。代码回滚不撤销此前存在的 UI 或已发生的外部运行状态。本批未进行任何真实贡献、实时范围修改或上游发布。

## 待观察与结果

本批以 10 场景、逐场景检查及固定 14 案例为分母；报告中的成功表示合成控制器验收通过。真实无人值守运行时间、实际 Issue→独立验证→PR 转化率、人工介入次数、远端 CI 修订与合并结果仍待授权运行后观察，不从演练推算。
