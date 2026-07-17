# WorkspaceBridge 开发文档

> **AI 生成项目：** 本项目主要由 AI 在人工需求指导与审核下生成。涉及安全、权限、Shell 或进程执行时，请在使用前自行审查源码与配置。

本目录描述当前稳定架构、接口和维护方式，不记录临时任务顺序或开发流水。

- [架构](architecture.md)
- [MCP 工具契约](tool-contracts.md)
- [测试](testing.md)
- [发布与兼容性](release.md)

## 本地开发

```bat
scripts\windows\install.cmd
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check src tests
scripts\windows\run.cmd
```

项目采用 `src` 布局，Python 包名为 `workspace_bridge`，CLI 命令为 `workspace-bridge`。
