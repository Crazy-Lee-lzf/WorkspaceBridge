# MCP 工具契约

## 命名

所有公开工具使用 `wb_` 前缀。删除或重命名工具属于不兼容变更。

## 统一响应

工具文本内容为 JSON：

```json
{
  "ok": true,
  "operation": "wb_read_file",
  "request_id": "req_...",
  "duration_ms": 12,
  "task_id": "task_...",
  "result": {},
  "warnings": [],
  "errors": []
}
```

失败时 `ok` 为 `false`，并在 `errors` 中返回稳定错误码和消息。`task_id` 仅由受统一任务模型跟踪的顶层工具返回；未跟踪工具不会添加该字段。受跟踪工具的成功结果对象也携带相同 `task_id`。

## 工具帮助与发现契约

MCP 协议的 `tools/list` 是客户端自动发现工具的权威入口；`wb_get_tool_help` 是可调用的只读辅助接口，不替代协议发现，也不得维护一套与 `TOOL_DEFINITIONS` 分离的手工 Schema。

无精确 `tool` 时只返回有界紧凑目录，可按名称、分类和说明执行大小写不敏感搜索；精确 `tool` 查询才返回参数摘要、最小参数模板、默认参数、调用模板和原始 `input_schema`。`tool` 与 `query` 互斥，目录最多返回 100 项。

调用模板只用于展示结构，不代表越过目标工具的 Schema、Root、权限、路径、审计或危险操作检查。Help 工具不得读取工作区内容或执行任何被查询工具，可作为只读节点放入并行 Batch。

## 审计查询契约

审计查询使用固定事件类型 `request`、`tool_call`、`file_change`、`deleted_item` 和 `artifact`，事件 ID 必须为 `event_type:numeric_id`。列表接口必须有界：`limit<=200`、`offset<=10000`、筛选数组最多 50 项。首次列表必须返回固定 `as_of`，下一页必须复用相同 `until`，不得把当前查询自己的请求混入本页。达到最大 offset 且仍有更多记录时必须返回 `pagination_limit_reached=true`，不得生成超限下一页参数；时间戳必须是有限、非负且不超过 UTC 年 9999 的数值。

`task_id` 与 `request_id` 筛选互斥。任务关联只能使用统一任务记录中的根请求 ID 及其带冒号子请求前缀，禁止模糊子串匹配。任务记录被清理后不得伪造历史任务关联。

请求详情禁止返回原始文件正文、补丁、环境变量、Shell/Job 命令参数或配置工作流输入值；内部快照、回收站和产物绝对路径也不得公开。命令摘要只可在精确事件详情中返回，并必须再次进行尽力脱敏；指纹必须基于脱敏后文本，不能对含潜在秘密的原始命令生成公开校验值。

失败调用补写必须先检查同一 `request_id + tool_name` 是否已有工具层记录，避免重复事件。文件历史可聚合 `file_changes` 和旧 `deleted_items`，但同一次新版本删除的双记录必须在文件变更列表中去重，同时保留原始 `deleted_item` 审计事件供精确回收站管理。

审计查询工具全部是只读、低风险工具，可以进入并行 Batch；它们不能读取 SQLite 之外的工作区内容，也不能借历史路径绕过当前 Root 权限执行恢复、读取或写入。

## 快照与回收站恢复契约

恢复条目 ID 只能是 `snapshot:<file_changes.id>` 或 `trash:<deleted_items.id>`。公共状态固定为 `active`、`missing`、`restored` 和 `cleaned`。列表默认只返回 active/missing，必须有界分页并返回固定 `as_of/until`；最大 `limit=200`、`offset=10000`、筛选数组 50 项、内部扫描 20,000 条。扫描截断时必须标记 `scan_truncated=true` 和 `matched_is_lower_bound=true`。

任何公共响应都不得返回 `snapshot_path`、`trash_path` 或服务状态目录绝对路径。内部路径必须规范化后重新验证位于专用 snapshots/trash 目录；拒绝符号链接、目录根本身、跨卷路径以及把 snapshots 子树作为 trash 条目。历史记录中的 Root/相对路径只能通过当前 `PathGuard` 和写权限后用于恢复。

`wb_restore_snapshot` 与 `wb_restore_trash_item` 必须默认 `dry_run=true`。已有快照目标在正式覆盖前必须提供与当前文件完全匹配的 `expected_current_sha256`；覆盖前必须生成可查询的新安全快照，写入使用同目录临时文件和原子替换。源快照不得因恢复成功而自动消费。回收站目标存在时必须拒绝，禁止覆盖；文件与目录均可恢复。

