# CHG-20261120-001 — 可靠性缺陷修复、权限窗口收口与查询性能优化

| 字段 | 记录 |
| --- | --- |
| 日期与时区 | 2026-11-20，Asia/Singapore |
| 类型 | fix / refactor |
| 流程版本 | 沿用 [v0.6](../v0.6/README.md)，不改变流程节点、授权白名单、预算限额、质量门槛或修订触发契约 |
| 软件版本 | 0.3.0a1；未发行 |
| Git / PR | 随本批提交记录于 `main`（父提交 `48bc304`）；实际提交哈希以 Git 历史为准，后续版本标记另行记录 |
| 需求来源 | 用户拉取仓库后请求全量分析与优化 |
| 影响节点 | WF-04 候选排序、WF-06 原生工具调用期限、WF-09 补丁校验与评测镜像解析、WF-10 已验证发布限流恢复、WF-11 PR 状态观测、WF-13 学习记忆读写与导出、本地持久化与子进程清理 |

## 问题与预期效果

代码审计发现以下实现缺陷与性能瓶颈（均不涉及放宽授权或更改流程契约）：

1. **已验证发布遭遇限流时误升级**：`desktop.finish()` 在独立验证通过后调用 `engine.publish()`，若遇 `RateLimited`，因 `publication_recoverable(RateLimited)` 返回 `False`，导致原有 `if isinstance(exc, RateLimited):` 成为死代码，任务被误转为 `needs_attention` 而非进入限流后有界恢复。
2. **`WorkerTools._run()` 重试截止时间未扣减收尾预留**：`_run()` 将 `job["expires"]`（而非 `min(job["expires"], worker_expires)`）传入 `retry_read`，与 `_job()` 及 `__enter__()` 不一致，可能侵占控制器 300s 收尾时间。
3. **GitHub 404 字符串匹配误判**：`optional_file()` 与 `publish()` 使用 `"404" in str(exc)` 判定资源不存在；若遇到 `RateLimited(404)` 等带数字 404 的类型化异常，可能误判为文件/分支缺失（例如跳过 `AI_POLICY.md` 或错误创建分支）。
4. **`pr_state()` 失败日志读取缺少截止时间与暂停前检**：`gh run view --log-failed` 未传入 `self.timeout(60)` 也未调用 `self.before_read()`；同时评论归属检查使用 `item in comments` 线性扫描。
5. **进程组清理竞态**：`process.py` 超时/中断分支与 `codex.py` 会话清理分支直接调用 `os.killpg()` 未捕获 `OSError`，在 macOS/Linux 上若子进程刚退出会抛出 `ProcessLookupError`，掩盖 `CommandTimeout` 或中断清理流程。
6. **SQLite N+1 查询与全表扫描**：`Store.tasks()`、`Accounting.report()`、`LearningMemory.records()`/`observe()`、`Selector.queue()` 存在 N+1 查询或循环内重复全表读取与重复 `json.loads`；`Store.__init__()` 每次启动无条件扫描全部任务与反馈表；热点过滤列缺少索引。
7. **私有导出文件权限 TOCTOU 窗口与锁异常**：`atomic_write()` 固定 `0o644` 并在替换后再 `chmod(0o600)`（学习报告和任务 bundle 甚至未设为 `0o600`）；`install_skill()` 未将 `BlockingIOError` 转为 `ContributorError`。
8. **其余细节加固**：`safety.validate_changes()` 重复调用 `difflib.ndiff` 执行无用的字符级行内 diff；`evaluation.resolve_image()` 未像 `environments.py` 那样容忍 Docker 客户端附加警告行；`runtime/proxy.py` 未显式捕获 DNS 解析失败（`socket.gaierror`）与非阻塞 `BlockingIOError`。

## 修改前后

