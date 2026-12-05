# Autonomous OSS Contributor

[English](README.md) · [Workflow v0.32 与变更档案](docs/workflows/README.md) · [桌面自动调度](docs/desktop-workflow.md) · [架构](docs/architecture.md) · [验证范围](docs/validation.md)

**配置一次，让 Agent 自动发现、筛选、修复、验证并提交开源贡献，持续跟进 CI 和维护者反馈。** 正常流程不用你挑 Issue、转发提示词、运行测试或点提交。

`0.3.0a1` 是实验性 Alpha，主路径为 **Codex 桌面技能＋原生 heartbeat＋持久化 Python 控制器**。独立 CLI 的 App Server 模型调用作为备用路径保留，当前开发账号的 `model_not_found` 不再阻挡桌面路径。维护者是否接受、合并，仍由维护者决定。

## 自动化验收与项目展示

已准备本地 runner 后，运行 `uv run oss-contributor rehearse --output /tmp/autopilot-rehearsal.json`，可自动演练重启续接、发布响应丢失、重复处理、错误补丁与保护文件拦截、三种预算、暂停停止、固定范围和反馈修订等 10 个场景。源代码测试使用真实 Docker，原生聊天与 GitHub 使用合成替身，不读取实时配置或调用模型；失败返回非零退出码。CI 同时运行此演练与 14 案例固定评测。

[项目展示与简历材料](docs/project-showcase.md)提供可直接使用的项目描述、五分钟演示步骤、面试设计说明和证据入口。

## 一次配置，持续运行

自动筛选会先读取 Bug Issue，并用未标 Bug 标签的 Issue 补足每仓库的候选额度；`discovery.include_unlabelled = false` 可关闭补充。候选根据复现代码、预期/实际行为、错误信息和设计范围信号排序，默认给新 Issue 留出 24 小时维护者分诊时间（`min_issue_age_hours`）。搜索中有人指派的候选暂缓，下一轮刷新证据再判断。排序只决定先尝试谁，开工和发布前的完整贡献政策/归属检查、回归与独立容器复验照常执行。

已授权仓库支持 Python、JavaScript、C、C++ 和 Rust。后三种语言当前适合能用整数或布尔参数调用、用字面值或真假判断验证结果的函数。回归直接引用本次修改的已有源文件或头文件。控制器先独立验证原版失败、修复通过，再跑仓库配置的完整离线测试。

默认镜像提供 Node.js 22、GCC、G++、CMake、rustc 和 Cargo。已有默认镜像可用 `oss-contributor doctor --desktop --build-runner` 重建。CMake 构建产物放在源码树外，Cargo 使用已锁定且离线可用的依赖。命令示例见[公开配置](config.example.toml)。

预留修复名额前，控制器读取 Issue 讨论和贡献指南，筛掉明确的发版、文档、用法咨询以及必须改受保护文件的任务。它核实维护者指定的上游分支，用近期外部修复的合入分支检查默认值是否可疑。分支有歧义就记下原因，继续检查下一个候选；选定分支贯穿修复、独立验证和提交。详见 [Workflow v0.8](docs/workflows/v0.8/README.md)。

监控还会保存真实 PR 的开放、关闭、合并结果与 GitHub 时间戳。已有合并记录只给同仓库候选一个有上限的小幅排序加分；关闭不直接算负面反馈，分数不代表合并概率。维护者反馈会形成有来源、待验证的预防检查，不会自动改写权限或质量门槛。

```sh
# 本地离线总览：任务、候选排序原因、聊天、额度、反馈、环境预检；不启动新任务
uv run oss-contributor dashboard --config PATH
# 一次性准备已配置镜像并在空容器检查隔离；缺少内置 runner 时可加 --build-runner
uv run oss-contributor environments prepare --config PATH
```

总览生成在状态目录的 `dashboard.html`，重新运行命令刷新，不启动 Web 服务。每次正式派发前会检查本地镜像并预检隔离，同一镜像的成功预检最多复用一小时；不会缓存工作容器、凭据或已修复代码。目标依赖仍在每次独立验证时重新安装，依赖缓存和完整环境快照尚未实现。

需要 macOS / Linux、Python 3.12+、uv、GitHub CLI、运行中的 Docker，以及具备原生聊天/自动化工具的 Codex App 会话。复用已有 GitHub 和桌面 Codex 登录；桌面路径不要求独立 Codex CLI 的文件认证缓存。

```sh
git clone https://github.com/Rainyyyyyyy111/autonomous-oss-contributor.git
cd autonomous-oss-contributor
uv sync --locked --extra dev
uv run oss-contributor init
```

默认配置在 `~/.config/oss-contributor/config.toml`。`init` 写入仓库中的[公开配置示例](config.example.toml)，初始白名单为空。首次设置时填写允许自动贡献的仓库、安装命令、完整测试、检查命令和预算。

```toml
[[repositories]]
name = "your-account/your-python-test-repo"
image = "oss-contributor-runner:0.1"
install = [["python", "-m", "pip", "install", "-e", ".[test]"]]
tests = [["python", "-m", "pytest", "-q"]]
checks = [] # 项目有 lint/类型检查时填写真实命令
contribution_policy_reviewed = true
cla_completed = false
```

