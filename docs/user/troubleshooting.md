# 故障排查

## Python 版本过旧

运行：

```bat
python --version
```

需要 Python 3.11+。重新运行 `install.cmd` 时，脚本会重建版本过旧的 `.venv`。

## 端口被占用

```bat
scripts\windows\doctor.cmd
```

修改 `config/workspace-bridge.toml` 中的端口后，需要同步修改 Tunnel 目标地址。

## 状态显示进程存在但不健康

```bat
scripts\windows\logs.cmd --lines 300
scripts\windows\restart.cmd
```

重点检查配置语法、工作区路径、依赖加载和端口错误。

## 找不到文件或目录

工具路径必须相对于选定的工作区根目录，并且不能使用 `..` 越过根目录。确认调用选择了正确的 `root` 名称。

## Shell 命令被拒绝

WorkspaceBridge 会拒绝磁盘格式化、系统关机、启动配置修改、系统根目录递归删除等高风险命令。优先改用范围明确的文件工具或显式进程参数。

## 搜索速度较慢

安装 ripgrep 并确保 `rg.exe` 在 PATH 中。没有 ripgrep 时会使用纯 Python 搜索，并跳过常见缓存、虚拟环境和依赖目录。


## 安装器找不到可用 Python

安装器要求 Python 3.11+ 同时具备可工作的 `venv` 和 `pip`。某些 Microsoft Store 别名或损坏安装可能可以报告版本，但无法创建虚拟环境。可显式指定基础解释器后重试（不要指向已有 `.venv`）：

```bat
set WORKSPACEBRIDGE_PYTHON=C:\Python312\python.exe
scripts\windows\install.cmd
```

脚本只在临时目录验证该解释器，不会修改现有本地配置。
