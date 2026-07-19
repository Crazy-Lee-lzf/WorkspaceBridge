# 发布与兼容性

## 版本规则

项目使用语义化版本；Python 包版本使用对应的 PEP 440 表示。

- Patch：错误修复和内部调整，不改变公开工具契约。
- Minor：新增向后兼容的工具或可选配置。
- Major：删除或重命名工具，或改变输入、响应和权限语义。

公开信息默认中文优先；工具名、参数名、命令、错误码、协议名和代码标识符保留英文。国际用户说明使用独立英文文件或英文摘要。

## 开发与测试

```bat
scripts\windows\install-dev.cmd
.venv\Scripts\python.exe -m ruff check src tests tools
.venv\Scripts\python.exe -m pytest -q
scripts\windows\run.cmd
```

发布候选还应执行：

```bat
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\health.cmd
```

随后执行真实 MCP 初始化和代表性回归，确认公开工具列表、运行时版本、Help 目录和当前版本预期一致。若通过 Tunnel 发布，还必须刷新客户端 Schema 并执行远程回归。

## 提交前检查

每次 commit、push 或 Release 前检查：

```bat
git status --short
git diff --check
git diff
git diff --cached --name-only
git diff --cached
```

只使用 `git add <明确文件列表>`，禁止使用 `git add .` 或 `git add -A` 无差别暂存。所有未跟踪文件必须确认来源和用途。

不得提交：

- `project`、`data`、`.venv`、缓存和日志
- 本地配置、密钥、令牌或代理凭据
- 构建目录、生成附件或导入源
- 与本次变更无关的文件

## 构建附件

发布包应从干净的 Git HEAD 和已跟踪文件生成：

```bat
.venv\Scripts\python.exe tools\build_release.py
```

构建结果包括源码 ZIP、wheel 和 `SHA256SUMS.txt`。发布前应检查附件名称、大小、SHA-256、压缩包排除项，并在干净目录或全新虚拟环境中验证安装和 CLI。

## 推送和标签

1. `git fetch origin --prune` 并确认分支未分叉。
2. 正常 push，禁止强制推送。
3. 等待 CI 全部通过。
4. 完成本地和 Tunnel 回归。
5. 再创建并推送注释标签。
6. 创建 GitHub Release 并上传经过校验的附件。

已发布标签和 Release 不应被移动、覆盖或重新创建。一次性候选版本步骤应记录在 Issue、Milestone、Release 草稿或 Git 忽略的 `project/` 目录，不写入长期发布文档。

## 发布后检查

- Release 目标提交与标签一致。
- 附件和 SHA-256 与本地候选一致。
- 公开工具列表与当前版本预期一致。
- 安装、启动、健康检查和代表性远程调用通过。
- Git 工作树保持干净。

## 更新现有安装

停止服务，备份本地 `config` 和 `data`，替换源码后重新运行 `install.cmd`，再执行诊断和健康检查。运行数据与源码保持分离。
