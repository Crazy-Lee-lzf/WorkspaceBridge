# 安全策略

WorkspaceBridge 可以读取和修改文件，并在显式授权时执行本机进程或 Shell。应将其视为具有较高权限的开发基础设施。

## 支持版本

安全修复面向最新发布的 Minor 版本提供。

## 部署建议

- 除非存在经过审查的网络方案，否则 MCP 服务只监听 `127.0.0.1`。
- 使用经过身份验证的私有 Tunnel，不要直接公开 MCP 端口。
- 为每个工作区配置尽可能窄的 Root 和最低权限。
- 默认关闭 Shell；优先使用参数化进程工具。
- 保持写前快照、可恢复删除、审计和进程超时启用。
- 不要把凭据、私钥或 Runtime Key 放入可读 Root、脚本或仓库配置。
- 向其他用户开放自定义 MCP 应用前，重新审查 Root、进程和 Shell 权限。

## Reporting

请优先使用本仓库 Security 页面中的 **Report a vulnerability** 私下报告安全问题。

如果该入口当前不可见，请不要在公开 Issue 中提交密钥、凭据、私有文件内容、可利用的部署信息或完整攻击步骤。仓库维护者应先在 GitHub 仓库设置中启用 Private vulnerability reporting，再接收具体漏洞材料。
