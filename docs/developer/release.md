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

## 提交前文件检查

每次 commit、push 或创建 Release 前都必须检查工作区，确认没有把临时文件、日志、密钥、本地配置、缓存、生成产物或无关附件提交到仓库。

```bat
git status --short
git diff --check
git diff
git diff --cached --name-only
git diff --cached
```

提交规则：

1. 只使用 `git add <明确文件列表>` 暂存本次需要提交的文件。
2. 不使用 `git add .` 或 `git add -A` 进行无差别暂存。
3. 对每个未跟踪文件确认来源和用途；不需要提交的文件应删除、移动到 Git 忽略目录或加入合适的忽略规则。
4. 暂存后再次检查 `git status --short`、`git diff --cached --name-only` 和 `git diff --cached`。
5. 推送前确认本地分支、远端分支和目标标签指向预期提交。
6. Release 附件必须单独检查文件名、大小、SHA-256 和压缩包内容。

## 打包

源码包不得包含：

- `.venv`
- `data`
- `_import`
- `project`
- 本地配置覆盖、密钥或令牌
- Git 内部对象（除非交付方式明确需要）

发布包应优先从 Git 已跟踪文件生成，并在解压副本上重新执行静态检查、测试和配置加载检查。

## 更新

停止服务，备份 `config` 和 `data`，替换源码后重新运行 `install.cmd`，再执行诊断和测试。运行数据与源码保持分离。
