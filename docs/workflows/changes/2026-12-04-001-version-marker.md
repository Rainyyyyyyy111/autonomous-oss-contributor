# CHG-20261204-001 — v0.3.1-opt.1 特殊版本标记与推送记录

| 字段 | 记录 |
| --- | --- |
| 日期与时区 | 2026-12-04，Asia/Singapore |
| 类型 | docs / git |
| 流程版本 | 沿用 [v0.6](../v0.6/README.md)，不改生产流程 |
| 软件版本 | Python 包仍为 0.3.0a1，实验性 Alpha；`v0.3.1-opt.1` 是优化加固检查点的特殊 Git 源码标记 |
| Git / PR | 已创建附注标签 `v0.3.1-opt.1`，标签对象 `bf9016500514aa3c5bce421909563f9bf32aefed`，目标提交 `c582060f1f1a09a21c9ec47a704367c2d6f0cbf3`；未创建 PR 或软件包发行 |
| 需求来源 | 用户明确要求推送至 GitHub 并以特殊版本号标记优化版本 |
| 影响节点 | Git 归档与本项目远端分支/标签；无运行时节点变更 |

## 问题与预期效果

将已完成验证的可靠性与性能优化批次（[CHG-20261120-001](2026-11-20-001-reliability-perf-hardening.md)）推送至本项目远端 `origin`，并以具有辨识度的特殊附注标签 `v0.3.1-opt.1` 固定源码快照位置，与既有 Alpha 包版本 `0.3.0a1`、基线标记 `v0.3` 及 Workflow v0.6 保持清晰区分。

## 修改前后

在提交 `c582060f1f1a09a21c9ec47a704367c2d6f0cbf3` 上建立附注标签 `v0.3.1-opt.1`，随后以当前文档提交记录真实哈希与授权推送范围。推送范围限定 `origin` 的 `main` 与 `v0.3.1-opt.1`，采用普通快进及原子推送（`git push --atomic`），不覆盖或修改其他分支与标签。

## 验证与证据

- 提交前复核了 `uv run --extra dev ruff check src tests scripts`（0 错误）与 `uv run --extra dev mypy src/oss_contributor`（27 源文件，0 错误），工作区无未预期改动。
- 此前 2026-11-20 在同一源码内容上执行的完整验证（408 passed / 9 skipped、Docker 8 passed、wheel 打包与安装冒烟测试）见 [CHG-20261120-001](2026-11-20-001-reliability-perf-hardening.md)，本轮仅新增版本定位文档，未重跑全量测试或宣称远端 CI 已通过。
- 远端推送结果由随后的 `git push --atomic` 与 `git ls-remote` 实测确认。

## 风险与回滚

- 本次仅向本项目 `origin` 推送 `main` 与 `v0.3.1-opt.1`；不改动实时配置、状态库、技能安装、服务或目标贡献仓库，不发布 PyPI 包或 GitHub Release。
- 已发布标签应保持不可变，不强推移动；后续修复通过新提交与新标记推进。

## 待观察与结果

远端分支与标签引用以推送后的 `git ls-remote` 核验为准；推送触发的 GitHub Actions CI 结果待远端运行完成后另行观察。
