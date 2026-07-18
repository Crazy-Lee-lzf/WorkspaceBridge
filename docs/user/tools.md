# 工具与常见用途

WorkspaceBridge 当前公开 54 个 `wb_*` 工具。

## 工具帮助与自动发现

- `wb_get_capabilities`
- `wb_get_tool_help`

MCP 客户端连接 WorkspaceBridge 时，会通过协议方法 `tools/list` 自动获得全部公开工具的名称、说明和输入 JSON Schema。因此 ChatGPT 等正常 MCP 客户端不需要先手动调用 Help 才能使用工具。

`wb_get_capabilities` 用于查看当前 Root、权限开关、工具名称、限制和工作流，不返回每个工具的完整参数结构。需要像命令行 `help` 一样主动查看使用方式时，使用 `wb_get_tool_help`。

列出紧凑工具目录：

```json
{}
```

按名称、分类或说明搜索：

```json
{
  "query": "process",
  "limit": 20
}
```

查看一个工具的完整帮助：

```json
{
  "tool": "wb_run_process"
}
```

精确查询返回：

- 工具名称、分类和说明；
- 必填参数与可选参数；
- 参数类型、默认值、枚举和上下限；
- `minimal_arguments`：只包含必填参数的最小调用模板；
- `default_arguments`：所有声明默认值的参数；
- `call_template`：必填参数加默认参数的完整调用参考；
- `input_schema`：MCP 注册使用的原始 JSON Schema。

目录模式不会返回每个工具的完整 Schema，默认及最多返回 100 项；这样可以避免一次 Help 请求重复输出全部大型定义。`tool` 与 `query` 不能同时提供。该工具只读取静态公开定义，不读取文件、不执行命令，也不扩大任何 Root 或工具权限，可放入顺序或并行 `wb_batch`。

## 系统检查

- `wb_get_capabilities`
- `wb_get_system_info`
- `wb_get_storage_status`
- `wb_cleanup_storage`
- `wb_read_result`
- `wb_read_result_range`
- `wb_get_disk_usage`
- `wb_list_processes`
- `wb_list_ports`


## 大型结果引用

进程、Shell、后台 Job 日志、文本搜索或 Git Diff 的正文被 `summary`、`tail`、`errors` 或全局输出上限省略时，如果原始正文达到 1000 个字符，结果会附带：

```json
{
  "result_ref": "res_0123456789abcdef",
  "result_entries": ["stdout", "stderr"],
  "result_storage_truncated": false
}
```

服务端将结果保存在自己的 `result_dir` 中，不会向 MCP 客户端暴露本地文件路径。当前条目名称包括：

- 进程、Shell 和后台 Job 日志：`stdout`、`stderr`；
- 文本搜索：`matches`，格式为每行一个 JSON 对象的 JSONL；
- Git Diff：`diff`。

不提供 `entry` 时，`wb_read_result` 只返回清单和元数据：

```json
{
  "result_ref": "res_0123456789abcdef"
}
```

按字符分页读取：

```json
{
  "result_ref": "res_0123456789abcdef",
  "entry": "stdout",
  "offset_chars": 0,
  "max_chars": 10000
}
```

按行范围读取：

```json
{
  "result_ref": "res_0123456789abcdef",
  "entry": "diff",
  "start_line": 120,
  "end_line": 200,
  "max_chars": 20000
}
```

`source_truncated=true` 表示原工具在采集阶段已经达到自己的结果上限，例如搜索达到 `max_results`；`storage_truncated=true` 表示服务端结果条目超过 `max_result_mb`，存储副本也被截断。两种情况都会显式返回，不能把引用误认为绝对完整的原始数据。结果读取器是只读工具，可以放入顺序或并行 `wb_batch`。历史引用由 `wb_get_storage_status` 和默认 dry-run 的 `wb_cleanup_storage` 按保留策略管理；仍被保留 Job 或统一任务记录引用的结果不会被单独清理。

## 统一任务模型

- `wb_get_task`
- `wb_list_tasks`
- `wb_wait_task`
- `wb_cancel_task`

以下顶层工具会额外生成持久化 `task_id`：

- `wb_run_process`：`process`；
- `wb_run_shell`：`shell`；
- `wb_start_job`：`job`；
- `wb_run_workflow`：`workflow`；
- `wb_batch`：`batch`；
- `wb_apply_changes`：`transaction`；
- `wb_cleanup_storage`：`maintenance`。

工作流和 Batch 内部对子工具的调用不会再生成独立任务记录，避免一次复合调用产生大量无意义历史项。原工具返回结构保持兼容；受跟踪调用会在统一外层和结果对象中附带同一个 `task_id`。后台 Job 仍保留原有 `job_id`，其 Job 查询、等待和日志结果也会返回对应 `task_id`。

统一任务结构示例：

```json
{
  "task_id": "task_0123456789ab",
  "task_type": "workflow",
  "operation": "wb_run_workflow",
  "source_id": "workflow_0123456789ab",
  "status": "succeeded",
  "terminal": true,
  "phase": "completed",
  "created_at": 1234567890.0,
  "started_at": 1234567890.0,
  "finished_at": 1234567891.0,
  "duration_ms": 1000,
  "progress": {"completed": 4, "total": 4},
  "summary": {},
  "result_ref": null,
  "error": null,
  "cancel_supported": false
}
```

统一状态为：

- `queued`、`running`；
- `succeeded`、`partial`、`failed`；
- `cancelled`、`timed_out`、`interrupted`。

