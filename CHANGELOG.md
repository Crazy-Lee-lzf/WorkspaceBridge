# 更新日志

WorkspaceBridge 的重要变更记录在此。

## 未发布

## [0.2.0-beta.1] - 2026-07-19

### 新增

- 新增 `wb_list_recovery_items`、`wb_get_recovery_item`、`wb_restore_snapshot`、`wb_restore_trash_item` 和 `wb_cleanup_recovery_items`，支持基于稳定 ID 的快照/回收站发现、dry-run 预览、冲突检测恢复、自动撤销快照、目录恢复和精确清理。
- 新增 `wb_list_audit_events`、`wb_get_audit_event`、`wb_list_file_changes` 和 `wb_get_task_history`，支持有界且脱敏的审计发现、精确事件详情、任务与子调用关联、稳定快照分页和文件变更历史。
- 新增 `wb_get_tool_help`，支持公开工具目录、搜索、参数摘要、调用模板和精确 JSON Schema 查询；MCP `tools/list` 仍是自动发现机制。
- 新增服务端 `wb_batch` 顺序执行与只读并行执行，包含逐操作校验、审计、输出限制和嵌套 Batch 拒绝。
- `wb_batch.operations[].depends_on` 支持可选依赖、前向引用、循环校验、拓扑调度、`blocked` 依赖传播，并保留旧版 `skipped` stop-on-error 语义。
- 新增有界 Batch 参数引用：显式 `$ref` 依赖 ID、以 `result` 为根的字段路径、可选 `take`/`select`/字面量 `default`、稳定的 `BATCH_REFERENCE_ERROR`，并限制单引用和聚合体积。
- 新增逐操作 Batch `on_failure` 策略，支持向后兼容继承、显式同步补偿调用、补偿结果统计和确定性的停止/继续行为。
- 新增跨平台安全请求文件名，修复嵌套 Batch/工作流快照、回收站和默认产物在 Windows 上因 `:` 路径字符失败的问题。
- 新增 `wb_read_files`，支持有界多文件读取、输入顺序保持和单文件失败后继续。
- 新增 `wb_read_file_range`，支持基于 1 的 UTF-8 包含式行范围读取和续读元数据。
- 进程、Shell、文本搜索、项目检查和 Git Diff 支持统一的 `full`、`summary`、`tail`、`errors` 紧凑输出模式。
- 新增 `wb_wait_job`，支持条件变量等待后台任务，并区分任务超时与等待超时。
- 新增 `wb_run_workflow`，提供固定的 `project-preflight`、`verify-changes` 和 `git-preflight` 模板。
- 新增 `wb_list_workflows` 与可热重载 JSON 配置工作流，支持类型化输入、精确 `$input` 占位符、显式工具白名单、定义哈希、坏文件隔离，并复用有界 Batch 依赖、结果引用、失败策略和补偿。
- 新增 `wb_project_context`，提供包含 Git 状态、语言、构建系统、说明文档、目录结构、近期文件和确定性版本号的有界项目上下文快照。
- 新增 `wb_apply_changes`，支持预检的多文件 write/patch 事务、dry-run、SHA-256 冲突检测、快照和失败回滚。
- 新增 `wb_get_storage_status` 和默认 dry-run 的 `wb_cleanup_storage`，用于结果、任务、快照、可恢复回收站和旧日志的保留策略管理。
- 新增统一持久化任务记录，以及 `wb_get_task`、`wb_list_tasks`、`wb_wait_task` 和 `wb_cancel_task`，覆盖前台进程、Shell、后台任务、工作流、Batch、文件事务和存储清理。
- 新增持久化 `result_ref`，以及 `wb_read_result` 和 `wb_read_result_range`，用于按需读取省略的进程输出、后台任务日志、搜索匹配和 Git Diff。
- 新增进程身份感知的生命周期管理、动态 readiness 检查，以及带 PowerShell fallback 的 `health.cmd`。
- 新增可重复执行的本机 MCP 基准，比较直接调用、顺序 Batch 和并行 Batch。

### 变更

- 公开配置改为安全默认值：本机 `config/workspace-bridge.toml` 被 Git 忽略；安装时复制只读示例；Root、进程和 Shell 默认关闭，需显式启用。
- 正式安装仅安装运行依赖；`install-dev.cmd` 为贡献者安装 Ruff 和 pytest。
- 新增 Windows GitHub Actions，覆盖 Python 3.11/3.12、wheel 安装和 CLI smoke，并新增可复现发布产物构建器。
- 快照和回收站保留清理改为保留 SQLite 历史行，记录 restored/cleaned 时间和请求 ID；旧 `wb_restore_deleted` 也会标记对应回收记录已恢复。
- Help 目录默认最多返回 100 个工具，确保空参数 `wb_get_tool_help` 能返回完整 54 工具目录。
- 请求派生的快照、回收站和恢复安全快照文件名会限制整个生成组件，包括原始 basename，避免 Windows 文件名或路径溢出。
- 服务端异常处理会在工具层尚未记录时补写失败 `tool_call`；文件变更审计扩展到复制、移动两侧、删除、恢复和解压。
- 默认仓库 README 改为中文入口，并提供独立 `README.en.md` 英文版。
- 所有已跟踪 README 都说明项目主要由 AI 在人工指导与审核下生成。
- 发布检查清单要求每次 commit、push 和 Release 前显式审查暂存文件与未跟踪文件。
- `Not a file`、`does not exist` 等缺失文件错误统一映射为 `PATH_NOT_FOUND`。

## [0.1.0] - 2026-07-18

### 新增

- Windows 优先的本地 Streamable HTTP MCP 服务。
- 28 个 `wb_*` 工作区工具。
- 文件快照、原子写入、SHA-256 冲突检测、可恢复删除和纯 Python Patch。
- 跨平台文件发现、文本搜索和项目检查。
- Windows 进程与 Shell 执行、持久化后台任务和进程树清理。
- 可选只读 Git 状态、Diff 和历史检查。
- 安全创建与解压 ZIP、TAR 和 TAR.GZ。
- SQLite 审计记录。
- `.cmd` 管理脚本和可选 PowerShell fallback 包装器。
- Secure MCP Tunnel 配置模板和 Windows Tunnel Client 管理脚本。
- Tunnel Client 代理配置和安装文档。
- 推荐的只读总览 Root 与显式可写项目 Root 布局。
- 单元、集成、静态、健康、MCP 协议和真实端到端工作流验证。

### 修复

- 对只读 Root 的写入现在返回 `PATH_NOT_ALLOWED`，不再返回通用 `INVALID_PARAMS`。
- Tunnel 管理脚本会保留子进程退出码。
