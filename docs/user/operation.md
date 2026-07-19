# 运行管理

## 前台运行

```bat
scripts\windows\run.cmd
```

适合调试；关闭窗口会结束服务。

## 后台运行

```bat
scripts\windows\start.cmd
scripts\windows\status.cmd
scripts\windows\health.cmd
scripts\windows\stop.cmd
scripts\windows\restart.cmd
```

`start.cmd` 会检查 PID、实例命令行、端口占用、`/healthz` 和 `/readyz`，重复执行不会启动第二个相同实例。

## 登录自启

为当前 Windows 用户安装计划任务：

```bat
scripts\windows\startup-install.cmd
scripts\windows\startup-status.cmd
```

任务在用户登录后延迟约 15 秒调用 `start.cmd`。启动结果写入：

```text
data\logs\startup.log
```

移除自启：

```bat
scripts\windows\startup-remove.cmd
```

自启任务不保存 Tunnel Runtime Key，也不会自动启动 Tunnel Client。

## 查看日志

```bat
scripts\windows\logs.cmd
scripts\windows\logs.cmd --lines 300
```

主要日志：

```text
data\logs\workspace-bridge.log
data\logs\launcher.log
data\logs\startup.log
```

后台任务日志位于 `data\jobs\<job_id>\`。

## 诊断

```bat
scripts\windows\doctor.cmd
scripts\windows\health.cmd
```

`doctor.cmd` 检查配置、Python、依赖、Root、Shell、Git 和端口；`health.cmd` 检查当前实例身份、健康状态与就绪状态。

## 卸载环境

```bat
scripts\windows\uninstall.cmd
```

卸载会停止服务、移除登录自启任务并删除 `.venv`，但保留 `data` 中的日志、审计记录、任务、快照和回收站内容。
