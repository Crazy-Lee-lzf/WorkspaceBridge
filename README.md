# WorkspaceBridge

WorkspaceBridge is a Windows-first MCP service that gives ChatGPT controlled access to an approved development workspace. It provides file editing, search, process execution, background jobs, optional Git inspection, archive handling, system inspection, and local audit records.

WorkspaceBridge runs directly on the machine that owns the workspace. It does not embed or invoke another coding agent, require a remote Worker gateway, or expose a public file-transfer service.

## Features

- Explicit workspace roots with path-escape protection
- Atomic file writes, SHA-256 conflict checks, snapshots, recoverable deletion
- Pure-Python unified diff application without external `patch.exe`
- Cross-platform file discovery and text search with optional ripgrep acceleration
- Windows-safe process execution, timeouts, and process-tree cleanup
- Persistent background jobs with captured logs
- Optional read-only Git status, diff, and history tools
- ZIP, TAR, and TAR.GZ creation and safe extraction
- Local SQLite audit records
- Streamable HTTP MCP endpoint with health checks
- `.cmd` management scripts with optional PowerShell fallback wrappers

## Requirements

- Windows 10 or Windows 11
- Python 3.11 or newer
- Git is optional
- A supported MCP client

## Quick start

```bat
cd /d E:\codex\workspace-bridge
scripts\windows\install.cmd
scripts\windows\doctor.cmd
scripts\windows\start.cmd
scripts\windows\status.cmd
```

Default endpoints:

```text
MCP:    http://127.0.0.1:27677/mcp
Health: http://127.0.0.1:27677/healthz
```

Edit `config/workspace-bridge.toml` before use and restrict `[[roots]]` to directories ChatGPT is allowed to access.

ChatGPT cannot connect directly to a local MCP endpoint. Use Secure MCP Tunnel or another supported private MCP connection method; the local service itself can remain bound to `127.0.0.1`.

## Recommended root layout

Use a read-only overview root for browsing and separate writable roots for active projects:

```toml
[[roots]]
name = "codex-overview"
path = 'E:\codex'
permission = "read-only"
allow_process = false
allow_shell = false

[[roots]]
name = "test-workspace"
path = 'E:\codex\workspacebridge-test'
permission = "read-write"
allow_process = true
allow_shell = true
```

This lets ChatGPT inspect the project list under `E:\codex` while restricting writes and command execution to the explicitly approved test workspace. See [Workspace root configuration](docs/user/configuration.md#recommended-root-layout) for details.

## Commands

```bat
scripts\windows\run.cmd       rem foreground
scripts\windows\start.cmd     rem detached background process
scripts\windows\stop.cmd
scripts\windows\restart.cmd
scripts\windows\status.cmd
scripts\windows\logs.cmd
scripts\windows\doctor.cmd
scripts\windows\uninstall.cmd
```

PowerShell wrappers are available under `scripts/windows/fallback/`, but `.cmd` remains the primary interface.

## Documentation

- [User guide](docs/user/README.md)
- [Developer documentation](docs/developer/README.md)
- [Security policy](SECURITY.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## Scope

WorkspaceBridge intentionally does not include:

- Embedded Claude Code, Codex, or other coding-agent execution
- Remote Worker registration or task dispatch
- Public HTTP upload/download endpoints
- Automatic Git commit, push, force-push, or repository publication

## Status

The current release is an alpha baseline. Tool names and configuration are expected to remain compatible within the `0.1.x` series, but security-sensitive deployments should review configuration and source before use.

## License

MIT