先用自己控制的测试仓库验证，再扩展一次性授权的仓库范围。准备镜像并安装技能：

```sh
uv run oss-contributor doctor --desktop --build-runner
uv run oss-contributor desktop install-skill
```

然后在 Codex App 中说：

> 使用 $oss-contributor，按我的配置启动全自动开源贡献：自动选 Issue、修复、验证、提交 PR 并跟进反馈。每次修复或修订都创建一个新的原生 Codex 聊天。

技能负责创建或复用定时 heartbeat，之后自动运行。无需逐个 Issue 授权、手动搬运结果。`desktop setup --config PATH` 可查看首次启动信息；新技能需要 App 会话重新发现时，重新加载技能上下文。

## 它会自动完成什么

1. 每小时在五种支持语言中搜索公开、活跃的项目，共用一个候选总上限。默认只对配置白名单内的仓库扫描 Issue 和派工。开启 `discovery.auto_admit` 后，候选仓库也可通过资格检查和容器基线测试进入白名单。详见 [Workflow v0.32](docs/workflows/v0.32/README.md)。
2. 筛选小型 Bug，检查复现、贡献政策、CLA、指派、认领和竞争 PR；证据不充分就跳过。
3. 持久化任务与预算，为每次修复派发一个新的原生聊天；重启后接回原聊天，不盲目重复创建。
4. 在 Docker 中建立通过的原始基线，证明新增回归在原代码因目标断言失败，再修复。
5. 控制器重新下载固定基准，在干净容器中独立运行原代码回归失败、修复后回归通过、完整测试与配置检查。
6. 发布前重新检查上游、冲突和远端 Head，然后自动创建/更新 Fork、分支和普通 PR。
7. 跟进当前 Head 的可读 CI 失败及未处理维护者反馈；每次修订使用新聊天并重新过完整门槛。等待维护者批准工作流不会触发无效推送。
8. 自动归档维护者反馈和可读 CI 失败，记录来源、评论版本、当时的修改及验证状态；后续修复聊天自动获得相关预防检查项。

仅在创建/更新 PR、终态或需要处理的阻塞时通知。正常等待保持安静。通知与已处理事件持久化；通知为至少一次投递，极端情况下在“已显示、未确认”的崩溃间隙可能重复。

## 从反馈持续改进

反馈记忆默认随现有监控运行，不增加模型调用。SQLite 保存去重后的原始证据；`state_dir/learning/report.md` 和 `feedback.json` 自动镜像分析、预防检查项及处理结果。旧提交上的维护者评论也会归档，但不能据此修订当前代码；通知监听器的周期扫描会收集已关闭 PR 的后续评论，不会重新开启任务。

```sh
# 回填当前白名单和监控范围内已有 PR（包括已关闭 PR），只读 GitHub
uv run oss-contributor learning refresh --config PATH
# 查看分类统计并重新导出本地记录，无网络请求
uv run oss-contributor learning report --config PATH
```

分析明确区分事实与假设：关闭 PR 不等于差评；“AI slop”等宽泛评价不证明具体代码有错。检查项来自控制器内置规则，原始评论不会被提升为执行指令。沟通质量、描述和 CI 的经验可用于其他仓库，具体代码和停止请求仅用于原仓库。记录“已处理”仅表示本地流程处理完成，不表示维护者认可或证实了改进效果。不会自动改写控制器、技能、白名单或验证门槛。

## 默认边界

- 自动选择 Issue，范围限于显式配置的仓库及启用自动准入后通过检查的仓库。
- 日常任务默认每天最多尝试 3 个 Issue、新建 1 个 PR，全局最多 3 项在途贡献。`limits.open_prs_per_repo` 默认每仓 1 项，日常任务和额外请求共享这个单仓上限。
- 默认串行；每任务 30 分钟，每天模型预算 120 分钟；按新加坡日期计算。
- 每 PR 最多两轮修订，保留原始回归测试和先前 Head，拒绝覆盖外部提交。
- 最多 5 文件、200 增删行（含回归测试）；不能修改已有测试、依赖、CI、配置或凭据。
- 不自动评论、回复 Review、合并、批准 CI，也不在受阻后切换认证。

```sh
uv run oss-contributor status
uv run oss-contributor pause
uv run oss-contributor resume
```

本地 SQLite 是恢复依据，JSONL 为日志镜像。模型预算派发前预留，结束时幂等结算。超时或故障后保留执行位，协调聊天确认原聊天停止后才结算；仅执行恢复命令无法绕过停止确认。通过验证后的发布中断可以核对远端后继续。配置、数据库、原始日志和认证缓存不应提交到 GitHub。

## 运行状态与升级

```sh
uv run oss-contributor desktop status
uv run oss-contributor desktop install-skill --upgrade
```

状态查询完全本地，不访问 GitHub 或调用模型，可查看剩余额度、重置时间、暂停原因和待确认停止的聊天。技能升级保留已有配置路径和额外文件；检测到本地修改或链接路径会拒绝覆盖，中断后可继续。

