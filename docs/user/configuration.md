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

<a id="recommended-root-layout"></a>

## 推荐：只读总览 Root + 可写项目 Root

一种实用且安全的配置方式，是将上级开发目录作为只读总览，再把允许 ChatGPT 修改的项目单独配置成可写 Root。

```toml
[[roots]]
name = "codex-overview"
path = 'E:\codex'
permission = "read-only"
allow_process = false
allow_shell = false

[[roots]]
name = "test-workspace"
path = 'E:\codex\workspacebridge-test'
permission = "read-write"
allow_process = true
allow_shell = true
```

这种布局下：

- `codex-overview` 可以列出和读取 `E:\codex` 下的项目，但不能修改文件或执行命令。
- `test-workspace` 可以在 `E:\codex\workspacebridge-test` 内读写、删除与恢复文件、创建和解压归档、执行 Shell、启动进程以及使用 Git。
- 可写子 Root 可以位于只读总览 Root 内，因为每次工具调用都会按选定的 Root 名称独立应用权限策略。
- 需要开放真实项目时，应新增一个单独的可写 `[[roots]]`，而不是把整个总览目录改成可写。

向 ChatGPT 发出操作请求时，可以明确指定 Root：

```text
使用 test-workspace Root 创建测试文件并运行项目检查。
使用 codex-overview Root 只查看项目列表，不要修改文件。
```

修改 `config/workspace-bridge.toml` 后，需要重启 WorkspaceBridge：

```bat
scripts\windows\restart.cmd
scripts\windows\status.cmd
```

随后刷新或重新连接 ChatGPT 应用，使其重新读取能力信息。正确的能力结果应显示：

```text
codex-overview read-only
test-workspace read-write
```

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
