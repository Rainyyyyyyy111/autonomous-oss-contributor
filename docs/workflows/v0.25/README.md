# Workflow v0.25

在 [v0.24](../v0.24/README.md) 上增加已发布 PR 的定向回归修订入口。

| 节点 | v0.24 | v0.25 |
| --- | --- | --- |
| WF-08 修订 | 回归文件固定，支持已配置的迁移 | 操作者可以将一个已准备好的修订包的 SHA-256 写入私有配置的顶层 `reviewed_revision_sha256`。包内包含仓库、PR、基线和 PR 提交、维护者评审编号及内容摘要、原回归路径和新内容，以及新正文和旧正文摘要。 |
| WF-09 验证 | 独立容器验证原始回归 | `desktop apply-reviewed-revision TASK_ID BUNDLE --config PATH` 在已授权任务上三方合并旧源码补丁。检测到源码冲突即停止。控制器用新回归执行原版失败、修复后通过及已配置检查，并计入该 PR 的修订次数。 |
| WF-10 发布 | 更新已有 PR | 更新前再核对评审、PR、提交和正文。发布前持久化预期的新提交；恢复可在已推送该提交后补写正文。 |

修订包的 JSON 字段见 [ReviewedRevision](../../../src/oss_contributor/reviewed_revision.py)。摘要按文件原始字节计算。

此入口处理已编写好的修订，不派发模型工作。常规调度继续使用现有票据流程。详见 [CHG-20261202-001](../changes/2026-12-02-001-reviewed-regression.md)。
