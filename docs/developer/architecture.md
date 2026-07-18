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
- `tool_help.py`：从公开 `TOOL_DEFINITIONS` 生成有界工具目录、参数摘要、调用模板和精确 JSON Schema 帮助，不维护第二份工具定义。
- `filenames.py`：把嵌套请求 ID 转换为有界、跨平台安全且带哈希防碰撞的文件名片段。
- `batch_references.py`：Batch 参数中的受限前序结果字段引用、字面量默认值、列表截取/字段选择以及大小和深度限制。
- `workflows.py`：固定内置项目工作流。
- `configured_workflows.py`：受控 JSON 工作流目录、热重载、类型化输入、`$input` 注入、工具白名单、定义哈希和 Batch 复用。
- `transactions.py`：多文件预检、事务写入和失败回滚。
- `results.py`：大型结果引用存储与分页读取。
- `storage.py`：Job、任务、结果、快照、回收站和日志的保留状态与按龄清理。
- `recovery.py`：快照/回收站稳定 ID、状态聚合、固定分页、内部存储边界、冲突检查、原子恢复、自动安全快照和精确清理。
- `tools/git_tools.py`：只读 Git 状态、差异和历史。
- `tools/archive.py`：安全创建和解压压缩包。
- `audit.py`：线程安全的本地 SQLite 审计写入、幂等索引初始化和缺失失败记录补写。
- `audit_history.py`：只读跨表事件查询、参数/命令脱敏、任务请求前缀关联、稳定分页和文件变更聚合。
- `cli.py`：安装后运行管理入口。


## 审计历史查询层

`AuditLogger` 继续负责写入现有 `requests`、`tool_calls`、`file_changes`、`deleted_items` 和 `artifacts` 表，不执行用户查询。`AuditHistoryTools` 使用独立 `PRAGMA query_only=ON` 连接，通过有界 `UNION ALL` 视图生成稳定 `event_type:id` 标识。

任务历史不新增数据库外键。顶层统一任务保存根 `request_id`，工作流和 Batch 子调用沿用 `根请求ID:...`；查询时使用转义后的前缀匹配，并从仍被保留的任务记录反向标注 `task_id`。这种设计保持旧数据库兼容，也意味着任务清理后关联标注会自然消失。

审计列表和文件历史采用 `limit/offset`，同时把首次查询时间固定为 `as_of/until`。客户端分页必须复用返回的 `until`。单次最多 200 条，最大 offset 为 10,000；大范围离线分析应直接使用受控本地数据库副本，而不是不断扩大 MCP 返回。

查询层不得返回请求正文、补丁、环境变量、配置工作流输入值或服务内部快照/回收站绝对路径。命令摘要只能返回经过二次尽力脱敏的有界文本和基于脱敏文本的指纹。所有查询工具继续写入自身请求与低风险工具调用，但当前列表会排除自己的 `request_id`，避免自引用结果。

服务器异常处理通过 `log_tool_failure_if_absent()` 补记未被工具层记录的失败调用；若工具已经记录相同请求和工具名，则不重复插入。文件变更写入现在覆盖复制、移动源/目标、删除、恢复和解压目录级记录。删除同时保留 `deleted_items` 恢复元数据，文件历史查询只对同请求的新双记录去重。

## 快照与回收站恢复层

`RecoveryManager` 不直接扫描任意工作区路径来推断恢复条目，而是从 `file_changes` 与 `deleted_items` 的稳定主键生成 `snapshot:<id>` 和 `trash:<id>`。实际内部文件是否存在、是否处于专用状态目录以及是否为符号链接在每次列表、详情、恢复和清理时重新验证。公开结果不返回内部绝对路径。

`AuditLogger` 初始化时通过 `PRAGMA table_info` 对旧数据库幂等补充快照清理、回收站恢复和回收站清理状态列。保留策略和精确清理只更新状态，不删除原始审计行；这使历史事件、恢复状态和物理存储生命周期分离。旧 `wb_restore_deleted` 继续按原始绝对路径查找最新 active 记录，但最终仍落到具体 `deleted_items.id` 并标记 restored。