`partial` 用于工作流或 Batch 中部分步骤成功、部分步骤失败、阻塞或跳过的情况。`phase` 用于说明更具体的执行阶段，例如 `queued`、`executing`、`validated`、`previewed`、`completed` 或失败类型。

查询单个任务：

```json
{"task_id": "task_0123456789ab"}
```

筛选任务历史：

```json
{
  "statuses": ["failed", "partial"],
  "task_types": ["workflow", "batch"],
  "active_only": false,
  "limit": 50
}
```

`wb_list_tasks` 单次最多返回 200 条，并按创建时间从新到旧排列。`wb_get_task` 和 `wb_list_tasks` 是只读工具，可用于顺序或并行 `wb_batch`。

统一等待：

```json
{
  "task_id": "task_0123456789ab",
  "timeout_sec": 120
}
```

`wb_wait_task` 对终态任务立即返回；对后台 Job 使用原 Job 条件变量等待；对正在其他服务线程中执行的前台复合任务等待统一任务状态变化。`wait_timed_out=true` 只表示本次等待到期，不会取消任务。

当前只有后台 Job 支持统一取消。`wb_cancel_task` 会调用原有进程树终止逻辑；对已经结束的任务调用时是幂等的，返回 `already_terminal=true`。工作流、Batch、事务和同步进程首版不支持中途取消，`cancel_supported=false`。`wb_wait_task` 和 `wb_cancel_task` 不允许嵌入 `wb_batch`。

任务记录保存在服务自有 `task_dir`，不暴露本地路径。服务重启后已完成任务仍可查询；重启时仍处于运行状态的非 Job 任务会标记为 `interrupted`，后台 Job 则根据持久化 Job 状态重新同步。已有旧 Job 在首次加载新版本时会自动补建统一任务记录。

## 审计查询、任务历史与文件变更历史

- `wb_list_audit_events`
- `wb_get_audit_event`
- `wb_list_file_changes`
- `wb_get_task_history`

WorkspaceBridge 的 SQLite 审计库原本已经记录请求、工具调用、文件变更、可恢复删除和归档产物。以上四个只读工具提供有界查询层，不会直接暴露数据库路径，也不会绕过 Root、文件或进程权限。

### 审计事件

`wb_list_audit_events` 可跨以下事件类型查询：

```text
request
tool_call
file_change
deleted_item
artifact
```

常用筛选包括：

```json
{
  "event_types": ["tool_call", "file_change"],
  "tools": ["wb_write_file", "wb_apply_patch"],
  "root": "workspace",
  "path_prefix": "src/",
  "risk_levels": ["medium", "high"],
  "errors_only": false,
  "since": 1784300000,
  "until": 1784400000,
  "limit": 50,
  "offset": 0
}
```

也可以按顶层 `request_id` 或统一 `task_id` 查询。二者互斥；按任务查询时，服务端同时匹配任务根请求和以 `根请求ID:` 开头的工作流、Batch 子调用。

列表返回紧凑事件，单条事件使用稳定标识：

```text
request:123
tool_call:456
file_change:78
deleted_item:12
artifact:9
```

再通过以下调用获取详情：

```json
{
  "event_id": "tool_call:456"
}
```

不存在的事件返回 `AUDIT_EVENT_NOT_FOUND`。

请求事件详情只返回参数名称和受限摘要。以下内容不会作为原值返回：

- 文件正文和补丁正文；
- 环境变量；
- Shell/后台命令请求参数；
- 配置工作流输入值；
- 搜索 `query` 原值；
- 密码、Token、Authorization、私钥等敏感键。

工具调用详情中的命令摘要来自既有有界审计摘要，并在查询时再次进行 Bearer、凭据 URL、敏感键值和长 Token 的尽力脱敏。该摘要不应被当作完整命令备份。内部 `snapshot_path`、`trash_path`、完整产物绝对路径不会返回；只提供 `snapshot_available`、`recoverable_recorded` 或产物文件名等安全元数据。

### 分页

单次最多返回 200 条，`offset` 最大为 10,000。首次查询未提供 `until` 时，服务端会固定一个 `as_of` 时间；若还有下一页，会返回：

```json
{
  "next_page": {
    "offset": 50,
    "limit": 50,
    "until": 1784397000.123
  }
}
```

后续查询应复用该 `until`，避免新的审计写入让 offset 页面发生漂移。达到最大 `offset=10000` 且仍有更多记录时，返回 `pagination_limit_reached=true`，不再生成不可执行的下一页参数。审计查询自己的请求会在当前查询中排除，但会作为正常审计记录出现在后续查询中。

### 文件变更历史

按路径前缀查询：

```json
{
  "root": "workspace",
  "path_prefix": "src/workspace_bridge/",
  "operations": ["write", "patch", "transaction_write"],
  "limit": 100
}
```

按精确路径查询：

```json
{
  "root": "workspace",
  "path": "src/workspace_bridge/server.py"
}
```

`path` 与 `path_prefix` 互斥。当前新记录覆盖：

```text
write
patch
transaction_write / transaction_patch
copy
move_from / move_to
delete
restore
extract_archive
```

删除操作仍保留独立 `deleted_item` 审计事件，供后续精确回收站管理使用；`wb_list_file_changes` 会把同一次新版本删除的双记录折叠为一条文件变更。旧版本可能没有记录复制、移动目标、恢复、删除或解压变更，结果中的 `coverage.historical_note` 会明确提示。

