# 安装与首次启动

## 依赖

- Windows 10/11
- Python 3.11+
- 可选：Git

## 安装

打开 CMD：

```bat
cd /d E:\codex\workspace-bridge
scripts\windows\install.cmd
```

安装脚本会：

- 检查 Python 版本
- 创建 `.venv`
- 安装 WorkspaceBridge 和开发/测试依赖
- 运行环境诊断

如果已有 `.venv` 使用 Python 3.10 或更旧版本，安装脚本会重建该虚拟环境。项目源码、配置和运行数据不会因此删除。

## 首次配置

编辑：

```text
config\workspace-bridge.toml
```

至少检查 `[[roots]]` 中的 `path`。默认示例为：

```toml
[[roots]]
name = "workspace"
path = 'E:\codex'
permission = "read-write"
allow_process = true
allow_shell = true
```

## 验证并启动

```bat
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd
```

看到 `healthy: true` 或 `WorkspaceBridge is healthy` 表示本地 MCP 服务已经就绪。
