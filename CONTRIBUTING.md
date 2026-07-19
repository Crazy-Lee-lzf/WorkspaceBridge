# Contributing

## Development setup

```bat
scripts\windows\install-dev.cmd
.venv\Scripts\python.exe -m ruff check src tests tools
.venv\Scripts\python.exe -m pytest -q
scripts\windows\run.cmd
```

## Changes

- Keep public MCP tools under the `wb_` prefix.
- Preserve Root validation, permission checks, output limits, and audit logging.
- Add tests for security boundaries, compatibility, and Windows behavior.
- Keep dedicated coding-agent integrations, remote Worker orchestration, and public file-transfer services outside the core package.
- Keep user documentation focused on supported behavior and move implementation details to developer internals.
- Keep temporary plans, candidate release steps, and local paths outside committed documentation.

## Before committing

Review `git status --short`, unstaged changes, staged file names, staged Diff, and `git diff --check`. Stage only explicit files; do not use `git add .` or `git add -A`.

Do not commit local configuration, credentials, `project`, `data`, logs, caches, build output, or generated release attachments.

## Pull requests

Describe the user-visible behavior, security impact, compatibility impact, documentation changes, and verification performed. Do not include credentials, private file contents, or imported migration sources.
