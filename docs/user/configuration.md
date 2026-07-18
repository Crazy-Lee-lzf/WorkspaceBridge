# 配置说明

本地主配置文件：

```text
config\workspace-bridge.toml
```

该文件由 Git 忽略；公开模板是 `config\workspace-bridge.example.toml`。首次运行 `install.cmd` 时若本地配置不存在，会自动复制安全模板，不会覆盖已有配置。

## Server

```toml
[server]
host = "127.0.0.1"
port = 27677
transport = "streamable-http"
log_level = "info"
```

除非有明确的局域网部署方案，否则不要将 `host` 改为 `0.0.0.0`。


## State directories and result storage

```toml
[state]
database = "../data/workspace-bridge.db"
artifact_dir = "../data/artifacts"
trash_dir = "../data/trash"
job_dir = "../data/jobs"
task_dir = "../data/tasks"
result_dir = "../data/results"
log_dir = "../data/logs"
pid_file = "../data/workspace-bridge.pid"
```

`task_dir` 由 WorkspaceBridge 管理，用于持久化统一任务状态；`result_dir` 用于保存进程输出、搜索匹配和 Git Diff 的大型结果引用。该目录不属于任何工作区 Root，客户端只能通过 `wb_read_result` 和 `wb_read_result_range` 读取有界内容，不能传入本地路径直接访问。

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

这种布局下：

- `projects-overview` 可以列出和读取 `D:\Projects` 下的项目，但不能修改文件或执行命令。
- `my-project` 可以在 `D:\Projects\MyProject` 内读写、删除与恢复文件、创建和解压归档并启动显式进程；示例仍关闭 Shell，需要时必须同时显式开启 Root 与全局策略。
- 可写子 Root 可以位于只读总览 Root 内，因为每次工具调用都会按选定的 Root 名称独立应用权限策略。
- 需要开放真实项目时，应新增一个单独的可写 `[[roots]]`，而不是把整个总览目录改成可写。

向 ChatGPT 发出操作请求时，可以明确指定 Root：

```text
使用 my-project Root 创建测试文件并运行项目检查。
使用 projects-overview Root 只查看项目列表，不要修改文件。
```

修改 `config/workspace-bridge.toml` 后，需要重启 WorkspaceBridge：

```bat
scripts\windows\restart.cmd
scripts\windows\status.cmd
```

随后刷新或重新连接 ChatGPT 应用，使其重新读取能力信息。正确的能力结果应显示：

```text
projects-overview read-only
my-project read-write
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


## Limits

```toml
[limits]
max_read_file_mb = 10
max_write_file_mb = 50
max_archive_mb = 2048
max_directory_entries = 5000
max_result_mb = 100
```

`max_result_mb` 是每个命名结果条目的最大存储大小。进程的 stdout/stderr 分别是独立条目；超过限制时会在清单和读取结果中标记 `storage_truncated=true`。该限制不替代进程、搜索和 Git 工具本身的采集上限。

## Policy

```toml
[policy]
snapshot_before_write = true
trash_instead_of_delete = true
shell_enabled = false
```

公开模板默认关闭 `shell_enabled`，建议只在确有必要且 Root 级 `allow_shell=true` 时启用。关闭后，显式进程工具仍可按配置工作，但 Shell 字符串命令会被禁止。

## Retention

```toml
[retention]
enabled = true
results_days = 14
jobs_days = 14
tasks_days = 14
snapshots_days = 30
trash_days = 30
logs_days = 14
max_cleanup_items = 1000
```

保留策略只在显式调用 `wb_cleanup_storage` 时执行，不会在服务启动、写文件或创建结果时自动删除状态。`wb_get_storage_status` 会使用相同配置计算当前候选项。

- `results_days`：大型结果引用的最短保留天数；
- `jobs_days`：已结束后台 Job 状态和日志的最短保留天数；
- `tasks_days`：已结束统一任务状态记录的最短保留天数；
- `snapshots_days`：写前快照的最短保留天数；
- `trash_days`：可恢复删除条目的最短保留天数；
- `logs_days`：非活动日志的最短保留天数；
- `max_cleanup_items`：单次清理允许选择的最大条目数，范围 1～10000。

所有天数配置最小为 1。`enabled=false` 会禁用实际删除，但状态查询仍然可用。活动 Job、活动统一任务、当前活动日志，以及仍被保留 Job 或任务记录引用的结果不受时间配置影响，始终自动保护。

## Configured workflows

```toml
[workflows]
enabled = true
directory = "workflows"
max_definitions = 100
max_file_kb = 256
max_inputs = 20
max_input_chars = 50000
```

`directory` 相对于主 TOML 文件目录解析，因此默认值指向 `config/workflows`。服务不会自动把该目录注册为专用工作区 Root，但它可能被更上层的只读总览 Root 覆盖。为防止工作区写权限持久化修改流程，启动时会拒绝位于任何 `read-write` Root 内的配置工作流目录。

- `enabled`：全局启用或关闭配置工作流；关闭后内置三个工作流仍可使用；
- `max_definitions`：最多扫描的 `.json` 定义文件数，范围 1～500；超过时配置工作流整体不加载并报告错误；
- `max_file_kb`：单个定义文件最大大小，范围 1～1024KB；
- `max_inputs`：单个工作流最多声明的输入数，范围 1～100；
- `max_input_chars`：单个定义的输入 Schema，以及一次运行全部输入序列化后的最大字符数，范围 1000～1000000。

定义文件采用 UTF-8 JSON，只加载文件名以 `.json` 结尾的普通文件，不跟随符号链接，并拒绝重复对象键和非有限数值。服务在 `wb_list_workflows` 和运行配置工作流前检查目录变化；定义文件本身可热重载。修改以上 TOML 参数或目录路径后需要重启 WorkspaceBridge。

仓库提供：

```text
config/workflows/README.md
config/workflows/project-summary.json.example
```

复制示例为新的 `.json` 文件前，应先检查其 `allowed_tools`、输入 Root 枚举和写操作风险。定义错误由 `wb_list_workflows` 返回，不会自动执行。

## Git

```toml
[git]
enabled = true
allow_commit = false
allow_push = false
allow_force = false
```

当前 MCP 只公开 Git 状态、差异和历史读取工具。配置中禁止提交和推送，用于明确安全边界并为未来扩展保留兼容性。