### 任务历史

```json
{
  "task_id": "task_0123456789ab",
  "limit": 100,
  "offset": 0
}
```

返回：

- 当前统一任务记录；
- 根请求 ID 和子请求数量；
- 按类型统计的审计事件数；
- 文件操作计数；
- 最多 100 个变更路径；
- 分页时间线。

任务历史分页同样返回 `as_of` 和可直接复用的 `next_page.until`；后续调用应同时传回 `offset`、`limit` 和 `until`。

任务关联依赖仍存在的统一任务记录。任务记录被保留策略清理后，SQLite 中的原始审计事件仍可按请求、工具、Root、路径和时间查询，但不会再自动标注已经删除的 `task_id`，`wb_get_task_history` 也无法查询已清理任务。

服务器现在会在异常返回时补记尚未由工具层记录的失败 `tool_call`，因此参数错误、路径错误等可以通过 `errors_only=true` 查询；工具层已经记录过失败时不会重复写入。

这四个工具都是只读工具，可用于顺序或并行 `wb_batch`，也可被安全配置工作流显式加入 `allowed_tools`。

## 快照与回收站精确管理

- `wb_list_recovery_items`
- `wb_get_recovery_item`
- `wb_restore_snapshot`
- `wb_restore_trash_item`
- `wb_cleanup_recovery_items`
- `wb_restore_deleted`（兼容接口）

快照和回收站条目使用稳定 ID：

```text
snapshot:<file_change_id>
trash:<deleted_item_id>
```

条目状态为：

- `active`：内部存储存在，可以恢复或清理；
- `missing`：数据库仍有历史记录，但内部文件已经缺失或未通过存储边界检查；
- `restored`：回收站条目已恢复到原 Root/相对路径；
- `cleaned`：条目已被精确清理或保留策略清理。

默认列表只返回 `active` 和 `missing`，也可以显式查询全部状态：

```json
{
  "item_types": ["snapshot", "trash"],
  "statuses": ["active", "missing", "restored", "cleaned"],
  "root": "test-workspace",
  "path_prefix": "src/",
  "limit": 50,
  "offset": 0
}
```

还可以按精确 `path`、`task_id`、`request_id` 和时间范围筛选。列表采用与审计历史相同的固定 `as_of/until` 分页；单页最多 200 条，最大 offset 为 10,000。为了避免一次查询扫描无限增长的状态库，单次最多检查 20,000 条数据库记录；若达到该上限，返回 `scan_truncated=true` 和 `matched_is_lower_bound=true`。

精确详情不会返回内部 `snapshot_path`、`trash_path` 或状态目录绝对路径，只提供 Root、相对路径、条目类型、大小、哈希、可用性以及当前目标元数据：

```json
{
  "item_id": "snapshot:123"
}
```

### 恢复文件快照

`wb_restore_snapshot` 默认 `dry_run=true`。预览会返回：

- 当前目标是否存在；
- 当前目标 SHA-256；
- 快照 SHA-256；
- 正式恢复是否必须提供 `expected_current_sha256`；
- 是否会创建撤销用安全快照。

```json
{
  "snapshot_id": "snapshot:123"
}
```

若目标文件仍存在，正式恢复必须把预览返回的当前哈希原样传回：

```json
{
  "snapshot_id": "snapshot:123",
  "dry_run": false,
  "expected_current_sha256": "<current sha256>"
}
```

哈希不一致时返回 `FILE_CONFLICT`，不会覆盖目标。正式覆盖前，当前目标会先保存为新的安全快照，成功结果返回 `safety_snapshot_id`，因此恢复操作本身仍可撤销。若目标已经不存在，可不提供当前哈希；恢复仍使用临时文件和原子替换。首版快照恢复只支持普通文件，不恢复目录快照。

源快照在恢复后保持 `active`，可以重复使用，直到显式清理或保留策略清理。

### 恢复回收站条目

回收站恢复同样默认 dry-run：

```json
{
  "trash_id": "trash:456"
}
```

预览返回目标冲突和是否可执行。正式恢复：

```json
{
  "trash_id": "trash:456",
  "dry_run": false
}
```

只会恢复到数据库记录的原 Root 和相对路径，文件和目录都支持。目标已存在时拒绝恢复，不覆盖现有内容。成功后条目状态变为 `restored`。原有 `wb_restore_deleted` 继续接受原始绝对路径以保持兼容，但会同步标记实际选中的 `trash:<id>` 已恢复；新调用应优先使用稳定 ID。

### 精确清理

`wb_cleanup_recovery_items` 最多接受 100 个明确 ID，并默认 dry-run：

```json
{
  "item_ids": ["snapshot:123", "trash:456"]
}
```

正式执行必须显式设置：

```json
{
  "item_ids": ["snapshot:123", "trash:456"],
  "dry_run": false
}
```

所有 ID 会先完整预检；存在未知 ID、重复 ID 或数量超限时，不会开始处理任何条目。`active` 条目删除内部文件并记录 `cleaned`；内部文件已经缺失的 `missing` 条目也可只清理历史状态。`restored` 或已经 `cleaned` 的条目会跳过，不会触碰当前工作区文件。

内部存储路径必须位于 WorkspaceBridge 自己管理的 snapshot/trash 目录，符号链接、越界路径以及把 snapshots 子树伪装成 trash 的记录都不会被恢复或删除。清理是显式永久操作，不允许放入 `wb_batch`；只读的列表和详情可放入并行 Batch。恢复工具可进入顺序 Batch 或显式配置工作流，但仍经过目标 Root 的写权限、路径和审计检查。

