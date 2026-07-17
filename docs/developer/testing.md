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
.venv\Scripts\python.exe -m ruff check src tests
```

## 运行验证

```bat
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd --json
```

除 HTTP 健康检查外，发布前还应使用 MCP 客户端完成初始化、`tools/list` 和至少一个 `tools/call`。
