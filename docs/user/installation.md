# 安装与首次启动

## 依赖

- Windows 10/11
- Python 3.11+
- 可选：Git

## 安装

打开 CMD：

```bat
cd /d C:\Tools\WorkspaceBridge
scripts\windows\install.cmd
```

安装脚本会：

- 检查 Python 版本
- 创建 `.venv`
- 安装 WorkspaceBridge 运行依赖
- 若本地配置不存在，从安全示例复制 `config/workspace-bridge.toml`
- 运行环境诊断

如果已有 `.venv` 使用 Python 3.10 或更旧版本，安装脚本会重建该虚拟环境。项目源码、配置和运行数据不会因此删除。 新建虚拟环境前，脚本会实际验证候选解释器能否创建 venv 并运行 pip；自动检测失败时可先设置 `WORKSPACEBRIDGE_PYTHON=C:\Path\To\python.exe`。该路径必须指向基础 Python，不能指向另一个项目的虚拟环境。

## 首次配置

正式安装不会覆盖已有本地配置。首次安装生成：

```text
config\workspace-bridge.toml
```

它来源于公开的 `config\workspace-bridge.example.toml`，默认只读开放源码目录，并关闭进程和 Shell。需要开发依赖时使用 `scripts\windows\install-dev.cmd`。增加实际工作区时建议先保持只读：

```toml
[[roots]]
name = "projects"
path = 'D:\Projects'
permission = "read-only"
allow_process = false
allow_shell = false
```

## 验证并启动

```bat
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd
```

看到 `healthy: true` 或 `WorkspaceBridge is healthy` 表示本地 MCP 服务已经就绪。