`RECOVERY_ITEM_NOT_FOUND` 表示稳定 ID 不存在；条目存在但状态不可恢复时使用普通参数错误。若恢复过程中最终审计写入失败，文件和状态会尽力回滚；永久清理是逐条尽力执行，个别失败返回 `partial` 和失败列表。精确清理属于持久化 `maintenance` 任务，预览阶段为 `phase=previewed`，正式执行的 counts 会进入任务摘要。

保留策略清理与精确清理都不再删除原 SQLite 历史行：快照记录保存 `snapshot_removed_at/request_id`，回收站记录保存 `restored_at/request_id` 或 `purged_at/request_id`。因此后续仍可区分“已经恢复”和“已经清理”。对应审计事件会公开 `snapshot_status` 或 `recovery_status`，但不会公开内部路径。由请求 ID、时间和原始文件名派生的状态文件名会对整体进行 Windows/POSIX 安全转换并限制为 120 字符。

## 状态存储与保留策略

- `wb_get_storage_status`
- `wb_cleanup_storage`

`wb_get_storage_status` 只读扫描 WorkspaceBridge 自己管理的状态目录，按分类返回条目数、总字节数、当前保留策略下的候选数量、候选字节数、受保护数量以及最早/最新时间。当前分类为：

- `jobs`：后台 Job JSON 状态和对应 stdout/stderr 目录；
- `tasks`：统一任务状态 JSON，包含任务类型、状态、阶段、进度、摘要和结果引用；
- `results`：由大型进程输出、搜索、Git Diff 和后台任务日志生成的 `result_ref`；
- `snapshots`：写文件或补丁前生成的快照；
- `trash`：`wb_delete_path` 产生的可恢复回收站条目；
- `logs`：状态日志目录中的旧日志和旧日志目录。

`wb_cleanup_storage` 默认 `dry_run=true`，因此不带参数调用只会返回计划，不会删除任何内容。正式执行必须显式设置 `dry_run=false`。调用方可通过 `categories` 选择一个或多个固定分类，并使用 `max_items` 限制单次最多处理多少条；该值不能超过配置的 `retention.max_cleanup_items`。

```json
{
  "categories": ["jobs", "tasks", "results", "snapshots", "trash", "logs"],
  "dry_run": true,
  "max_items": 200
}
```

安全边界：

- `queued` 或 `running` 的后台 Job 和统一任务记录始终受保护；
- 仍被保留后台 Job 引用的 `job` 类型任务记录不会单独清理，避免 Job 返回失效的 `task_id`；
- 当前活动日志 `workspace-bridge.log` 始终受保护；
- 仍被保留后台 Job 或统一任务记录引用的 `result_ref` 不会删除；
- 若同一次调用同时清理旧 Job、旧任务与旧结果，只有计划删除的 Job/任务不再保护其结果；任一拥有者清理失败时，对应结果会继续保留；
- 删除快照后会将 `snapshot_path` 置空并记录清理时间/请求 ID；删除回收站条目后保留原恢复记录，并标记 `purged_at/purged_request_id`；
- `retention.enabled=false` 时，即使显式设置 `dry_run=false`，工具也只返回 `status=disabled`，不会删除任何内容。

清理按 `jobs → tasks → results → snapshots → trash → logs` 顺序执行，但不是跨分类事务。个别条目删除失败时会返回 `status=partial` 和失败列表，已成功删除的其他条目不会自动恢复。`wb_cleanup_storage` 不允许嵌入 `wb_batch`；只读的 `wb_get_storage_status` 可用于顺序或并行 Batch。

## 批处理

- `wb_batch`

`wb_batch` 在一次 MCP 请求中执行最多 20 个执行步骤。普通操作与显式补偿定义共同占用该上限。每个子操作仍独立执行原工具的参数校验、Root 权限检查、超时和审计，不会获得额外权限。未提供 `depends_on` 时，顺序与并行模式保持原有行为。

每个操作可声明同一批次内其他操作 ID：

```json
{
  "mode": "sequential",
  "stop_on_error": false,
  "return_mode": "summary",
  "operations": [
    {
      "id": "context",
      "tool": "wb_project_context",
      "arguments": {"root": "test-workspace"}
    },
    {
      "id": "status",
      "tool": "wb_git_status",
      "arguments": {"root": "test-workspace"},
      "depends_on": ["context"]
    }
  ]
}
```

`depends_on` 的规则：

- 可以引用数组中位于前面或后面的操作，执行顺序由依赖图而不是声明位置决定；
- 依赖 ID 必须存在、不能重复、不能引用自身；
- 循环依赖会在任何子工具执行前拒绝整个 Batch；
- 最大节点数和最大依赖深度均为 20；
- 前序结果只能通过下面的显式引用对象写入后一步 `arguments`，不会执行字符串插值或表达式。

### 前序结果引用

引用对象可以出现在 `arguments` 的任意字典或数组位置：

```json
{
  "id": "read",
  "tool": "wb_read_files",
  "depends_on": ["find"],
  "arguments": {
    "root": "test-workspace",
    "paths": {
      "$ref": "find",
      "path": ["result", "results"],
      "take": 20,
      "select": ["path"]
    }
  }
}
```

字段含义：

