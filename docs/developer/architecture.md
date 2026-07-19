# 架构

```text
ChatGPT / MCP client
        │
Secure MCP Tunnel（可选）
        │
127.0.0.1:27677/mcp
        │
WorkspaceBridge MCP server
        ├─ 配置与 Root 权限
        ├─ 文件、搜索、Git 和压缩工具
        ├─ 进程、Job 和统一任务
        ├─ Batch、工作流和多文件事务
        ├─ 快照、回收站和结果存储
        └─ SQLite 审计与历史查询
                 │
          已配置的本地工作区
```

## 主要模块

### 服务与配置

- `server.py`：公开工具注册、统一响应、MCP 分发、Streamable HTTP、健康与就绪检查。
- `config.py`：TOML 模型、相对路径解析、Root 和运行目录初始化。
- `cli.py`：安装后的前台/后台运行、状态、健康、日志和诊断入口。

### 权限与基础工具

- `security/guards.py`：Root 解析、路径边界、读写权限、哈希和文件元数据。
- `tools/files.py`：文件读写、Patch、复制、移动、删除和旧版恢复接口。
- `tools/search.py`：文件查找、文本搜索和项目检查。
- `tools/process.py`：参数化进程、Shell、超时和进程树清理。
- `tools/git_tools.py`：只读 Git 状态、Diff 和历史。
- `tools/archive.py`：压缩包创建与安全解压。

### 编排与任务

- `jobs.py`、`tasks.py`：后台 Job 和统一持久化任务。
- `batch.py`、`batch_references.py`：有界 Batch、依赖调度和前序结果引用。
- `workflows.py`、`configured_workflows.py`：内置和配置工作流。
- `transactions.py`：多文件预检、写入和失败回滚。
- `project_context.py`：紧凑项目上下文。
- `tool_help.py`：从公开工具定义生成运行时帮助。

### 状态、恢复与审计

- `results.py`：大型结果引用和范围读取。
- `storage.py`：任务、结果、快照、回收站和日志的保留状态。
- `recovery.py`：恢复条目、预览、恢复和精确清理。
- `audit.py`：SQLite 审计写入和兼容初始化。
- `audit_history.py`：只读事件、任务和文件历史查询。

## 数据流

1. MCP 请求进入 `WorkspaceBridgeServer.dispatch()`。
2. 服务端解析工具定义并执行参数校验。
3. 工具根据所选 Root 应用路径、权限、进程和 Shell 策略。
4. 写操作按配置创建快照或回收站条目。
5. 工具返回统一响应；大型输出可保存为不透明 `result_ref`。
6. 请求、工具结果和文件变更写入本地审计记录。

Batch 和工作流只负责组合现有工具，不绕过上述链路。

## 权限边界

- 每次工作区操作必须选择已配置 Root。
- 只读 Root 禁止写入类操作。
- 进程与 Shell 分别受全局和 Root 级开关控制。
- 配置工作流只能缩小可用工具范围，不能扩大 Root 或执行权限。
- 结果、快照和回收站使用服务内部目录，不作为工作区 Root 暴露。
- 历史查询不能根据旧路径绕过当前权限执行写入或恢复。

## 状态存储

默认状态位于 `data/`：

- SQLite 审计数据库
- 日志和 PID
- 后台 Job 与统一任务
- 大型结果
- 写前快照和回收站
- 生成产物

这些目录被 Git 忽略。公开接口返回相对工作区路径、稳定 ID 或不透明引用，不公开内部状态绝对路径。

## 实现细节

- [审计与历史查询](internals/audit.md)
- [恢复与状态生命周期](internals/recovery.md)
- [统一任务与 Job](internals/tasks.md)
- [Batch 与结果引用](internals/batch.md)
- [工作流加载与执行](internals/workflows.md)

## 当前核心包范围

Agent、Worker 和公网文件服务不属于当前核心包；相关扩展应通过独立组件或可选接口实现。