`wb_cleanup_recovery_items` 必须显式选择 1 至 100 个唯一 ID，先完整预检再处理，默认 dry-run，并禁止进入 Batch。它只能删除内部状态文件，不能根据历史 Root/路径删除工作区当前内容。missing 条目可标记 cleaned；restored/cleaned 条目必须跳过。实际清理逐条尽力执行，部分失败返回 `partial`。

恢复和清理状态必须保留在原 SQLite 历史行中，不得为方便列表而删除 `file_changes` 或 `deleted_items`。保留策略清理也必须写入清理时间和请求 ID；审计事件应公开 `snapshot_status/recovery_status` 而不公开内部路径。旧 `wb_restore_deleted` 保持兼容，但必须同步标记选中的 trash ID restored。状态文件名必须限制整个派生组件，而不是只限制 request ID。

列表和详情是只读、并行 Batch 安全工具。恢复属于高风险同步写工具，只允许顺序 Batch/显式配置工作流；精确清理和按龄存储清理都不得嵌套 Batch。精确清理必须创建 maintenance 统一任务，dry-run 使用 previewed 阶段，正式执行保留 counts。稳定 ID 不存在返回 `RECOVERY_ITEM_NOT_FOUND`；目标 SHA-256 冲突返回 `FILE_CONFLICT`。

## 路径

- MCP 输入路径相对于指定 `root`。
- 根目录名称来自配置中的 `[[roots]]`。
- 工具不得访问根目录外的路径。
- 符号链接和规范化路径必须重新验证边界。

## 写入

- 写入必须使用原子替换。
- 配置启用时，覆盖前保存快照。
- `expected_sha256` 用于乐观并发控制。
- 删除默认移动到可恢复回收站。

## 进程

- 优先使用 `wb_run_process` 的显式参数数组。
- 超时必须终止完整进程树。
- 环境变量白名单保留 Windows 进程启动所需变量。
- 带密码、令牌和私钥语义的自定义环境变量不得透传。

## 统一任务

统一任务状态为：`queued`、`running`、`succeeded`、`partial`、`failed`、`cancelled`、`timed_out` 或 `interrupted`。任务记录必须包含稳定 `task_id`、任务类型、原工具名、状态、阶段、时间、进度、受限摘要和可选 `result_ref`。

仅顶层的显式进程、Shell、后台 Job、工作流、Batch、多文件事务和存储清理创建任务记录。工作流/Batch 子工具调用不得重复创建任务。任务摘要不得保存环境变量、完整命令参数、文件正文或其他大结果。

已完成任务跨服务重启持久化。服务重启时遗留的非 Job 活动任务标记为 `interrupted`；Job 类型任务必须优先与 `JobManager` 的持久化状态对账。现有 Job 接口保留，且返回对应统一 `task_id`。
保留 Job 时必须同时保留其关联任务记录；只有 Job 同时进入清理计划后，关联任务记录才可删除。

`wb_get_task` 和 `wb_list_tasks` 是可并行 Batch 的只读工具。`wb_wait_task` 使用条件变量或底层 Job 等待，不得占用 Job 执行槽；`wb_cancel_task` 首版只允许取消底层明确支持终止的 Job，禁止假装取消已经同步执行且没有取消句柄的工作流、Batch 或事务。

## Batch 依赖契约

`wb_batch.operations[].depends_on` 是受限的同批次节点 ID 数组，不是表达式语言。服务端必须在执行任何节点前拒绝未知引用、自依赖、重复依赖和循环依赖。依赖可前向引用，但节点只可在所有直接依赖的工具响应均 `ok=true` 后运行。

依赖失败传播使用 `blocked`，并返回直接 `blocked_by` 与对应 `dependency_statuses`；`stop_on_error` 引起的无关节点停止继续使用 `skipped`。两者不得混为同一状态。并行模式只能调度原有只读白名单工具，并且只能并发当前拓扑层中已经就绪的节点。结果数组必须保持输入顺序，不能按实际完成顺序重排。

未声明依赖或引用的现有请求必须保持原顺序/并行行为，且没有阻塞节点时不得强制新增非必要的 `blocked=0` 计数字段。

## Batch 前序结果引用契约

引用描述符是包含 `$ref` 和 `path` 的专用对象，可选字段仅限 `select`、`take` 和字面量 `default`。`$ref` 必须指向当前节点的直接 `depends_on`；禁止隐式增加依赖、引用任意历史任务或跨 Batch 读取结果。`path` 首段必须是 `result`，路径段只能是受限对象键或非负数组下标。

