# WorkspaceBridge 用户指南

> **AI 生成项目：** 本项目主要由 AI 在人工需求指导与审核下生成。涉及安全、权限、Shell 或进程执行时，请在使用前自行审查源码与配置。

WorkspaceBridge 通过 MCP 在明确配置的本地工作区内提供文件、进程、任务、恢复和审计能力。核心包不内置编码 Agent 集成、会话管理或远程 Worker 编排。

## 文档

- [安装与首次启动](installation.md)
- [配置工作区和权限](configuration.md)
- [启动、停止、登录自启和日志](operation.md)
- [Secure MCP Tunnel 配置](tunnel-client.md)
- [连接 ChatGPT](chatgpt-connection.md)
- [工具与常见用途](tools.md)
- [高级批处理与工作流](advanced-workflows.md)
- [恢复与清理](recovery.md)
- [审计、任务历史与结果引用](audit.md)
- [故障排查](troubleshooting.md)
- [工具参考入口](../reference/tools.md)

## 默认地址

```text
MCP:           http://127.0.0.1:27677/mcp
Health:        http://127.0.0.1:27677/healthz
Ready:         http://127.0.0.1:27677/readyz
Tunnel Health: http://127.0.0.1:27690/healthz
Tunnel UI:     http://127.0.0.1:27690/ui
```

## 安全原则

- 只开放确实需要访问的目录，避免把整个系统盘配置成 Root。
- 正常情况下保持 MCP 服务监听 `127.0.0.1`。
- 写入前快照和可恢复删除应保持启用。
- 不要把密钥、令牌、私钥或凭据文件放进可读工作区。
- Shell 默认保持关闭；确需启用时同时审查全局策略和 Root 权限。
- `CONTROL_PLANE_API_KEY` 不应写入仓库、脚本或公开配置。
