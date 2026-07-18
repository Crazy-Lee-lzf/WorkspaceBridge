# 架构

```text
ChatGPT custom MCP app
        │
Secure MCP Tunnel
        │
127.0.0.1:27677/mcp
        │
WorkspaceBridge MCP server
        ├─ path guard
        ├─ file/search tools
        ├─ process/job tools
        ├─ unified persistent task registry
        ├─ optional Git readers
        ├─ archive tools
        └─ SQLite audit log
                │
        configured workspace roots
```

## 模块

- `server.py`：MCP 工具注册、统一响应、Streamable HTTP 和健康检查。
- `config.py`：TOML 配置模型、路径解析、运行目录初始化。
- `security/guards.py`：工作区根限制、路径解析、哈希和文件元数据。
- `tools/files.py`：原子写入、补丁、复制、移动、删除和恢复。
- `tools/search.py`：跨平台文件查找、ripgrep/Python 文本搜索、项目概览。
- `tools/process.py`：显式进程和 Shell 执行、超时、Windows 进程树清理。
- `jobs.py`：后台 Job 状态与日志持久化。
- `tasks.py`：统一任务状态、持久化、Job 适配、等待、筛选和受支持取消。
- `batch.py`：服务端顺序/只读并行批处理，负责受限依赖图校验、拓扑层调度、前序结果解析、节点级失败策略、同步补偿和输出压缩。
- `filenames.py`：把嵌套请求 ID 转换为有界、跨平台安全且带哈希防碰撞的文件名片段。
- `batch_references.py`：Batch 参数中的受限前序结果字段引用、字面量默认值、列表截取/字段选择以及大小和深度限制。
- `workflows.py`：固定内置项目工作流。
- `transactions.py`：多文件预检、事务写入和失败回滚。
- `results.py`：大型结果引用存储与分页读取。
- `storage.py`：Job、任务、结果、快照、回收站和日志的保留状态与清理。
- `tools/git_tools.py`：只读 Git 状态、差异和历史。
- `tools/archive.py`：安全创建和解压压缩包。
- `audit.py`：本地 SQLite 审计。
- `cli.py`：安装后运行管理入口。


## 统一任务层

`WorkspaceBridgeServer.dispatch()` 仅为顶层的耗时或复合工具创建任务记录。工作流和 Batch 的子调用通过带冒号的派生 `request_id` 继续走原工具验证和审计，但不会产生嵌套任务历史。

`BatchExecutor` 在执行前完成全部节点 ID、工具白名单、`depends_on` 引用和循环依赖校验。顺序模式一次执行一个就绪节点；并行模式只并发同一拓扑层中的只读节点。依赖失败不会调用下游工具，而是生成带直接阻塞来源的 `blocked` 结果。

`BatchReferenceResolver` 在图校验后递归预检每个操作参数中的 `$ref` 描述符。引用源必须是直接依赖，路径只能从源统一响应的 `result` 开始。节点就绪后、原工具分发前才解析引用，并把深拷贝后的普通 JSON 值传入原工具；解析错误被包装成子操作级 `BATCH_REFERENCE_ERROR`，不会跳过目标工具原有权限边界。

失败处理在顺序节点返回后立即执行。`inherit` 根据顶层 `stop_on_error` 解析为 stop/continue；显式 `compensate` 在同一请求线程中调用一个经过完整分发链的同步工具，并把结果嵌套回原失败节点。补偿定义与普通操作共同占用 20 个执行步骤上限。补偿失败强制停止后续未执行节点；成功后由 `after` 决定继续或停止。并行模式不接受 stop/compensate，以避免对同层已经启动的节点产生虚假取消承诺。

同步工具开始时写入 `running`，返回后根据工具语义归一化为统一状态；后台 Job 开始时写入 `queued`，并通过 `source_id=job_id` 与 `JobManager` 双向关联。任务记录使用独立 JSON 原子替换持久化，服务启动时加载历史并与现有 Job 状态对账。

任务查询、任务列表和状态存储扫描都会先将 Job 类型任务与 `JobManager` 的当前持久化状态同步，因此 Job 即使在没有显式等待调用的情况下结束，也不会长期留下陈旧的 `queued/running` 任务记录。

任务查询不返回服务端文件路径。摘要经过深度、字段数量和字符串长度限制；完整 stdout/stderr、搜索结果和 Diff 仍通过 `result_ref` 读取。

## 明确排除

代码库不包含 Agent Adapter、Worker Gateway、设备注册、远端任务协议和公网文件令牌服务。未来扩展不得直接耦合进核心工具；应通过独立包或明确的可选接口实现。
