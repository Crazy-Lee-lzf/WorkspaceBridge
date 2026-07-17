# 运行管理

## 前台运行

```bat
scripts\windows\run.cmd
```

适合调试。关闭窗口会结束服务。

## 后台运行

```bat
scripts\windows\start.cmd
scripts\windows\status.cmd
scripts\windows\health.cmd
scripts\windows\stop.cmd
scripts\windows\restart.cmd
```

后台模式会写入 PID 文件。启动、停止和状态检查会核对 PID 对应的命令行与配置文件，避免因 PID 复用误操作其他进程；`health.cmd` 同时检查进程身份、`/healthz` 和 `/readyz`。

## 查看日志

```bat
scripts\windows\logs.cmd
scripts\windows\logs.cmd --lines 300
```

日志位于：

```text
data\logs\workspace-bridge.log
data\logs\launcher.log
```

后台任务日志位于 `data\jobs\<job_id>\`。

## 诊断

```bat
scripts\windows\doctor.cmd
```

诊断内容包括 Python、依赖、工作区、默认 Shell、Git、MCP 端口，以及运行中实例的健康和就绪端点。

## 卸载环境

```bat
scripts\windows\uninstall.cmd
```

该命令停止服务并删除 `.venv`，但默认保留 `data` 中的日志、审计数据库、回收站和任务记录。
