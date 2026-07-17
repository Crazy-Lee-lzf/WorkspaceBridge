# Secure MCP Tunnel 配置

WorkspaceBridge 默认只监听本机 `127.0.0.1:27677`。ChatGPT 不能直接访问本机 MCP，因此需要运行 OpenAI `tunnel-client`，通过仅出站 HTTPS 连接把本地 MCP 接入 OpenAI 托管的 Tunnel。

## 所需内容

1. 在 OpenAI Platform 的 Tunnels 页面创建 Tunnel，并取得 `tunnel_id`。
2. 创建 Runtime API Key，用于 `tunnel-client doctor` 和 `tunnel-client run`。
3. 下载 `tunnel-client.exe`，放到以下任一位置：
   - `E:\codex\workspace-bridge\tools\tunnel-client.exe`
   - 已加入系统 `PATH` 的目录

不需要 Admin API Key，除非你要通过命令行创建、修改或删除 Tunnel。

## 填写 Tunnel ID

编辑本地文件：

```text
E:\codex\workspace-bridge\config\tunnel-client.local.yaml
```

把：

```yaml
tunnel_id: tunnel_REPLACE_WITH_YOUR_ID
```

替换为 Platform 页面提供的真实 Tunnel ID。

这个本地配置文件已经加入 `.gitignore`，不会进入 Git。

## 设置 Runtime API Key

推荐在启动 Tunnel 的 CMD 窗口中临时设置：

```bat
set "CONTROL_PLANE_API_KEY=sk-你的RuntimeKey"
```

该值仅对当前 CMD 窗口及从它启动的进程有效。关闭窗口后失效，不会写入项目配置。

长期运行时，可使用 Windows 用户环境变量或服务管理器注入 `CONTROL_PLANE_API_KEY`。不要把真实 Key 写入 YAML、脚本或 Git。

## 检查配置

确保 WorkspaceBridge 已启动：

```bat
scripts\windows\start.cmd
```

然后运行：

```bat
scripts\windows\tunnel-doctor.cmd
```

## 启动 Tunnel

在设置了 `CONTROL_PLANE_API_KEY` 的同一个 CMD 窗口中运行：

```bat
scripts\windows\tunnel-run.cmd
```

该命令默认前台运行。关闭窗口或按 `Ctrl+C` 会停止 Tunnel。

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

## ChatGPT 连接

Tunnel Client 显示 Ready 后，在 ChatGPT 的开发者应用创建页面中选择 `Tunnel`，再选择或填写同一个 `tunnel_id`。

## 可选代理配置

Tunnel Client 没有 `proxy.enabled: false` 这一类布尔开关。官方语义是：代理字段不存在时关闭，存在时启用。

只需要代理 OpenAI 控制面时，在 `control_plane` 下配置：

```yaml
control_plane:
  base_url: https://api.openai.com
  tunnel_id: tunnel_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
  api_key: env:CONTROL_PLANE_API_KEY

  # 默认关闭：保持注释或删除此字段
  # http_proxy: http://127.0.0.1:7890
```

启用后改为：

```yaml
control_plane:
  http_proxy: http://127.0.0.1:7890
```

优先使用 `control_plane.http_proxy`，不要为本项目直接使用全局 `http_proxy`。这样只有访问 OpenAI Tunnel 控制面的请求经过代理，本地 `http://127.0.0.1:27677/mcp` 仍保持直连。

也可以完全不在 YAML 中写代理，而是在启动 Tunnel Client 的同一个 CMD 窗口设置官方环境变量：

```bat
set "CONTROL_PLANE_HTTP_PROXY=http://127.0.0.1:7890"
```

关闭代理：

```bat
set "CONTROL_PLANE_HTTP_PROXY="
```

不要在 YAML 中写 `http_proxy: env:CONTROL_PLANE_HTTP_PROXY` 并期待变量为空时自动关闭；字段存在但环境变量未设置时，Tunnel Client 会将配置判定为无效。
