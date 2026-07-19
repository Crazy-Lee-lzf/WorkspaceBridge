# 配置说明

本地主配置文件：

```text
config\workspace-bridge.toml
```

该文件被 Git 忽略；公开模板为 `config\workspace-bridge.example.toml`。正式安装只会在本地配置缺失时复制模板，不会覆盖已有配置。

## Server

```toml
[server]
host = "127.0.0.1"
port = 27677
transport = "streamable-http"
log_level = "info"
```

除非存在经过审查的局域网部署方案，否则保持监听 `127.0.0.1`，不要改为 `0.0.0.0`。

## 状态目录

`[state]` 配置审计数据库、日志、PID、任务、结果、快照和回收站等运行目录。默认位于仓库的 `data` 下，并被 Git 忽略。调用方不应直接依赖内部绝对路径；大型输出通过结果引用读取，恢复内容通过恢复工具管理。

## Workspace Roots

每次工作区工具调用都必须选择一个 Root。建议先配置只读总览，再为确实允许修改的项目增加单独的可写 Root：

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

- `read-only` Root 不能写入、移动、删除或解压文件。
- `allow_process` 控制前台进程、后台任务和会启动进程的工作流步骤。启用后应视为允许服务账户权限下的任意代码执行；Root 路径限制不是进程沙箱。
- `allow_shell` 默认应为 `false`；字符串后台任务与 Shell 工具还必须同时满足全局 `shell_enabled=true`、Root 的 `allow_shell=true` 和 `allow_process=true`。
- 可写子 Root 可以位于只读总览 Root 内；权限按调用中选定的 Root 独立判断。

修改 Root 后需重启服务，并刷新 ChatGPT 中的应用连接：

```bat
scripts\windows\restart.cmd
scripts\windows\health.cmd
```

## 启用 Shell

Shell 可以执行任意本机命令，仅在确有需要时启用。必须同时满足：

```toml
[policy]
shell_enabled = true

[[roots]]
name = "shell-project"
path = 'D:\Projects\ShellProject'
permission = "read-write"
allow_process = true
allow_shell = true
```

全局 `shell_enabled`、Root 级 `allow_shell` 或 `allow_process` 任一为 `false`，Shell 工具和字符串后台任务都会被拒绝。参数化进程工具不会经过 Shell 字符串审计，但仍可启动 Python、PowerShell、CMD 或任意可执行文件，因此同样必须按任意代码执行权限管理。可靠隔离应依靠独立低权限系统账户和 NTFS ACL，而不是命令黑名单。

## 执行和资源限制

`[execution]` 控制超时、输出上限、并行任务数、默认 Shell 和超时后的进程树清理；`[limits]` 控制文件、压缩包、目录列表和大型结果的大小上限。建议从公开模板开始，只在有明确依据时提高限制。

## 写入与删除策略

```toml
[policy]
snapshot_before_write = true
trash_instead_of_delete = true
shell_enabled = false
```

建议保持写前快照与可恢复删除开启。恢复、清理和保留策略见 [恢复与清理](recovery.md)。

## 配置工作流

`[workflows]` 控制配置工作流目录及资源限制。工作流定义、目录安全要求、输入、热重载和失败策略见 [高级批处理与工作流](advanced-workflows.md)。

## Git

```toml
[git]
enabled = true
allow_commit = false
allow_push = false
allow_force = false
```

核心包提供只读 Git 状态、Diff 和历史工具，不提供专用的 commit、push 或 Release 工具。若显式开放进程或 Shell，调用方仍可能执行本机 Git 命令，其权限由相应 Root 和执行策略控制。