- `$ref`：同一 Batch 中的源操作 ID；源操作必须同时直接列在当前节点的 `depends_on` 中；
- `path`：从源工具统一响应中读取字段，首段必须是 `result`；字符串段读取对象字段，整数段读取数组下标；
- `take`：可选，只能用于数组，先保留前 1～100 项；
- `select`：可选，只能用于数组；对每一项读取同一条受限字段路径，常用于把 `[{"path": ...}]` 转成路径字符串数组；
- `default`：可选；当主 `path` 不存在时使用的字面量，内部不能再包含 `$ref`。

引用只读取源节点未经 Batch `return_mode` 压缩的原始统一响应，但源工具自身选择的 `return_mode`、搜索上限和截断仍然有效。目标工具收到解析后的普通参数后，仍会执行自己的 Schema、Root 权限、路径边界、进程权限和审计检查。引用不会扩大任何权限。

固定边界：

- 每个操作最多 20 个引用；
- `arguments` 最大嵌套深度 20；
- `path` 最大 8 段，`select` 最大 4 段；
- 引用数组最多 100 项；超过时必须显式使用 `take`；
- 单个解析值序列化后最多 50000 字符；
- 单个操作全部解析参数序列化后最多 100000 字符。

未知源、未直接声明依赖、非法路径、未知描述符字段或超限参数会在任何子节点执行前让整个 Batch 返回 `INVALID_PARAMS`。描述符通过预检但运行时字段不存在、类型不适合 `take/select` 或值超出大小上限时，只有当前子节点返回 `BATCH_REFERENCE_ERROR`；它的下游节点按正常依赖规则变为 `blocked`。提供 `default` 可以处理允许缺失的主字段。

Batch 顶层结果增加 `has_references` 和 `references_resolved`。实际包含引用的操作会返回 `references_declared` 与 `references_resolved`；阻塞或全局跳过的节点不会解析引用，因此后者为 0。统一任务摘要也保留这些 Batch 引用统计。

### 失败策略与显式补偿

每个操作可以设置 `on_failure`：

- `inherit`：默认值；沿用顶层 `stop_on_error`，true 等价于 `stop`，false 等价于 `continue`；
- `continue`：当前操作失败后，无依赖关系且尚未执行的其他分支可以继续；
- `stop`：当前操作失败后，停止尚未执行的无关节点；其依赖下游仍按正常规则变为 `blocked`；
- `compensate`：当前操作失败后执行显式 `compensation`，仅支持顺序模式。

示例：部署后的验证失败时把已生成文件移动到回滚位置，然后继续其他独立检查：

```json
{
  "id": "verify",
  "tool": "wb_read_file",
  "depends_on": ["deploy"],
  "arguments": {
    "root": "test-workspace",
    "path": "health.ok"
  },
  "on_failure": "compensate",
  "compensation": {
    "tool": "wb_move_path",
    "arguments": {
      "root": "test-workspace",
      "source": {
        "$ref": "deploy",
        "path": ["result", "path"]
      },
      "destination": "rollback/deployed.bin"
    },
    "after": "continue"
  }
}
```

`compensation` 只允许：

- `tool`：必须属于 Batch 原有允许工具，且必须同步完成；异步 `wb_start_job` 禁止作为补偿；
- `arguments`：普通工具参数，可使用前序结果引用，但引用源仍必须直接列在父操作的 `depends_on` 中；
- `after`：`continue` 或 `stop`，默认 `stop`。

补偿只有在主操作实际失败后才会运行。主操作成功、被阻塞或被跳过时，不会预先执行或安排补偿。补偿成功后按照 `after` 决定是否继续；补偿失败时，无论 `after` 设置为何都会停止尚未执行的无关节点。

原操作即使补偿成功也仍保持 `status=failed`，并额外返回：

```json
{
  "failure_policy": "compensate",
  "compensated": true,
  "compensation": {
    "id": "verify.compensation",
    "tool": "wb_move_path",
    "status": "succeeded",
    "after": "continue"
  }
}
```

Batch 顶层用 `has_failure_policies`、`has_compensations` 和实际触发时的 `compensations.attempted/succeeded/failed` 汇总补偿情况。主 `counts` 仍只统计普通操作，保持向后兼容；统一任务摘要会保留补偿统计。

补偿是尽力而为的独立工具调用，不是跨步骤事务，也不会自动推导逆操作。它仍经过原工具全部权限与审计检查。`stop` 或补偿失败只能阻止尚未执行的节点，不能撤销此前拓扑层中已经完成的无关操作。需要真正原子的多文件修改时，应使用 `wb_apply_changes`，而不是依赖 Batch 补偿。

节点只有在所有直接依赖均为 `succeeded` 后才执行。结果状态含义：

- `succeeded`：原工具调用的统一响应 `ok=true`；
- `failed`：原工具调用失败；
- `blocked`：至少一个直接依赖为 `failed`、`skipped` 或 `blocked`，节点未执行；
- `skipped`：顺序模式中启用 `stop_on_error=true` 后，节点与失败节点没有依赖阻塞关系，但因全局停止策略未执行。

`blocked` 节点返回 `blocked_by`、`dependency_statuses` 和 `skip_reason=dependency_not_succeeded`；全局跳过节点返回 `skip_reason=stop_on_error`。`counts` 保留原有 `total/succeeded/failed/skipped` 字段，并仅在实际出现阻塞节点时增加 `blocked`。结果中的 `has_dependencies` 表示本批次是否声明了依赖。

