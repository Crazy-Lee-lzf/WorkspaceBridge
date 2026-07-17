# 工具与常见用途

WorkspaceBridge 当前公开 29 个 `wb_*` 工具。

## 系统检查

- `wb_get_capabilities`
- `wb_get_system_info`
- `wb_get_disk_usage`
- `wb_list_processes`
- `wb_list_ports`

## 批处理

- `wb_batch`

`wb_batch` 在一次 MCP 请求中执行最多 20 个现有工具。每个子操作仍独立执行原工具的参数校验、Root 权限检查、超时和审计，不会获得额外权限。

```json
{
  "mode": "sequential",
  "stop_on_error": true,
  "return_mode": "summary",
  "operations": [
    {
      "id": "status",
      "tool": "wb_git_status",
      "arguments": {"root": "test-workspace", "path": ""}
    }
  ]
}
```

顺序模式支持失败后停止；并行模式要求 `stop_on_error=false`，首版只允许无副作用的只读工具。禁止嵌套 `wb_batch`。`return_mode` 可选 `summary`、`errors` 或 `full`。可运行 `python benchmarks/benchmark_batch.py` 测量本机直接调用与批处理的差异。

## 文件操作

- `wb_list_directory`
- `wb_read_file`
- `wb_write_file`
- `wb_apply_patch`
- `wb_copy_path`
- `wb_move_path`
- `wb_delete_path`
- `wb_restore_deleted`

写入采用临时文件加原子替换。已有文件可在写入时提供 `expected_sha256`，防止基于旧内容覆盖新的修改。

## 搜索和项目检查

- `wb_find_files`
- `wb_search_text`
- `wb_inspect_project`

文本搜索优先使用 ripgrep；未安装 ripgrep 时自动使用 Python 实现。

## 命令和任务

- `wb_run_process`
- `wb_run_shell`
- `wb_start_job`
- `wb_get_job_status`
- `wb_read_job_log`
- `wb_stop_job`

能用 `wb_run_process` 时优先使用参数数组，减少 Shell 解析和转义风险。耗时构建、测试或导出任务使用后台任务接口。

## Git 读取

- `wb_git_status`
- `wb_git_diff`
- `wb_git_log`

非 Git 工作区仍可正常使用其他工具。

## 压缩包

- `wb_create_archive`
- `wb_extract_archive`
- `wb_list_artifacts`

解压会检查路径穿越、文件数量和总大小限制。
