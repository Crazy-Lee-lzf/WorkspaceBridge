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
  "result": {},
  "warnings": [],
  "errors": []
}
```

失败时 `ok` 为 `false`，并在 `errors` 中返回稳定错误码和消息。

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

## 后台任务

任务状态为：`queued`、`running`、`succeeded`、`failed`、`cancelled`、`timed_out` 或 `interrupted`。服务重启时遗留的运行任务记录为 `interrupted`。
