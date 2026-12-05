# Workflow 变更索引

本表一行对应一个改动批次。详细原因、行为变化、验证与回滚方案存放在对应记录中；软件发行记录继续见根目录 CHANGELOG。

| ID | 日期（新加坡） | 流程版本 | 类型 | 变化 | 详细记录 |
| --- | --- | --- | --- | --- | --- |
| CHG-20261205-003 | 2026-12-05 | v0.31 → v0.32 | feature / fix | 在离线验证前准备声明的依赖，修正 README 条款误判 | [依赖镜像](changes/2026-12-05-003-dependency-images.md) |
| CHG-20261205-002 | 2026-12-05 | v0.30 → v0.31 | feature / test | 从 README、项目配置与 CI 识别测试命令并记录准入结果 | [测试证据](changes/2026-12-05-002-project-test-evidence.md) |
| CHG-20261205-001 | 2026-12-05 | v0.29 → v0.30 | feature | 云端候选仓库自动准入 | [自动准入](changes/2026-12-05-001-cloud-admission.md) |
| CHG-20261204-006 | 2026-12-04 | v0.28 → v0.29 | feature / policy / test | C、C++、Rust 功能修复、离线断言比较和完整项目检查 | [原生语言修复](changes/2026-12-04-006-native-project-repairs.md) |
| CHG-20261204-005 | 2026-12-04 | 沿用 v0.28 | ci | CI 的 checkout 和 setup-uv 使用 Node.js 24 | [Actions 运行时](changes/2026-12-04-005-actions-runtime.md) |
| CHG-20261204-004 | 2026-12-04 | 沿用 v0.28 | performance / test | 一次 SQLite 查询读取有序任务列表 | [任务列表读取](changes/2026-12-04-004-task-reads.md) |
| CHG-20261204-003 | 2026-12-04 | 沿用 v0.28 | fix / packaging / test | 统一公开配置与安装包，修复并发创建及无效时区 | [配置与快照核验](changes/2026-12-04-003-configuration.md) |
| CHG-20261204-002 | 2026-12-04 | v0.27 → v0.28 | policy / recovery / test | 单仓在途上限可配置，支持一次带修正回归的定向重试 | [单仓额度与回归重试](changes/2026-12-04-002-repository-limit-and-regression-retry.md) |
| CHG-20261204-001 | 2026-12-04 | 沿用 v0.6 | docs / git | `v0.3.1-opt.1` 特殊附注标签、实际目标与 origin 推送范围；包仍为 Alpha | [优化版本标记](changes/2026-12-04-001-version-marker.md) |
| CHG-20261203-002 | 2026-12-03 | v0.26 → v0.27 | feature / policy / test | JavaScript 源码纳入修复范围，使用 Node.js 独立离线回归 | [JavaScript 修复](changes/2026-12-03-002-javascript-repairs.md) |
| CHG-20261203-001 | 2026-12-03 | v0.25 → v0.26 | ops / policy | 每日协调按配置的发布上限派工 | [每日发布上限](changes/2026-12-03-001-daily-pr-quota.md) |
| CHG-20261202-001 | 2026-12-02 | v0.24 → v0.25 | fix / revision | 定向复验和发布维护者要求的回归修订 | [评审回归修订](changes/2026-12-02-001-reviewed-regression.md) |
| CHG-20261201-003 | 2026-12-01 | v0.23 → v0.24 | fix / recovery / test | 定向恢复首次发布前留存补丁 | [首次修复恢复](changes/2026-12-01-003-retained-first-repair.md) |
| CHG-20261201-002 | 2026-12-01 | v0.22 → v0.23 | fix / networking / test | 支持安装代理通过显式配置的宿主 HTTP CONNECT 端口访问 PyPI | [PyPI 宿主代理](changes/2026-12-01-002-pypi-host-proxy.md) |
| CHG-20261201-001 | 2026-12-01 | v0.21 → v0.22 | fix / recovery / test | 识别维护者指派确认并定向重查误跳过的候选 | [指派确认](changes/2026-12-01-001-assignment-acknowledgement.md) |
| CHG-20261130-001 | 2026-11-30 | v0.20 → v0.21 | fix / recovery / test | 定向恢复一次受阻修订并原样迁移回归 | [迁移与恢复](changes/2026-11-30-001-scoped-regression-recovery.md) |
| CHG-20261128-002 | 2026-11-28 | v0.19 → v0.20 | fix / test | 固定归档读取与安装阶段各使用有界时窗 | [传输超时](changes/2026-11-28-002-transfer-timeouts.md) |
| CHG-20261128-001 | 2026-11-28 | v0.18 → v0.19 | fix / test | PyPI 代理遇到合成 DNS 地址时使用固定 HTTPS DNS 回退 | [安装网络恢复](changes/2026-11-28-001-pypi-dns.md) |
| CHG-20261127-005 | 2026-11-27 | 沿用 v0.18 | fix / test | 区分判定与文件操作的运行限制和贡献者限制 | [运行限制](changes/2026-11-27-005-runtime-vs-authorship.md) |
| CHG-20261127-004 | 2026-11-27 | 沿用 v0.18 | fix / test | 说明原生工具结果和按路径交接补丁 | [补丁交接](changes/2026-11-27-004-worker-handoff-guidance.md) |
| CHG-20261127-003 | 2026-11-27 | 沿用 v0.18 | fix / test | 识别编号贡献步骤中的明确 PR 目标分支 | [编号步骤](changes/2026-11-27-003-numbered-pr-target.md) |
| CHG-20261127-002 | 2026-11-27 | 沿用 v0.18 | fix / test | 识别不指定目标分支的本地开发建议 | [分支建议](changes/2026-11-27-002-feature-branch-advice.md) |
| CHG-20261127-001 | 2026-11-27 | v0.17 → v0.18 | recovery / test | 显式恢复已验证指派任务的首次发布前权限阻塞 | [发布恢复](changes/2026-11-27-001-verified-publication-recovery.md) |
| CHG-20261126-003 | 2026-11-26 | v0.16 → v0.17 | policy / follow-up / test | 为指定 PR 复核审查身份，并将回归迁移至获准测试类 | [指定 PR 跟进](changes/2026-11-26-003-reviewed-regression-placement.md) |
| CHG-20261126-002 | 2026-11-26 | v0.15 → v0.16 | recovery / test | 同一追加 PR 请求保留补丁并重新派工一次 | [安全读取恢复](changes/2026-11-26-002-safe-read-recovery.md) |
| CHG-20261126-001 | 2026-11-26 | v0.14 → v0.15 | policy / test | 将现有测试字面预期值的修改权限绑定到指定 Issue 和原生票据 | [测试预期值](changes/2026-11-26-001-test-expectations.md) |
| CHG-20261120-001 | 2026-11-20 | 沿用 v0.6 | fix / refactor | 修复发布限流误升级、worker 重试截止、404 误判与进程组竞态；消除 SQLite N+1 与权限 TOCTOU 窗口 | [可靠性与性能优化](changes/2026-11-20-001-reliability-perf-hardening.md) |
| CHG-20261113-007 | 2026-11-13 | v0.13 → v0.14 | feature / test | 对明确指定的 Issue 验证本人指派并重检 | [指派准入](changes/2026-11-13-007-assigned-issue.md) |
| CHG-20261113-006 | 2026-11-13 | v0.12 → v0.13 | fix / recovery / test | 在原租期内复验相同的已接收补丁 | [独立复验](changes/2026-11-13-006-retained-validation.md) |
| CHG-20261113-005 | 2026-11-13 | 沿用 v0.12 | fix / test | 原生只读操作与控制器锁等待分别计时 | [读取与记账](changes/2026-11-13-005-read-accounting.md) |
| CHG-20261113-004 | 2026-11-13 | 沿用 v0.12 | fix / test | 排除合并选项和阈值说明导致的分支误判 | [分支措辞](changes/2026-11-13-004-branch-terms.md) |
| CHG-20261113-003 | 2026-11-13 | 沿用 v0.12 | fix / test | 区分服务不可用条件与贡献禁令 | [准入诊断](changes/2026-11-13-003-provider-diagnostics.md) |
| CHG-20261113-002 | 2026-11-13 | v0.11 → v0.12 | feature / ops / test | 统一通知配置，区分每日和单次请求的额度 | [独立请求](changes/2026-11-13-002-extra-requests.md) |
| CHG-20261113-001 | 2026-11-13 | v0.10 → v0.11 | fix / policy / test | 修复票据绑定与环境检查 | [准入与运行](changes/2026-11-13-001-admission-runtime.md) |
| CHG-20261112-001 | 2026-11-12 | v0.9 → v0.10 | feature / policy / test | 跨仓筛选、定向派工和容量配置 | [每日贡献](changes/2026-11-12-001-daily-contributions.md) |
| CHG-20261106-003 | 2026-11-06 | v0.8 → v0.9 | fix / test | 周期观察先过滤名单外历史任务 | [观察范围](changes/2026-11-06-003-watch-scope.md) |
| CHG-20261106-002 | 2026-11-06 | 沿用 v0.8 | fix / test | 工具记账有界等待进程锁 | [锁竞争处理](changes/2026-11-06-002-tool-lock.md) |
| CHG-20261106-001 | 2026-11-06 | v0.7 → v0.8 | policy / fix / test | 开工前核对维护者意见、范围与真实分支；分支绑定至发布与恢复 | [开工前筛选](changes/2026-11-06-001-preflight.md) |
| CHG-20261102-004 | 2026-11-02 | 沿用 v0.7 | feature / test / docs | 10 场景 Docker 自动化验收、CI 结果摘要、简历与演示材料 | [自动化验收与展示](changes/2026-11-02-004-autopilot-rehearsal.md) |
| CHG-20261102-003 | 2026-11-02 | v0.6 → v0.7 | feature / docs / test | 可选本地 UI、首次配置/暂停、范围内只读展示；保留原 CLI 与自治路径 | [本地 UI](changes/2026-11-02-003-local-ui.md) |
| CHG-20261102-002 | 2026-11-02 | 沿用 v0.6 | docs / git | v0.3 附注标签、实际目标及 origin 推送范围；包仍为 Alpha | [版本标记](changes/2026-11-02-002-version-marker.md) |
| CHG-20261102-001 | 2026-11-02 | 沿用 v0.6 | docs / test / local-git | 依赖完整的本地分批提交、实际哈希、独立快照与历史测试归属核对 | [本地提交核对](changes/2026-11-02-001-local-commits.md) |
| CHG-20261101-006 | 2026-11-01–02 | 沿用 v0.6 | test / docs / fix | 跨模块契约、固定跨日预算日、15 项状态矩阵、最终实际验证与未闭合边界 | [统筹检查](changes/2026-11-01-006-integrated-audit.md) |
| CHG-20261101-005 | 2026-11-01 | 沿用 v0.6 | feature / test | 固定语料/环境/分母、Docker 评测与离线配对比较 | [固定评测](changes/2026-11-01-005-frozen-evaluation.md) |
| CHG-20261101-004 | 2026-11-01 | v0.5 → v0.6 | feature / policy / fix | 记忆 TTL、版本覆盖、范围内失效/删除、墓碑与审计 | [记忆治理](changes/2026-11-01-004-memory-governance.md) |
| CHG-20261101-003 | 2026-11-01 | v0.4 → v0.5 | feature / policy | 任务内收尾预留、实际用量与价格来源、提示词/模型调用溯源 | [预算和核算](changes/2026-11-01-003-finalization-accounting-provenance.md) |
| CHG-20261101-002 | 2026-11-01 | v0.3 → v0.4 | feature / fix / policy | 可信错误分类、安全读取有界重试、固定持久额度与永久发布错误升级 | [错误分类与重试](changes/2026-11-01-002-classified-bounded-retries.md) |
| CHG-20261101-001 | 2026-11-01 | v0.2 → v0.3 | feature / policy | 工具调用重复、无进展与总步骤检测；原生活动持久化及保护触发后的取消/交接门槛 | [工具执行保护](changes/2026-11-01-001-tool-activity-guards.md) |
| CHG-20261031-001 | 2026-10-31 | 建立 v0.1 | baseline | 冻结当前自动贡献流程、聊天恢复、质量门槛与学习行为；建立后续留档规则 | [首次基线](changes/2026-10-31-001-baseline.md) |
| CHG-20261031-002 | 2026-10-31 | v0.1 → v0.2 | feature / fix / policy | 验证绑定、有界发布恢复、持久取消与停止竞态保护；记录目标差距 | [控制机制](changes/2026-10-31-002-workflow-controls.md) |