主模式仍是自动选 Issue。固定 PR 跟进则用 `desktop scope --monitor --task-id 1 --task-id 2` 一次性冻结仓库/Issue/PR 身份，后续即使漏传监控参数也不会扩权。`desktop scope --autopilot` 仅在用户要求启动完整自动贡献时切换，且不能绕过活动聊天。技能会自动执行这些协调命令，不要求用户逐个 Issue 操作。

## GitHub 通知监听

新增轻量通知监听器，默认约每 60 秒检查一次；遵守 GitHub 返回的更长间隔和限流退避。只核验已授权、已跟踪的 PR，以及相关 Issue/CI 通知，不会把 GitHub 通知标为已读。关闭、合并、停止、提交变化和 CI 状态先由程序判断；具体评审进入优先队列，含糊的质量投诉可转为需人工处理。通知可能不完整，因此默认每 10 分钟另行核对 PR 状态。

```sh
uv run oss-contributor notifications poll --config /path/to/config.toml
uv run oss-contributor notifications service --install --config /path/to/config.toml
uv run oss-contributor notifications service --uninstall --config /path/to/config.toml
# 非 macOS 或前台调试
uv run oss-contributor notifications watch --config /path/to/config.toml
```

macOS 后台监听可发送本机系统通知，并独立记录送达结果；不会提前确认 Codex 聊天已送达。监听器不调用模型、不创建修复聊天、不修改远端 PR。复杂评审在现有 Codex 协调心跳运行时处理，默认仍为 10 分钟；“每分钟检测”不代表每分钟完成模型判断。电脑需要保持唤醒，系统通知是否显示取决于 macOS 通知权限及专注模式。`desktop status` 提供最近检查时间、错误和排队任务。

## 隔离与现实限制

第三方代码只在非 root Docker 容器执行：无用户目录/认证/Docker Socket 挂载，只读根，默认 2 CPU / 4 GiB / 128 进程。安装仅通过 PyPI 代理，修复和测试断网。文件桥接拒绝路径穿越、链接、特殊文件及超限输入，单文件 4 MiB、展开归档总量 40 MB。

系统 DNS 对两个 PyPI 主机名均可提供公网单播地址时直接使用系统结果。某个主机名缺少公网单播结果时，代理通过 Cloudflare HTTPS DNS 查询该主机的公网 IPv4，处理部分 VPN 返回的合成地址。升级现有安装后运行 `oss-contributor doctor --desktop --build-runner --config /path/to/config.toml` 重建镜像。

**桌面聊天本身仍有宿主机工具权限。** 要求它使用 Docker 是工作流约束，不等于移除了宿主机能力。Docker 及测试证据也不能形式化证明任意恶意仓库或补丁安全。详细边界见 [SECURITY.md](SECURITY.md)。

机器和 App 必须保持运行、唤醒。0.3 已提供可安装技能、持久调度、统一交接和恢复测试；长期无人值守运行，以及一次真实远端 CI 失败后的完整修订，仍需实测，不能用模拟测试代替。独立 `run --daemon` 仍调用备用 App Server 路径，不是桌面自动化入口。

## 已有真实贡献记录

以下三个 PR 使用独立桌面修复聊天，再由协调聊天审查并在干净容器复验后提交；它们发生在新调度接口封装之前，不代表 0.2 长期运行的成功率，也不声称已被接受。

| PR | 原代码回归 | 修复后完整测试 |
| --- | --- | --- |
| [SCPIpy #52](https://github.com/0z0sk0/scpipy/pull/52)：拒绝空参数 | 10 个目标断言失败、7 个控制用例通过 | 407 通过 |
| [ConfigObj #291](https://github.com/DiffSK/configobj/pull/291)：读取非有限浮点值 | 5 个目标断言失败、11 个控制用例通过 | 95 通过＋两个 doctest 入口 |
| [python-jsonpath-rw #104](https://github.com/kennknowles/python-jsonpath-rw/pull/104)：保留字段名引号及路径语义 | 12 个目标断言失败、8 个控制用例通过 | 61 通过 |

基准 SHA、提交 Head 和初始 CI 情况见 [验证记录](docs/validation.md)。无远端检查不代表 CI 通过。

## 开发

```sh
uv sync --locked --extra dev
uv run ruff check src tests scripts
uv run mypy src/oss_contributor
uv run pytest -q
OSS_TEST_DOCKER=1 uv run pytest -m docker -q
uv build
uv run python scripts/smoke_wheel.py
```

MIT 许可证。欢迎有真实复现与测试证据的贡献；见 [贡献指南](CONTRIBUTING.md)。本项目与 OpenAI、GitHub 无隶属或背书关系。

## 本地可视化界面 / Local visual interface

macOS 用户可双击 [open-ui.command](scripts/open-ui.command)；也可以运行 `uv run oss-contributor ui --demo` 体验合成数据，再用 `ui --config PATH` 接入自己的工作空间。支持运行概览、任务搜索/详情、反馈经验和首次设置；原 CLI 保持可用。详见[使用说明](docs/ui/README.md)。
