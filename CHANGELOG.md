# Changelog

All notable changes to WorkspaceBridge are documented here.

## Unreleased

## [0.1.0] - 2026-07-18

### Added

- Windows-first local Streamable HTTP MCP service
- 28 `wb_*` workspace tools
- File snapshots, atomic writes, SHA-256 conflict detection, recoverable deletion, and pure-Python patching
- Cross-platform file discovery, text search, and project inspection
- Windows process and Shell execution with persistent background jobs and process-tree cleanup
- Optional read-only Git status, diff, and history inspection
- Safe ZIP, TAR, and TAR.GZ creation and extraction
- SQLite audit records
- `.cmd` management scripts and optional PowerShell fallback wrappers
- Secure MCP Tunnel configuration template and Windows Tunnel Client management scripts
- Tunnel Client proxy configuration and setup documentation
- Recommended read-only overview Root plus explicit writable project Root layout
- Unit, integration, static, health, MCP protocol, and real end-to-end workflow verification

### Fixed

- Read-only Root write attempts now return `PATH_NOT_ALLOWED` instead of the generic `INVALID_PARAMS` error code
- Tunnel management scripts preserve child process exit codes
