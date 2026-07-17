# 配置说明

主配置文件：

```text
config\workspace-bridge.toml
```

## Server

```toml
[server]
host = "127.0.0.1"
port = 27677
transport = "streamable-http"
log_level = "info"
```

除非有明确的局域网部署方案，否则不要将 `host` 改为 `0.0.0.0`。

## Workspace roots

可以配置多个根目录，每个工具调用都必须选择其中一个根名称：

```toml
[[roots]]
name = "projects"
path = 'E:\Projects'
permission = "read-write"
allow_process = true
allow_shell = true

[[roots]]
name = "reference"
path = 'D:\Reference'
permission = "read-only"
allow_process = false
allow_shell = false
```

`permission = "read-only"` 会阻止写入、移动、删除和解压到该根目录。

## Execution

```toml
[execution]
max_timeout_sec = 1800
max_stdout_chars = 50000
max_stderr_chars = 50000
max_parallel_jobs = 3
kill_process_tree_on_timeout = true
default_shell = "cmd.exe"
```

主 Shell 默认使用 CMD。PowerShell 可以作为备用 Shell，但不是项目运行所必需的。

## Policy

```toml
[policy]
snapshot_before_write = true
trash_instead_of_delete = true
shell_enabled = true
```

建议保留前两项。关闭 `shell_enabled` 后，显式进程工具仍可按配置工作，但 Shell 字符串命令会被禁止。

## Git

```toml
[git]
enabled = true
allow_commit = false
allow_push = false
allow_force = false
```

当前 MCP 只公开 Git 状态、差异和历史读取工具。配置中禁止提交和推送，用于明确安全边界并为未来扩展保留兼容性。
