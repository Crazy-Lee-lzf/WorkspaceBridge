# 发布与兼容性

## 版本

当前候选版本为 `0.2.0-beta.1`，Python 包版本使用对应的 PEP 440 形式 `0.2.0b1`。项目使用语义化版本：

- Patch：错误修复和内部调整，不改变工具契约。
- Minor：新增向后兼容工具或可选配置。
- Major：删除/重命名工具、改变输入或响应语义。

## 语言规范

项目公开信息默认中文优先：

- `README.md`、用户文档、发布说明和更新日志默认使用中文；
- 面向国际用户时，可提供独立英文文件或在中文正文后附英文摘要；
- GitHub Release 必须使用中文主说明，允许附英文摘要，不再发布纯英文说明；
- 工具名、参数名、命令、错误码、协议名称和代码标识符保留原始英文；
- 已有 `README.en.md` 继续作为独立英文入口。

## 发布检查

```bat
scripts\windows\doctor.cmd
.venv\Scripts\python.exe -m ruff check src tests tools
.venv\Scripts\python.exe -m pytest -q
scripts\windows\start.cmd
scripts\windows\status.cmd --json
```

随后执行真实 MCP 初始化、54 工具列表、能力调用测试，并通过 Tunnel 对已刷新插件执行远程回归。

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

发布包应优先从 Git 已跟踪文件生成，并在解压副本上重新执行静态检查、测试和配置加载检查。工作树干净且候选提交确认后运行：

```bat
.venv\Scripts\python.exe tools\build_release.py
```

该脚本使用 `git archive HEAD` 生成源码 ZIP，构建 wheel，并写入 `dist\SHA256SUMS.txt`。源码包只包含已提交文件，因此必须先确认 Release 提交已创建。

## 更新

停止服务，备份 `config` 和 `data`，替换源码后重新运行 `install.cmd`，再执行诊断和测试。运行数据与源码保持分离。


## v0.2.0-beta.1 发布顺序

1. 确认 `config/workspace-bridge.toml` 未被 Git 跟踪，公开模板保持只读且关闭 Shell/进程。
2. 运行 Ruff、pytest、doctor、健康检查和真实本机 MCP 回归。
3. 构建源码 ZIP、wheel 和 SHA-256 清单，并在全新虚拟环境安装 wheel 验证 CLI。
4. `git fetch origin --prune` 后确认分支仅 ahead、没有 diverged，再正常 push，禁止 force-push。
5. 等待 GitHub Actions Windows/Python 3.11 与 3.12 全部通过。
6. 刷新 ChatGPT 插件 Schema，确认 54 个工具，再执行远程 Tunnel 回归。
7. 创建注释标签 `v0.2.0-beta.1`，推送标签并创建 GitHub Pre-release。
8. Release 附件至少包含源码 ZIP、wheel 和 `SHA256SUMS.txt`。