预检阶段必须拒绝未知描述符字段、非法路径、未直接依赖的源、嵌套引用默认值、超过 20 个引用、超过深度或 `take` 范围的请求。运行阶段必须深拷贝源值；`take` 在 `select` 前执行，数组不得超过 100 项。单引用值和最终参数必须分别受 50000 与 100000 字符序列化上限约束。不得实现任意 JSONPath、模板字符串、过滤器、算术、函数调用或代码执行。

源节点成功但字段缺失、类型不匹配或大小超限时，目标节点不得调用原工具，而应返回稳定子操作错误 `BATCH_REFERENCE_ERROR`；其下游按依赖规则阻塞。预检错误仍使用顶层 `INVALID_PARAMS`。引用解析后的参数必须重新进入原工具分发路径，不能绕过 Schema、Root、权限、路径、超时或审计。

Batch 顶层公开 `has_references` 和 `references_resolved`；操作级公开 `references_declared` 和 `references_resolved`，但不得在这些元数据中回显解析值或完整参数。
## Batch 失败策略与补偿契约

`operations[].on_failure` 只允许 `inherit`、`continue`、`stop` 或 `compensate`。`inherit` 必须严格保持旧版顶层 `stop_on_error` 语义；显式 continue/stop 可以覆盖顶层默认。并行模式只允许 inherit/continue，因为同一拓扑层节点可能已经并发启动，服务端不得声称能够撤销或阻止它们。

`on_failure=compensate` 必须提供唯一的嵌套 `compensation` 对象，字段只允许 `tool`、`arguments` 和 `after`。补偿仅在父操作实际失败后执行；父操作成功、blocked 或 skipped 时不得执行。补偿工具必须来自 Batch 允许工具集合并同步完成，`wb_start_job` 不得作为补偿。补偿参数引用沿用 D-024，且引用源必须属于父操作的直接依赖。

补偿调用必须继续经过原工具统一分发、Schema、Root、路径、权限、超时和审计链。补偿成功不得把父操作状态改为 succeeded；父操作保持 failed，并返回 `compensated=true` 与嵌套补偿结果。补偿失败必须强制停止后续尚未执行的无关节点。补偿成功时，`after=continue|stop` 决定后续行为，默认 stop。

普通操作和静态补偿定义共同受 20 个执行步骤上限约束。顶层主 `counts` 不计补偿，以保持兼容；实际触发的补偿另用 `compensations.attempted/succeeded/failed` 汇总。补偿是非事务、尽力而为的显式动作，不能自动推导逆操作，也不能撤销此前已经完成的无关拓扑层。

## 可配置工作流契约

配置工作流必须来自主配置指定的专用本地目录，并使用 UTF-8 JSON 普通文件。服务不得自动把该目录注册为专用用户 Root，不得允许它位于任何 `read-write` Root 内，也不得跟随定义文件符号链接。每个文件必须独立校验；一个无效文件不得阻止有效同伴或服务启动。重复名称和内置工作流名称冲突必须使相关配置定义不可运行，并通过 `wb_list_workflows` 报告。

定义必须显式声明 `allowed_tools`。普通步骤和补偿实际使用的每个工具都必须同时属于当前 Batch 可用工具集合和定义白名单。异步 Job、嵌套 Batch、嵌套工作流、文件事务、等待/取消和实际存储清理不得通过配置工作流重新开放。配置层只缩小权限，不能扩大 `TOOL_NAMES`、Root、读写、进程、Shell、Git 或路径权限。

输入占位符只能是结构完全等于 `{"$input":"name"}` 的对象。禁止字符串插值、环境变量读取、模板函数、任意 JSONPath、算术、条件和代码。输入必须由有限类型 Schema 声明，并在执行任何步骤前校验未知字段、必填/default、类型、枚举和有界长度。占位值必须深拷贝；任务摘要不得记录完整输入值，顶层工作流请求审计只记录输入名称和数量，子工具继续使用现有脱敏与截断审计。

加载器必须复用 `BatchExecutor` 的静态定义校验，确保依赖、引用、失败策略、补偿、并行安全和 20 步上限与临时 Batch 完全一致。配置工作流运行结果必须携带稳定的 `workflow_id`、配置名称、版本、定义哈希、底层 `batch_id` 和 `workflow_kind=configured`；统一任务仍以 `workflow_id` 作为 `source_id`。定义变更只影响后续运行，已经开始的运行使用加载时的深拷贝快照。

`wb_list_workflows` 是只读并行安全工具。默认目录列表必须使用紧凑元数据、数量上限和显式截断标记；完整输入 Schema 与工具白名单只允许在名称过滤到单个工作流后展开。它可以公开定义名称、描述、版本、哈希、风险级别和有界错误，但不得回显调用输入、子工具完整参数或本地定义文件正文。配置工作流目录热重载不得承诺文件系统事件级实时性；当前契约以调用前签名检查为准。