执行模式：

- `mode=sequential`：按拓扑可执行顺序一次运行一个节点；`stop_on_error=false` 时，无关分支可在其他分支失败后继续；
- `mode=parallel`：同一拓扑层中已就绪的节点并行执行，下一层等待依赖层完成；仍要求 `stop_on_error=false`，所有节点必须属于现有只读并行白名单，并且只允许 `on_failure=inherit/continue`；
- 无论实际执行顺序如何，最终 `operations` 数组始终保持输入顺序。

禁止嵌套 `wb_batch`。`return_mode` 可选 `summary`、`errors` 或 `full`，依赖状态元数据在三种模式中均会保留。可运行 `python benchmarks/benchmark_batch.py` 测量本机直接调用与批处理的差异。

## 工作流

- `wb_list_workflows`
- `wb_run_workflow`

WorkspaceBridge 同时支持代码内置工作流和受控配置工作流。`wb_list_workflows` 返回两类工作流、配置定义版本、风险级别和有界加载错误；默认只返回紧凑元数据。该工具只读，可放入顺序或并行 `wb_batch`。

### 内置工作流

当前内置模板为：

- `project-preflight`：聚合顶层目录、项目语言、构建文件、README/CLAUDE.md/AGENTS.md 元数据、Git 状态和最近提交；
- `verify-changes`：执行固定的 Git whitespace 检查，并在检测到 Python 项目时执行 Ruff 和 pytest；
- `git-preflight`：分类已暂存、未暂存、未跟踪和冲突文件，统计 staged/unstaged Diff，并检查 whitespace、敏感文件名和常见运行产物。

```json
{
  "workflow": "verify-changes",
  "root": "test-workspace",
  "path": "",
  "return_mode": "errors",
  "timeout_sec": 300,
  "run_ruff": true,
  "run_pytest": true,
  "include_doctor": false
}
```

三个内置工作流均支持 `full`、`summary`、`tail` 和 `errors`。`verify-changes` 的 `timeout_sec` 是每个固定验证命令的超时；`include_doctor=true` 时只识别固定路径 `scripts/windows/doctor.cmd` 或 `scripts/doctor.sh`。

`git-preflight` 同时返回：

- `safe_to_commit_staged`：已有暂存文件，且暂存内容没有冲突、whitespace 错误、敏感路径或运行产物；
- `ready_for_commit`：在上述条件之外，工作区还不存在未暂存和未跟踪文件。

### 可配置复合工作流

配置工作流是经过加载时完整预检、随后复用 Batch 调度器执行的命名 JSON 模板。默认目录为 `config/workflows`；该目录必须位于所有 `read-write` Root 之外，可以位于只读总览 Root 内。只有扩展名恰好为 `.json` 的 UTF-8 文件会加载，`.json.example` 可作为不会执行的示例。

调用前可查看当前目录状态：

```json
{
  "include_invalid": true,
  "limit": 50
}
```

`wb_list_workflows` 返回：

- `built_in`：三个代码内置工作流；
- `configured`：已经成功加载的配置工作流；默认包含名称、步骤数、输入数、工具数、风险级别、版本和 `definition_hash`；
- `invalid`：单个配置文件的有界错误；一个坏文件不会禁用其他有效工作流；
- `revision`：当前已加载目录状态的确定性摘要。

默认单类最多返回 50 项，可用 `limit=1..100` 调整；`counts` 表示匹配总数，`returned` 表示本次实际返回数，超限时 `truncated=true`。查看某一个配置工作流的完整输入 Schema、允许工具和输入引用时，必须同时提供名称过滤和详情开关：

```json
{
  "workflow": "project-summary",
  "include_details": true,
  "include_invalid": true
}
```

`include_details=true` 不允许用于未过滤的全目录列表，避免大量枚举值或默认值形成过大 MCP 响应。

定义示例：

```json
{
  "name": "project-summary",
  "description": "Collect project context and Git status.",
  "version": "1",
  "enabled": true,
  "inputs": {
    "root": {
      "type": "string",
      "required": true,
      "enum": ["test-workspace"],
      "max_length": 64
    },
    "path": {
      "type": "string",
      "default": "",
      "max_length": 500
    }
  },
  "allowed_tools": [
    "wb_project_context",
    "wb_git_status"
  ],
  "mode": "parallel",
  "stop_on_error": false,
  "return_mode": "summary",
  "operations": [
    {
      "id": "context",
      "tool": "wb_project_context",
      "arguments": {
        "root": {"$input": "root"},
        "path": {"$input": "path"},
        "return_mode": "summary"
      }
    },
    {
      "id": "git-status",
      "tool": "wb_git_status",
      "arguments": {
        "root": {"$input": "root"},
        "path": {"$input": "path"}
      }
    }
  ]
}
```

运行配置工作流只允许顶层字段 `workflow`、`inputs` 和可选 `return_mode`：

```json
{
  "workflow": "project-summary",
  "inputs": {
    "root": "test-workspace",
    "path": ""
  },
  "return_mode": "summary"
}
```

`$input` 必须是唯一字段的完整对象，不能进行字符串插值：

```json
{"$input": "root"}
```

不支持 `${root}`、模板函数、任意 JSONPath、条件表达式或代码。输入类型限于：

```text
string
integer
number
boolean
string_array
integer_array
number_array
boolean_array
```

