# WorkspaceBridge 用户指南

> **AI 生成项目：** 本项目主要由 AI 在人工需求指导与审核下生成。涉及安全、权限、Shell 或进程执行时，请在使用前自行审查源码与配置。

WorkspaceBridge 让 ChatGPT 通过 MCP 操作本机指定开发目录。它只访问配置中明确声明的工作区根目录，不依赖 Git，也不会调用额外的编码 Agent。

## 文档

- [安装与首次启动](installation.md)
- [配置工作区和限制](configuration.md)
- [启动、停止和日志](operation.md)
- [Secure MCP Tunnel 配置](tunnel-client.md)
- [连接 ChatGPT](chatgpt-connection.md)
- [工具与常见用途](tools.md)
- [故障排查](troubleshooting.md)

## 默认地址

```text
MCP:           http://127.0.0.1:27677/mcp
Health:        http://127.0.0.1:27677/healthz
Ready:         http://127.0.0.1:27677/readyz
Tunnel Health: http://127.0.0.1:27690/healthz
Tunnel UI:     http://127.0.0.1:27690/ui
```

## 安全原则

1. 只配置确实需要访问的目录，不要直接开放整个系统盘。
2. 正常情况下保持 MCP 服务监听 `127.0.0.1`。
3. 保留写入快照和回收站功能。
4. 不要把密码、令牌、私钥或凭据文件放入允许读取的工作区。
5. 不要把 `CONTROL_PLANE_API_KEY` 写进仓库配置或提交到 Git。
6. 对 Shell 和进程执行结果保持审查，尤其是安装脚本、构建脚本和第三方项目命令。
