# 发布与兼容性

## 版本

项目使用语义化版本：

- Patch：错误修复和内部调整，不改变工具契约。
- Minor：新增向后兼容工具或可选配置。
- Major：删除/重命名工具、改变输入或响应语义。

## 发布检查

```bat
scripts\windows\doctor.cmd
.venv\Scripts\python.exe -m ruff check src tests
.venv\Scripts\python.exe -m pytest -q
scripts\windows\start.cmd
scripts\windows\status.cmd --json
```

随后执行真实 MCP 初始化、工具列表和能力调用测试。

## 打包

源码包不得包含：

- `.venv`
- `data`
- `_import`
- `project`
- 本地配置覆盖、密钥或令牌
- Git 内部对象（除非交付方式明确需要）

## 更新

停止服务，备份 `config` 和 `data`，替换源码后重新运行 `install.cmd`，再执行诊断和测试。运行数据与源码保持分离。
