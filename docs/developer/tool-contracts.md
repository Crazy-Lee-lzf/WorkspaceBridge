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
