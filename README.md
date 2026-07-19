# WorkspaceBridge

> **AI 生成项目：** 本项目主要由 AI 在人工需求指导与审核下生成。涉及安全、权限、Shell 或进程执行时，请在使用前自行审查源码与配置。

**中文（默认）** | [English](README.en.md)

WorkspaceBridge 是一个 Windows 优先的本地 MCP 服务，使 ChatGPT 能在明确授权的工作区内读取、修改和检查开发项目，同时保留路径边界、恢复能力和审计记录。

## 核心功能

- 通过可配置的工作区 Root 限制文件访问范围和权限
- 提供文件读写、搜索、补丁、压缩和恢复工具
- 支持受控的进程执行、后台任务和运行状态检查
- 支持批处理与可配置工作流，减少连续操作的调用次数
- 提供写前快照、可恢复删除和本地审计记录
- 提供 Windows 安装、启动、停止、诊断、健康检查和登录自启脚本

完整说明见 [工具与常见用途](docs/user/tools.md)。

## 环境要求

- Windows 10 或 Windows 11
- Python 3.11 或更高版本
- 支持 MCP 的客户端
- Git 可选

## 快速开始

```bat
cd /d C:\Tools\WorkspaceBridge
scripts\windows\install.cmd
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\health.cmd
```

安装登录自启：

```bat
scripts\windows\startup-install.cmd
scripts\windows\startup-status.cmd
```

默认地址：

```text
MCP:    http://127.0.0.1:27677/mcp
Health: http://127.0.0.1:27677/healthz
Ready:  http://127.0.0.1:27677/readyz
```

首次安装会从 `config/workspace-bridge.example.toml` 创建被 Git 忽略的本地配置 `config/workspace-bridge.toml`。默认配置只读开放项目目录，并关闭进程与 Shell。

## Root 示例

建议使用“只读总览 Root + 明确可写项目 Root”，并默认关闭 Shell：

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

完整配置见 [配置说明](docs/user/configuration.md)。

## 常用管理命令

```bat
scripts\windows\run.cmd
scripts\windows\start.cmd
scripts\windows\stop.cmd
scripts\windows\restart.cmd
scripts\windows\status.cmd
scripts\windows\health.cmd
scripts\windows\logs.cmd
scripts\windows\doctor.cmd
scripts\windows\startup-install.cmd
scripts\windows\startup-status.cmd
scripts\windows\startup-remove.cmd
scripts\windows\uninstall.cmd
```

开发环境使用 `scripts\windows\install-dev.cmd`。PowerShell 备用包装位于 `scripts/windows/fallback/`，正式入口仍为 `.cmd`。

## 文档导航

- [用户指南](docs/user/README.md)
- [高级批处理与工作流](docs/user/advanced-workflows.md)
- [恢复与清理](docs/user/recovery.md)
- [审计与历史](docs/user/audit.md)
- [工具参考入口](docs/reference/tools.md)
- [开发文档](docs/developer/README.md)
- [安全策略](SECURITY.md)
- [贡献说明](CONTRIBUTING.md)
- [更新日志](CHANGELOG.md)

## 项目边界

WorkspaceBridge 核心包当前不提供以下专用能力：

- Claude Code、Codex 或其他编码 Agent 的内嵌集成、会话管理与任务编排
- 远程 Worker 的注册、管理与任务派发
- 面向公网的通用文件上传或下载 API
- 专用的 Git 写操作与仓库发布工具，例如 commit、push 和 Release 创建

当工作区显式启用进程或 Shell 执行时，调用方仍可能通过本机命令启动外部程序或执行 Git 命令。这类行为不属于 WorkspaceBridge 的内建专用能力，其权限由 Root、进程和 Shell 配置共同控制。

## 当前版本

当前版本为 `0.2.0-beta.2`。Beta 期间建议先在非关键工作区验证配置。

## License

MIT
