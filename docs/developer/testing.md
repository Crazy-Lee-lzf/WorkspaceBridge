# 测试

## 单元与集成测试

```bat
.venv\Scripts\python.exe -m pytest -q
```

测试覆盖：

- 配置和相对路径解析
- 路径越界防护
- Windows 危险命令拒绝
- 文件写入、读取、补丁、删除和恢复
- Windows 进程与 CMD Shell
- 后台任务
- 安全压缩和解压
- 跨平台查找与纯 Python 文本搜索
- 本地限定能力声明
- MCP Server 创建

## 静态检查

```bat
.venv\Scripts\python.exe -m ruff check src tests tools
```

## 运行验证

```bat
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd --json
```

除 HTTP 健康检查外，发布前还应使用 MCP 客户端完成初始化、`tools/list` 和至少一个 `tools/call`。


## GitHub Actions

`.github/workflows/ci.yml` 在 Windows 上使用 Python 3.11 和 3.12 执行 Ruff、完整 pytest、wheel 构建、全新虚拟环境安装和 CLI Help smoke。发布前本机验证仍然必需，CI 不替代真实 MCP/Tunnel 回归。
