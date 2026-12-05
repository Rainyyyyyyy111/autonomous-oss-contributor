# Workflow v0.32

相对 [v0.31](../v0.31/README.md)，WF-04 基线、WF-05 修复和 WF-09 独立验证在创建工作容器前，按已取得的固定提交准备依赖。此路径适用于自动准入的默认镜像。显式配置的仓库继续使用其指定镜像与安装命令。

- **CMake**。控制器读取 CMakeLists 和 CMake 模块中的 `find_package` 和 `pkg_check_modules` 声明，将已知库映射到发行版开发包，例如 Leptonica、GoogleTest、ICU 和 Pango。对根项目声明的 `BUILD_TESTS`、`BUILD_TESTING` 和 `USE_SYSTEM_GTEST` 开关启用测试。控制器配置的 CMake 编译命令最多运行 10 分钟，并受当前任务的剩余时间约束。
- **Python**。pytest 和 unittest 项目支持静态项目依赖、test/tests/testing 附加组、常见 requirements 文件及 Poetry 的简单版本声明。安装参数只接受可解析的包名与版本条件，构建时通过 PyPI 安装 wheel。动态配置、直接 URL、需要源码构建的包或缺失的上游依赖会记录为环境问题。
- **运行**。派生镜像使用固定基础镜像 ID 和安装指令计算缓存键。构建上下文只有控制器生成的 Dockerfile。准备完成后，项目在无网络、非 root 的工作容器中运行，基线须观察到实际通过的测试。包版本范围在新机器首次构建时按当时的软件源解析。

README 中针对应用行为的命令行说明会与自动化贡献条款分别处理。仓库的贡献许可、issue 归属、预算与独立验证继续生效。对于尚未支持的包管理器或外部测试数据，准入事件保留失败阶段供核对。
