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