快照恢复先校验目标 Root 写权限和内部 snapshot 边界。目标存在时要求调用方回传当前 SHA-256，并在覆盖前创建一份新的写前快照；目标恢复使用同目录临时文件、同步和原子替换。审计完成失败时，目标文件、临时 file_change 和安全快照会尽力回滚。源快照不会被消费。

回收站恢复把条目移动回记录的 Root/相对路径，目标冲突直接拒绝。数据库 restored 状态、文件变更审计和工具审计在移动后写入；后续失败会尽力撤销状态并把文件移回内部 trash。目录条目和普通文件均支持。

精确清理先解析全部 ID，再逐条删除内部存储并标记 cleaned。它只接受通过专用 snapshot/trash 边界验证的 active 路径；missing 条目只更新历史状态。该操作不可逆且逐条尽力执行，因此禁止进入 Batch，并作为持久化 maintenance 任务记录预览/执行状态和 counts。列表读取最多扫描 20,000 条恢复记录，达到上限时显式标记匹配数为下界。所有状态文件名对“请求 ID＋时间＋原文件名”的整体调用 `safe_filename_component()`，避免只限制请求 ID 后仍因长 basename 超出 Windows 文件名限制。

## 统一任务层

`WorkspaceBridgeServer.dispatch()` 仅为顶层的耗时或复合工具创建任务记录。工作流和 Batch 的子调用通过带冒号的派生 `request_id` 继续走原工具验证和审计，但不会产生嵌套任务历史。

`BatchExecutor` 在执行前完成全部节点 ID、工具白名单、`depends_on` 引用和循环依赖校验。顺序模式一次执行一个就绪节点；并行模式只并发同一拓扑层中的只读节点。依赖失败不会调用下游工具，而是生成带直接阻塞来源的 `blocked` 结果。

`BatchReferenceResolver` 在图校验后递归预检每个操作参数中的 `$ref` 描述符。引用源必须是直接依赖，路径只能从源统一响应的 `result` 开始。节点就绪后、原工具分发前才解析引用，并把深拷贝后的普通 JSON 值传入原工具；解析错误被包装成子操作级 `BATCH_REFERENCE_ERROR`，不会跳过目标工具原有权限边界。

`ConfiguredWorkflowManager` 只从主配置解析出的专用目录加载普通 `.json` 文件，不自动把定义目录注册为专用工作区 Root，并拒绝该目录位于任何可写 Root 内。加载时先验证文件类型、大小、JSON 有限数值、名称冲突、输入 Schema、显式 `allowed_tools`、`$input` 占位符和完整 Batch 图；有效定义以不可变副本替换当前注册表，坏文件仅进入错误清单。运行时验证输入并深拷贝替换 `$input`，再调用同一个 `BatchExecutor`；子工具继续走 `WorkspaceBridgeServer.dispatch()`，因此保留原有权限和审计。目录签名未变化时不重新解析，变化时在下一次列出或运行前原子重载。

失败处理在顺序节点返回后立即执行。`inherit` 根据顶层 `stop_on_error` 解析为 stop/continue；显式 `compensate` 在同一请求线程中调用一个经过完整分发链的同步工具，并把结果嵌套回原失败节点。补偿定义与普通操作共同占用 20 个执行步骤上限。补偿失败强制停止后续未执行节点；成功后由 `after` 决定继续或停止。并行模式不接受 stop/compensate，以避免对同层已经启动的节点产生虚假取消承诺。

同步工具开始时写入 `running`，返回后根据工具语义归一化为统一状态；后台 Job 开始时写入 `queued`，并通过 `source_id=job_id` 与 `JobManager` 双向关联。任务记录使用独立 JSON 原子替换持久化，服务启动时加载历史并与现有 Job 状态对账。

任务查询、任务列表和状态存储扫描都会先将 Job 类型任务与 `JobManager` 的当前持久化状态同步，因此 Job 即使在没有显式等待调用的情况下结束，也不会长期留下陈旧的 `queued/running` 任务记录。

任务查询不返回服务端文件路径。摘要经过深度、字段数量和字符串长度限制；完整 stdout/stderr、搜索结果和 Diff 仍通过 `result_ref` 读取。

## 明确排除

代码库不包含 Agent Adapter、Worker Gateway、设备注册、远端任务协议和公网文件令牌服务。未来扩展不得直接耦合进核心工具；应通过独立包或明确的可选接口实现。
