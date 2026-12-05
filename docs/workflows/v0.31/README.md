# Workflow v0.31

相对 [v0.30](../v0.30/README.md)，WF-03 至 WF-05 的自动准入新增三类测试证据：仓库根目录 README、项目配置和 GitHub Actions 工作流。控制器按同一提交读取文件。固定白名单仍使用操作者配置的安装、测试和检查命令。

- README 和贡献指南可给出独立命令或明确的行内测试说明。
- 项目配置可给出 pytest 配置、Cargo 测试目标、CMake 测试声明，或通过根目录 `package.json` 的 `scripts.test` 指定测试。比如 `yarn test` 的实际入口由包脚本决定。控制器仅映射支持的命令以及参数。
- GitHub Actions 使用任务和步骤中根目录的 `run` 命令，识别单行命令和等价的 YAML 块。工作流中的其他目录、矩阵插值、自定义脚本和复合 shell 命令需显式配置。

识别结果可指向 pytest、unittest、Node 内建测试、Jest、Vitest、Cargo 或 CTest。项目依赖与测试程序须在离线基线中可用。遇到多套不一致的命令、未满足的贡献条件或无法获取的固定版本证据时推迟准入。首次修复与后续发布前会在选定基准重新核对测试命令。

每个完成筛选的候选仓库记录 `admission_checked`。其中 `issues_found` 与 `triage_ready` 按 issue 计数，`suite_recognized` 按仓库计数。`issue_eligible` 表示通过 issue、政策与分支检查，`baseline_started` 表示进入容器基线。首个通过基线且观察到实际测试通过的 issue 才会与仓库一并写入数据库。实际修复尝试与新建 PR 使用各自的每日计数。
