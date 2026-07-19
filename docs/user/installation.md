# 安装与首次启动

## 依赖

- Windows 10/11
- Python 3.11+
- 可选：Git

## 正式安装

```bat
cd /d C:\Tools\WorkspaceBridge
scripts\windows\install.cmd
```

安装脚本会检查 Python、创建 `.venv`、安装运行依赖，并在本地配置不存在时从安全模板创建 `config\workspace-bridge.toml`。已有配置不会被覆盖。

如需指定基础 Python：

```bat
set "WORKSPACEBRIDGE_PYTHON=C:\Path\To\python.exe"
scripts\windows\install.cmd
```

开发者应使用：

```bat
scripts\windows\install-dev.cmd
```

## 首次配置

默认配置只读开放示例目录，并关闭进程和 Shell。增加实际工作区时建议先使用只读权限：

```toml
[[roots]]
name = "projects"
path = 'D:\Projects'
permission = "read-only"
allow_process = false
allow_shell = false
```

详细配置见 [配置说明](configuration.md)。

## 验证并启动

```bat
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd
scripts\windows\health.cmd
```

`health.cmd` 的三项检查均为 `OK` 时，本地 MCP 服务已经就绪。

## 可选：登录自启

```bat
scripts\windows\startup-install.cmd
scripts\windows\startup-status.cmd
```

该计划任务仅为当前 Windows 用户注册，登录后延迟启动 WorkspaceBridge。Tunnel Client 的凭据和生命周期应单独管理。
