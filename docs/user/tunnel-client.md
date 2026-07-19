# Secure MCP Tunnel 配置

WorkspaceBridge 默认只监听本机 `127.0.0.1:27677`。ChatGPT 通过 OpenAI `tunnel-client` 和出站 HTTPS 连接访问本地 MCP，无需公开本机端口。

WorkspaceBridge 核心包不内置编码 Agent 集成、会话管理或任务编排功能；Tunnel 只负责转发 MCP 连接。

## 准备

需要：

- 已创建的 Tunnel ID
- Runtime API Key
- `tunnel-client.exe`

将可执行文件放在项目内：

```text
tools\tunnel-client.exe
```

也可以把它所在目录加入系统 `PATH`。该二进制文件被 Git 忽略。

## 本地配置

复制示例：

```bat
copy config\tunnel-client.example.yaml config\tunnel-client.local.yaml
```

编辑本地文件，将占位值替换为真实 Tunnel ID：

```yaml
control_plane:
  tunnel_id: tunnel_REPLACE_WITH_YOUR_ID
  api_key: env:CONTROL_PLANE_API_KEY
```

本地配置已被 Git 忽略。示例中的日志、健康地址文件和 PID 使用相对于项目根目录的 `./data/...` 路径。

## Runtime API Key

在启动 Tunnel 的同一个 CMD 中临时设置：

```bat
set "CONTROL_PLANE_API_KEY=sk-你的RuntimeKey"
```

不要把真实 Key 写入 YAML、脚本、计划任务参数或 Git。关闭该 CMD 后，临时环境变量随之失效。

## 检查和运行

先确认 WorkspaceBridge 已就绪：

```bat
scripts\windows\start.cmd
scripts\windows\health.cmd
```

在持有 Runtime Key 的同一 CMD 中运行：

```bat
scripts\windows\tunnel-doctor.cmd
scripts\windows\tunnel-run.cmd
```

`tunnel-run.cmd` 默认前台运行；关闭窗口或按 `Ctrl+C` 会停止 Tunnel。

## 状态和管理界面

```bat
scripts\windows\tunnel-status.cmd
scripts\windows\tunnel-ui.cmd
```

默认地址：

```text
WorkspaceBridge MCP:    http://127.0.0.1:27677/mcp
Tunnel Client Health:   http://127.0.0.1:27690/healthz
Tunnel Client Ready:    http://127.0.0.1:27690/readyz
Tunnel Client Admin UI: http://127.0.0.1:27690/ui
```

Tunnel Ready 后，在 ChatGPT 应用配置中选择对应 Tunnel，并刷新应用连接以重新读取工具 Schema。

## 可选代理

仅在 OpenAI 控制面无法直连时，在本地 YAML 中启用：

```yaml
control_plane:
  http_proxy: http://127.0.0.1:7890
```

也可在启动 Tunnel 的 CMD 中设置：

```bat
set "CONTROL_PLANE_HTTP_PROXY=http://127.0.0.1:7890"
```

清除临时代理：

```bat
set "CONTROL_PLANE_HTTP_PROXY="
```

优先只代理 OpenAI 控制面请求，本地 `127.0.0.1:27677` MCP 保持直连。不要在公开配置中保存代理凭据。

## 自启说明

WorkspaceBridge 的登录自启任务不会保存或启动 Tunnel Client。Tunnel 长期运行需要单独设计凭据注入和生命周期管理，且不得把 Runtime Key 固化进仓库脚本。