| 对象 | 修改前 | 修改后 |
| --- | --- | --- |
| `desktop.py` 发布限流与文件写入 | `finish()` 中 `RateLimited` 落入 `needs_attention`；`dispatch()` 三次读取 `usage()` 且硬编码修订回归路径；`job.json` 等非原子写入 | `finish()` 对已验证任务的 `RateLimited` 保留状态并按服务器等待时长设置 `next_reconcile`；`dispatch()` 单次读取 `usage()` 并保留已有 `regression_path`；`job.json`/`accepted-handoff.json`/`validation-report.json` 以 `0o600` 原子写入 |
| `worker_tools.py` 重试截止 | `_run()` 使用 `job["expires"]` | 统一通过 `_worker_expires(job)` 使用 `min(expires, worker_expires)` |
| `github.py` 404 识别与日志抓取 | `"404" in str(exc)`；`gh run view` 使用默认 60s 超时且无 `before_read`；`item in comments` 线性判断 | 新增 `_is_not_found()` 区分 `RemoteRejected(404)` 与其他类型化异常；`gh run view` 遵循 `before_read` 与 `self.timeout(60)`；按来源分组迭代 |
| `process.py` / `codex.py` | 直接 `os.killpg()`；`RPC.notifications` 用 `list.pop(0)` | 新增 `terminate_process_group()` 容忍已退出进程组 `OSError`；`RPC.notifications` 改用 `collections.deque` |
| `store.py` / `accounting.py` / `learning.py` / `selection.py` | `tasks()`/`report()`/`records()` 存在 N+1 查询；`observe()`/`queue()` 循环内重复查询与解析；缺索引；`Store.__init__` 每次扫全表；`events.jsonl` 转义非 ASCII | 全部改为单次查询或预加载；添加 7 个常用索引；`Store.__init__` 仅在存在缺失 `expires_at` 的历史行时扫描；支持 `with Store(...)`；`update()`/`transition()` 保证 `updated` 单调递增；`events.jsonl` 使用 `ensure_ascii=False` |
| `installation.py` / `cli.py` / `learning.py` | `atomic_write` 固定 `0o644` 再外部 `chmod`；锁冲突抛裸 `BlockingIOError` | `atomic_write(path, data, mode=0o644)` 写入替换前 `os.fchmod`；私有报告/导出统一传 `0o600`；锁冲突转 `ContributorError` |
| `safety.py` / `evaluation.py` / `runtime/proxy.py` | 重复 `difflib.ndiff`；`resolve_image` 严匹配整段输出；代理未捕获 `gaierror`/`BlockingIOError` | 单次 `SequenceMatcher.get_opcodes()`；与 `environments.py` 一致按整行提取唯一 `sha256:...`；DNS 失败返回 502 并安全跳过 `BlockingIOError` |

涉及模块：`desktop.py`、`worker_tools.py`、`github.py`、`process.py`、`codex.py`、`store.py`、`accounting.py`、`learning.py`、`selection.py`、`installation.py`、`cli.py`、`safety.py`、`evaluation.py`、`runtime/proxy.py`。工作流 v0.6 契约不变。

## 验证与证据

本轮在 macOS / CPython 3.14.6 本地虚拟环境与 Docker 28.0.1 上实际执行：

| 检查项 | 实际命令 | 结果 |
| --- | --- | --- |
| 代码规范 | `uv run --extra dev ruff check src tests scripts` | 通过（0 错误） |
| 类型检查 | `uv run --extra dev mypy src/oss_contributor` | 通过（27 源文件，0 错误） |
| 全量单测与新增回归（+7 用例） | `uv run --extra dev pytest -q` | **408 passed, 9 skipped**（158.84s；基线 401 passed 为 178.30s） |
| 本地 Docker 隔离测试 | `OSS_TEST_DOCKER=1 uv run --extra dev pytest tests/test_docker.py -q` | **8 passed**（39.56s；使用本机既有 `oss-contributor-runner:0.1` 镜像） |
| 打包与全新 wheel 安装冒烟 | `uv build -q && uv run --extra dev python scripts/smoke_wheel.py` | 通过（CLI、空状态、许可证、运行时资源、0o600 权限均验证通过） |
| 微基准（200 任务） | 临时内存/SQLite trace 统计 | `Store.tasks()` 降至 1 次查询（原 201 次），`Selector.queue()` 降至 2 次查询（原 401 次），合计 4.81ms |

跳过项说明：全量套件中 9 个跳过为 8 个需显式启用的 Docker 用例（已在上方单独执行通过）及 1 个需真实 Codex 账号的 `live` 集成测试（本轮未运行）。未重建覆盖本机既有 `oss-contributor-runner:0.1` 镜像，故 `runtime/proxy.py` 的变更将在下次执行 `doctor --build-runner` 或 `docker build` 后进入容器镜像。

## 风险与回滚

- 所有改动均为向后兼容的缺陷修复与性能/安全加固；SQLite 仅新增 `CREATE INDEX IF NOT EXISTS`，不改动任何表结构或数据格式。
- `atomic_write` 新增可选第三参数 `mode=0o644` 且调用方按位置传参，兼容现有仅接收 `*args` 的测试桩。
- 回滚方式：在提交前可直接 `git checkout -- .` 恢复至 `48bc304`；提交后可按单提交 `git revert`。回滚代码不会影响既有 SQLite 表数据，新增索引可保留或按需 `DROP INDEX`。
- 已知未涉及范围：未改变 `tests/` 中既有的 20 处 mypy 告警（CI 仅检查 `src/oss_contributor`），未对 `desktop.py`/`engine.py` 进行跨文件架构拆分，未修改任何实时配置或远端仓库状态。

## 待观察与结果

待观察：
- 后续真实运行中，已验证 PR 遭遇 GitHub 限流时的恢复成功率（分母：验证通过后发布遇 `RateLimited` 的任务数；分子：限流后自动完成发布且未误升级为 `needs_attention` 的任务数）。
- 任务与历史反馈规模增长后的本地 `desktop status` / `dashboard` / `learning report` 延迟。
