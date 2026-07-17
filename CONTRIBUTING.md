# Contributing

## Development setup

```bat
scripts\windows\install.cmd
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check src tests
```

## Changes

- Keep public MCP tools under the `wb_` prefix.
- Preserve path-root validation and audit logging for every new operation.
- Add tests for security boundaries and Windows behavior.
- Do not add embedded coding-agent execution, remote Worker features, or public file-transfer endpoints to the core package.
- Keep user documentation focused on supported behavior.
- Keep temporary plans and implementation notes outside committed documentation.

## Pull requests

Describe the user-visible behavior, security impact, compatibility impact, and verification performed. Do not include credentials, local runtime data, or imported migration sources.
