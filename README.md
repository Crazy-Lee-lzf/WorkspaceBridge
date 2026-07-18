# WorkspaceBridge

> **AI 生成项目：** 本项目主要由 AI 在人工需求指导与审核下生成。涉及安全、权限、Shell 或进程执行时，请在使用前自行审查源码与配置。

**中文（默认）** | [English](README.en.md)

WorkspaceBridge 是一个 Windows 优先的 MCP 服务，用于让 ChatGPT 在明确批准的本地开发工作区内进行受控操作。它提供文件编辑、搜索、进程执行、后台任务、可选 Git 检查、压缩包处理、系统检查和本地审计记录。

WorkspaceBridge 直接运行在持有工作区的电脑上。它不会内嵌或调用其他编码 Agent，不依赖远程 Worker 网关，也不会公开公网文件传输服务。

## 功能

- 显式配置工作区 Root，并阻止路径越界
- `wb_get_tool_help` 提供类似 `help` 的工具目录、参数说明、调用模板和单工具 JSON Schema 查询；MCP 客户端仍通过 `tools/list` 自动发现工具
- 原子文件写入、SHA-256 冲突检测、写前快照和可恢复删除；快照与回收站条目可通过稳定 ID 精确列出、预览、恢复和清理
- 纯 Python unified diff 应用，不依赖外部 `patch.exe`
- 跨平台文件发现与文本搜索，可选使用 ripgrep 加速
- 适配 Windows 的进程执行、超时和进程树清理
- 持久化后台任务、日志捕获，以及无需反复轮询的阻塞等待
- 统一持久化任务模型，为前台进程、Shell、后台 Job、工作流、Batch、多文件事务和存储清理提供同一套状态、等待、查询和可选取消接口
- 服务端 `wb_batch` 批处理，支持受限依赖图、前序结果字段引用、节点级失败策略、显式同步补偿和只读拓扑层并行，减少连续工作流的 MCP 往返次数
- 一次读取多个文件及按行范围读取长文本，并限制聚合输出大小
- 高输出工具支持 `full`、`summary`、`tail` 和 `errors` 返回模式，按需压缩进程、搜索、项目检查和 Git 差异结果
- 内置 `project-preflight`、`verify-changes` 和 `git-preflight` 工作流，并支持从受控 JSON 目录热加载带类型输入、工具白名单和固定安全边界的可配置复合工作流
- `wb_project_context` 实时聚合 Git、语言、构建系统、说明文档、目录结构和最近文件，并返回可比较的上下文版本
- `wb_apply_changes` 对多文件写入和补丁进行统一预检、SHA-256 冲突检查、dry-run、快照与失败回滚
- 服务状态存储可查看占用并按固定保留策略预览或清理任务历史、结果引用、后台 Job、快照、回收站和旧日志；精确恢复管理默认 dry-run，并保留已恢复/已清理的历史状态
- 大型进程输出、后台任务日志、文本搜索和 Git Diff 可返回 `result_ref`，再按字符或行范围读取完整存储结果
- 可选的只读 Git 状态、差异和历史检查
- ZIP、TAR、TAR.GZ 创建与安全解压
- 本地 SQLite 审计记录，并提供有界的审计事件、任务时间线和文件变更历史查询；查询层隐藏正文、环境变量和内部存储绝对路径
- 带健康检查的 Streamable HTTP MCP 服务
- 以 `.cmd` 为主的 Windows 管理脚本，并提供可选 PowerShell 备用包装

## 环境要求

- Windows 10 或 Windows 11
- Python 3.11 或更高版本
- Git 可选
- 支持 MCP 的客户端

## 快速开始

```bat
cd /d C:\Tools\WorkspaceBridge
scripts\windows\install.cmd      rem 正式安装
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd
scripts\windows\health.cmd
```

默认地址：

```text
MCP:    http://127.0.0.1:27677/mcp
Health: http://127.0.0.1:27677/healthz
Ready:  http://127.0.0.1:27677/readyz
```

首次安装会从 `config/workspace-bridge.example.toml` 生成本地 `config/workspace-bridge.toml`。安全默认配置只读开放源码目录，并关闭进程与 Shell；使用前请按需增加明确授权的 `[[roots]]`。

ChatGPT 不能直接连接本机 `127.0.0.1` MCP 地址。可使用 Secure MCP Tunnel 或其他受支持的私有 MCP 连接方式，本地服务本身仍可保持只监听 `127.0.0.1`。

## 推荐 Root 权限布局

建议使用一个只读总览 Root 浏览项目列表，再为允许修改的项目单独配置可写 Root：

```toml
[[roots]]
name = "projects-overview"
path = 'D:\Projects'
permission = "read-only"
allow_process = false
allow_shell = false

[[roots]]
name = "my-project"
path = 'D:\Projects\MyProject'
permission = "read-write"
allow_process = true
allow_shell = false
```

这样 ChatGPT 可以通过 `projects-overview` 查看项目列表，但只有在明确选择 `my-project` 时才能写文件或执行显式进程；Shell 仍保持关闭，确有需要时再单独启用。完整说明见 [工作区 Root 配置](docs/user/configuration.md#recommended-root-layout)。

## 常用命令

```bat
scripts\windows\install-dev.cmd rem 开发安装（含 Ruff/pytest）
scripts\windows\run.cmd       rem 前台运行
scripts\windows\start.cmd     rem 后台启动
scripts\windows\stop.cmd
scripts\windows\restart.cmd
scripts\windows\status.cmd
scripts\windows\health.cmd
scripts\windows\logs.cmd
scripts\windows\doctor.cmd
scripts\windows\uninstall.cmd
```

PowerShell 备用包装位于 `scripts/windows/fallback/`，正式主入口仍为 `.cmd`。

## 文档

- [用户指南](docs/user/README.md)
- [开发文档](docs/developer/README.md)
- [安全策略](SECURITY.md)
- [贡献说明](CONTRIBUTING.md)
- [变更记录](CHANGELOG.md)

## 项目边界

WorkspaceBridge 明确不包含：

- 内嵌 Claude Code、Codex 或其他编码 Agent 执行
- 远程 Worker 注册或任务派发
- 公网 HTTP 上传/下载端点
- 自动 Git commit、push、force-push 或仓库发布

## 当前状态

当前版本是 `0.2.0-beta.1`。核心工具链已可用于本地开发，但仍建议先在非关键工作区验证配置；Beta 期间优先保持 `0.2.x` 工具名称与配置兼容。

## 许可证

MIT
