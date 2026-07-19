# WorkspaceBridge 开发文档

> **AI 生成项目：** 本项目主要由 AI 在人工需求指导与审核下生成。涉及安全、权限、Shell 或进程执行时，请在使用前自行审查源码与配置。

## 开发环境

```bat
scripts\windows\install-dev.cmd
.venv\Scripts\python.exe -m ruff check src tests tools
.venv\Scripts\python.exe -m pytest -q
scripts\windows\run.cmd
```

## 文档

- [总体架构](architecture.md)
- [工具契约](tool-contracts.md)
- [测试](testing.md)
- [发布与兼容性](release.md)
- [审计内部设计](internals/audit.md)
- [恢复内部设计](internals/recovery.md)
- [任务内部设计](internals/tasks.md)
- [Batch 内部设计](internals/batch.md)
- [工作流内部设计](internals/workflows.md)

长期文档只描述当前实现和通用流程。一次性计划、候选版本步骤和本地调查记录应保存在 GitHub Issue、Milestone 或 Git 忽略的 `project/` 目录。
