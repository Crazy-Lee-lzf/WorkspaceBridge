# Changelog

All notable changes to WorkspaceBridge are documented here.

## Unreleased

## [0.2.0-beta.1] - 2026-07-19

### Added

- `wb_list_recovery_items`, `wb_get_recovery_item`, `wb_restore_snapshot`, `wb_restore_trash_item`, and `wb_cleanup_recovery_items` for stable-ID snapshot/trash discovery, dry-run previews, conflict-checked restore, automatic undo snapshots, directory restore, and precise cleanup.
- `wb_list_audit_events`, `wb_get_audit_event`, `wb_list_file_changes`, and `wb_get_task_history` for bounded sanitized audit discovery, exact event details, task/subcall correlation, stable snapshot pagination, and file-mutation history.
- `wb_get_tool_help` for bounded public-tool discovery, search, parameter summaries, call templates, and exact JSON Schema lookup; MCP `tools/list` remains the automatic discovery mechanism.
- `wb_batch` server-side sequential and read-only parallel execution with per-operation validation, audit records, output limits, and nested-batch rejection.
- Optional `wb_batch.operations[].depends_on` with forward references, cycle validation, topological scheduling, `blocked` dependency propagation, and backward-compatible `skipped` stop-on-error behavior.
- Bounded nested Batch argument references using explicit `$ref` dependency IDs, `result`-rooted field paths, optional `take`/`select`/literal `default`, stable `BATCH_REFERENCE_ERROR`, and per-reference/aggregate size limits.
- Per-operation Batch `on_failure` policies with backward-compatible inheritance, explicit synchronous compensation calls, compensation result accounting, and deterministic stop/continue behavior.
- Cross-platform request-derived filenames for nested Batch/workflow snapshots, trash entries, and default artifacts, preventing invalid Windows `:` path components.
- `wb_read_files` for bounded multi-file reads with ordered partial-failure results.
- `wb_read_file_range` for 1-based inclusive UTF-8 line-range reads with continuation metadata.
- Compact `full`, `summary`, `tail`, and `errors` output modes for process, Shell, text search, project inspection, and Git diff tools.
- `wb_wait_job` for condition-based background-job waiting with separate job-timeout and wait-timeout semantics.
- `wb_run_workflow` with fixed `project-preflight`, `verify-changes`, and `git-preflight` templates.
- `wb_list_workflows` and reloadable configured JSON workflows with typed inputs, exact `$input` placeholders, explicit tool allowlists, definition hashes, invalid-file isolation, and reuse of bounded Batch dependencies, result references, failure policies, and compensation.
- `wb_project_context` for bounded live project snapshots with Git state, languages, build systems, instruction documents, structure, recent files, and a deterministic context version.
- `wb_apply_changes` for preflighted multi-file write/patch transactions with dry-run, SHA-256 conflict checks, snapshots, and rollback on failure.
- `wb_get_storage_status` and dry-run-first `wb_cleanup_storage` for retention-aware management of results, jobs, snapshots, recoverable trash, and old logs.
- Persistent unified task records plus `wb_get_task`, `wb_list_tasks`, `wb_wait_task`, and `wb_cancel_task`, covering foreground processes, Shell, background Jobs, workflows, batches, file transactions, and storage cleanup.
- Persistent `result_ref` storage plus `wb_read_result` and `wb_read_result_range` for on-demand access to omitted process output, background-job logs, search matches, and Git diffs.
- Process-identity-aware lifecycle management, dynamic readiness checks, and `health.cmd` with a PowerShell fallback wrapper.
- A repeatable local MCP benchmark for direct calls, sequential batches, and parallel batches.

### Changed

- Public configuration is now safe-by-default: local `config/workspace-bridge.toml` is Git-ignored, installation copies a read-only example, and Root/process/Shell defaults are disabled unless explicitly enabled.
- Production installation now installs runtime dependencies only; `install-dev.cmd` adds Ruff and pytest for contributors.
- Added Windows GitHub Actions coverage for Python 3.11/3.12, wheel installation, and CLI smoke, plus a reproducible release artifact builder.
- Snapshot and trash retention cleanup now preserves historical SQLite rows with restored/cleaned timestamps and request IDs instead of deleting recovery metadata; legacy `wb_restore_deleted` also marks the selected trash record restored.
- Help catalog default listing now returns up to 100 tools so an empty `wb_get_tool_help` call continues to include the complete 54-tool catalog.
- Request-derived snapshot, trash, and restore-safety filenames now bound the entire generated component, including the original basename, preventing Windows component/path overflow.
- Server exception handling now records a failed `tool_call` when the tool layer did not already create one, and file-change auditing now covers copy, both sides of move, delete, restore, and archive extraction.
- The default repository README is now Chinese, with a separate `README.en.md` English version.
- All tracked README files now disclose that the project was primarily generated by AI under human direction and review.
- The release checklist now requires explicit staged-file and untracked-file review before every commit, push, and Release.
- Missing-file errors such as `Not a file` and `does not exist` now map to `PATH_NOT_FOUND`.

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