标量输入可声明 `enum`；字符串可声明 `min_length/max_length`；数值可声明 `minimum/maximum`；数组可声明 `min_items/max_items`。每个输入必须 `required=true` 或提供类型正确的 `default`。未知输入、缺失必填输入、类型错误和超限值会在任何子工具执行前拒绝。

配置定义的安全边界：

- 名称只能使用小写字母、数字、点、下划线和连字符，不能覆盖内置名称；
- 必须显式声明非空 `allowed_tools`，每个普通步骤和补偿工具都必须属于该集合；
- 每个定义仍受 Batch 最多 20 个普通步骤与补偿定义总数限制；
- `depends_on`、`$ref`、`on_failure` 和 `compensation` 完全复用 Batch 的现有校验和执行语义；
- 异步 `wb_start_job` 禁止使用；`wb_batch`、`wb_run_workflow`、`wb_apply_changes`、等待/取消和实际存储清理等原本不允许嵌套 Batch 的工具也不能使用；
- 解析后的所有参数仍经过目标工具自己的 Schema、Root、路径、进程、Shell、超时和审计检查；
- 配置工作流不是事务；显式补偿仍是尽力而为的独立工具调用；
- 配置文件、输入数、输入字符数、占位符数、嵌套深度和数组长度都有固定上限；
- JSON 的重复对象键、`NaN`、`Infinity` 和 `-Infinity` 被拒绝；符号链接定义文件不加载。

配置目录在每次列出或运行前按文件名、修改时间和大小检查变化，因此新增、修改或删除 `.json` 定义通常不需要重启服务。修改主 TOML 中的 `[workflows]` 配置仍需要重启。若文件修改时间和大小都未变化，服务可能沿用现有定义；编辑工具应正常更新文件元数据。

配置工作流结果包含 `workflow_kind=configured`、`workflow_version`、`definition_hash`、`source_file`、底层 `batch_id`、步骤结果和统一任务 `task_id`。配置工作流请求 `tail` 时，首版应用 Batch 的 `summary` 输出，因为 Batch 本身没有独立的 tail 模式；结果会显式返回 `return_mode_applied=summary`。当 `full/errors` 因 Batch 输出上限降级时，也会透传 `truncated=true` 和实际应用的返回模式。

内置和配置工作流的子步骤都继续调用原有工具，因此不会绕过权限或审计，也不会为每个子步骤重复创建统一任务记录。配置工作流顶层审计只保存输入名称和数量，不重复保存完整输入值；实际子工具仍按原有脱敏和截断规则记录操作参数。`wb_run_workflow` 本身不允许嵌入 `wb_batch`。

## 项目上下文快照

- `wb_project_context`

`wb_project_context` 每次实时读取目标项目，不使用静默缓存。结果聚合 Root/项目路径、Git HEAD 与工作区状态、主要语言、构建系统、关键说明文档、两层目录结构和最近修改文件，并返回 `context_version`。该版本由 Git 状态、关键文档和扫描到的文件元数据共同生成；工作区发生变化时版本也会变化。

```json
{
  "root": "codex-overview",
  "path": "workspace-bridge",
  "return_mode": "summary",
  "preview_chars": 1000,
  "max_recent_files": 20,
  "max_structure_entries": 100
}
```

`summary` 和 `errors` 只返回文档元数据，并自动将结构限制到最多 50 项、最近文件限制到最多 10 项；`full` 返回文档头部预览，`tail` 返回文档尾部预览。单次扫描最多处理 10000 个文件，结果会明确标记扫描、结构或最近文件是否截断。首版的 `cache.enabled=false` 是有意设计，避免返回无法感知的陈旧项目上下文；后续缓存将以 `context_version` 的输入指纹为失效依据。该工具是只读工具，可放入顺序或并行 `wb_batch`。

## 文件操作

- `wb_list_directory`
- `wb_read_file`
- `wb_read_files`
- `wb_read_file_range`
- `wb_write_file`
- `wb_apply_patch`
- `wb_apply_changes`
- `wb_copy_path`
- `wb_move_path`
- `wb_delete_path`
- `wb_restore_deleted`


### 多文件事务写入

`wb_apply_changes` 可在同一 Root 内一次处理最多 20 个 `write` 或 `patch`。服务端先完成全部路径、权限、编码、补丁、文件大小和 `expected_sha256` 预检；只有所有变更均通过后才开始写入。事务结果不返回文件正文，只返回旧/新哈希、大小、是否实际变化以及快照路径。

```json
{
  "root": "test-workspace",
  "dry_run": false,
  "changes": [
    {
      "id": "config",
      "operation": "write",
      "path": "config/example.toml",
      "content": "enabled = true\n",
      "encoding": "utf-8",
      "expected_sha256": "..."
    },
    {
      "id": "source",
      "operation": "patch",
      "path": "src/main.py",
      "patch_content": "@@ -1 +1 @@\n-old\n+new\n",
      "expected_sha256": "..."
    }
  ]
}
```

`dry_run=true` 只返回预检结果，不创建文件、目录或快照。正式执行时，已存在且发生变化的文件会先复制到事务备份目录；任一后续写入失败时，已应用的文件会按逆序恢复，新建文件会删除，新建的空目录会尽量清理。若回滚本身失败，工具返回 `TRANSACTION_FAILED` 并在错误信息中列出回滚问题。事务总内容默认最多 100MB，同时仍受单文件写入上限约束。`wb_apply_changes` 不允许嵌入 `wb_batch`，避免把一个原子事务放入更大的非事务批处理中。

