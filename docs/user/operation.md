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
scripts\windows\stop.cmd
scripts\windows\restart.cmd
```

后台模式会写入 PID 文件，并通过 `/healthz` 验证实际服务状态。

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

诊断内容包括 Python、依赖、工作区、默认 Shell、Git 和 MCP 端口。

## 卸载环境

```bat
scripts\windows\uninstall.cmd
```

该命令停止服务并删除 `.venv`，但默认保留 `data` 中的日志、审计数据库、回收站和任务记录。
