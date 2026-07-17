# 连接 ChatGPT

WorkspaceBridge 默认只监听：

```text
http://127.0.0.1:27677/mcp
```

ChatGPT 不能直接连接仅存在于本机的 MCP 地址。对于开发机、内网或本地服务，应使用 Secure MCP Tunnel，使 WorkspaceBridge 保持本地监听而无需开放公网端口。

连接前确认：

```bat
scripts\windows\status.cmd
```

应显示服务健康，并确认 MCP 地址是：

```text
http://127.0.0.1:27677/mcp
```

创建单独的 Tunnel 和单独的 ChatGPT 自定义 MCP 应用，避免与现有正式应用共用端口、服务进程、配置或工具快照。

当 WorkspaceBridge 增加、删除或修改 MCP 工具定义后，ChatGPT 侧可能需要刷新应用动作或重新创建开发中的应用，具体取决于当前工作区和应用发布状态。

OpenAI 官方说明：本地 MCP 不能直接连接 ChatGPT，私有网络或开发机服务应使用 Secure MCP Tunnel。参见 OpenAI Help Center 的“Developer mode and MCP apps in ChatGPT”。
