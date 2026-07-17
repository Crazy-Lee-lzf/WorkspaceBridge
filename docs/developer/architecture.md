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
- `jobs.py`：后台任务状态与日志持久化。
- `tools/git_tools.py`：只读 Git 状态、差异和历史。
- `tools/archive.py`：安全创建和解压压缩包。
- `audit.py`：本地 SQLite 审计。
- `cli.py`：安装后运行管理入口。

## 明确排除

代码库不包含 Agent Adapter、Worker Gateway、设备注册、远端任务协议和公网文件令牌服务。未来扩展不得直接耦合进核心工具；应通过独立包或明确的可选接口实现。
