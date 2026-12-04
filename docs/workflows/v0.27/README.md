# Workflow v0.27

在 [v0.26](../v0.26/README.md) 基础上，将 JavaScript 源码加入已授权仓库的缺陷修复范围。

| 节点 | v0.26 | v0.27 |
| --- | --- | --- |
| WF-04 准入 | 有界 Python 源码修复 | 增加 `.js`、`.mjs`、`.cjs`，保护现有测试、测试和构建配置、依赖及 CI。 |
| WF-05–08 派工、修复与修订 | 新票据预留一个 pytest 路径 | 新票据可用预留的 Node.js 路径提交一个 JavaScript 回归。既有 PR 修订沿用已验证的回归路径。 |
| WF-09 验证 | 用 pytest 的 JUnit 证据核对原版失败和修复后通过 | JavaScript 使用 `node:test` 的结构化事件识别断言失败，检查改动文件语法并运行已配置的离线测试和检查。 |

内置镜像提供 Node.js 22。自定义镜像需要兼容的 Node.js 和可在隔离容器内使用的依赖。详情见 [CHG-20261203-002](../changes/2026-12-03-002-javascript-repairs.md)。