### 一次读取多个文件

`wb_read_files` 可在同一 Root 中一次读取最多 10 个文件。某个文件不存在或路径无效时，该文件返回 `failed`，其他文件仍继续读取；无效 Root 会拒绝整个请求。

```json
{
  "root": "test-workspace",
  "paths": ["README.md", "pyproject.toml", "src/main.py"],
  "max_chars_per_file": 10000,
  "max_total_chars": 30000
}
```

返回结果保持输入顺序，并为每个文件提供内容、编码、大小、SHA-256、修改时间和截断状态。服务端会根据文件数量公平分配总输出额度，实际单文件上限可能低于请求值。最大总输出不能超过配置中的 `max_stdout_chars`。

### 按行读取文件

`wb_read_file_range` 使用从 1 开始的包含式行号读取 UTF-8 文本，适合长源码、日志和配置文件。

```json
{
  "root": "test-workspace",
  "path": "src/main.py",
  "start_line": 120,
  "end_line": 180,
  "max_chars": 12000
}
```

结果包含总行数、请求范围、实际返回范围、`has_more`、`next_start_line` 和截断状态。工具保留原文件换行符。若单行本身超过 `max_chars`，会截断该行并设置 `partial_line=true`；这种情况下不会提供可直接续读的 `next_start_line`。

写入采用临时文件加原子替换。已有文件可在写入时提供 `expected_sha256`，防止基于旧内容覆盖新的修改。

## 紧凑输出模式

以下高输出工具支持统一的 `return_mode`：

- `wb_run_process`
- `wb_run_shell`
- `wb_search_text`
- `wb_inspect_project`
- `wb_project_context`
- `wb_git_diff`

为保持兼容性，默认值仍为 `full`：

- `full`：返回当前工具的完整主体内容，但仍受全局输出上限约束；
- `summary`：省略大段正文，只返回状态、数量、行数、字符数、最后一条有效输出等摘要；
- `tail`：仅返回输出尾部，适合编译、测试、日志和大型 Diff；
- `errors`：进程失败时返回 stdout/stderr 尾部；成功的只读工具只返回元数据。真正的工具调用失败仍通过外层 `errors` 数组返回。

```json
{
  "root": "test-workspace",
  "executable": "python",
  "args": ["-m", "pytest", "-q"],
  "return_mode": "tail",
  "tail_chars": 4000
}
```

进程、Shell 和 Git Diff 使用 `tail_chars`；文本搜索使用 `tail_results`；项目检查使用 `preview_chars`。所有限制都由服务端再次校验，不能超过配置允许的最大输出。

## 搜索和项目检查

- `wb_find_files`
- `wb_search_text`
- `wb_inspect_project`

文本搜索优先使用 ripgrep；未安装 ripgrep 时自动使用 Python 实现。`summary` 模式会按文件汇总匹配数量；`tail` 模式只返回最后若干条匹配。项目检查的 `summary` 模式只返回 README、CLAUDE.md 和 AGENTS.md 是否存在及字符数，`tail` 模式返回这些预览的尾部。

## 命令和任务

- `wb_run_process`
- `wb_run_shell`
- `wb_start_job`
- `wb_get_task`
- `wb_list_tasks`
- `wb_wait_task`
- `wb_cancel_task`
- `wb_get_job_status`
- `wb_wait_job`
- `wb_read_job_log`
- `wb_stop_job`

能用 `wb_run_process` 时优先使用参数数组，减少 Shell 解析和转义风险。耗时构建、测试或导出任务使用后台任务接口。进程结果始终提供退出码、耗时、超时状态、stdout/stderr 字符数与行数以及最后一条有效输出；选择紧凑模式时不需要先返回完整日志；正文足够大且被省略时会附带 `result_ref`。

原有 Job 工具继续保持兼容，且 Job 状态、等待和日志结果会包含对应 `task_id`。新调用优先使用 `wb_get_task`/`wb_wait_task` 形成统一客户端逻辑；只有需要 Job 专属日志返回模式时再使用 `wb_wait_job`。`wb_wait_job` 用一次有超时的等待替代连续调用 `wb_get_job_status`。等待期间使用条件变量，不占用额外后台任务执行槽位；MCP 服务会在线程中执行等待，不阻塞其他工具请求。

```json
{
  "job_id": "job_123456789abc",
  "timeout_sec": 120,
  "return_mode": "tail",
  "tail_chars": 4000
}
```

结果中的 `wait_timed_out=true` 表示本次等待时间已到，但任务仍处于 `queued` 或 `running`，任务不会因此被取消；`job_timed_out=true` 表示任务自身超过了 `wb_start_job` 设置的执行超时。`full` 返回现有完整日志结构，`tail` 返回有界日志尾部，`errors` 只在任务未成功时附带日志尾部，`summary` 不返回日志正文。`wb_wait_job` 不允许放入 `wb_batch`，避免批处理请求被长时间占用。

## Git 读取

- `wb_git_status`
- `wb_git_diff`
- `wb_git_log`

非 Git 工作区仍可正常使用其他工具。`wb_git_diff` 的摘要包含是否有变化、文件数、新增行、删除行、总字符数和总行数；`tail` 模式只返回 Diff 尾部。

## 压缩包

- `wb_create_archive`
- `wb_extract_archive`
- `wb_list_artifacts`

解压会检查路径穿越、文件数量和总大小限制。
