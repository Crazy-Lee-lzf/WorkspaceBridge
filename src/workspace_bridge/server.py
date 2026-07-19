"""WorkspaceBridge MCP server."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import psutil
from mcp.server import Server
from mcp.types import TextContent, Tool

from . import __version__
from .approvals import audit_command
from .audit import AuditLogger
from .audit_history import (
    EVENT_TYPES,
    RISK_LEVELS,
    AuditEventNotFound,
    AuditHistoryTools,
)
from .batch import BatchExecutor
from .config import Config, load_config
from .configured_workflows import ConfiguredWorkflowManager
from .jobs import JobManager
from .output import RETURN_MODES
from .project_context import ProjectContextTools
from .recovery import (
    RECOVERY_ITEM_TYPES,
    RECOVERY_STATUSES,
    RecoveryItemNotFound,
    RecoveryManager,
)
from .results import ResultStore
from .schemas import ErrorCode, JobStatus
from .security.guards import PathGuard
from .storage import STORAGE_CATEGORIES, StorageManager
from .tasks import TASK_STATUSES, TASK_TYPES, TaskManager
from .tool_help import ToolHelpCatalog
from .tools.archive import ArchiveTools
from .tools.files import FileTools
from .tools.git_tools import GitTools
from .tools.process import ProcessTools
from .tools.search import SearchTools
from .transactions import FileTransactionError, FileTransactionTools
from .workflows import WorkflowRunner

logger = logging.getLogger(__name__)


TOOL_DEFINITIONS = [
    {"name": "wb_get_capabilities", "description": "Get WorkspaceBridge capabilities, roots, tools, and limits.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "wb_get_tool_help", "description": "List public tools or return detailed usage, parameters, call templates, and JSON Schema for one tool.", "inputSchema": {"type": "object", "properties": {"tool": {"type": "string", "description": "Exact public wb_* tool name for detailed help."}, "query": {"type": "string", "maxLength": 200, "description": "Case-insensitive catalog search across tool name, category, and description."}, "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 100}}}},
    {"name": "wb_list_audit_events", "description": "List bounded sanitized audit events across requests, tool calls, file changes, deletions, and artifacts.", "inputSchema": {"type": "object", "properties": {"event_types": {"type": "array", "maxItems": 50, "uniqueItems": True, "items": {"type": "string", "enum": list(EVENT_TYPES)}}, "tools": {"type": "array", "maxItems": 50, "uniqueItems": True, "items": {"type": "string"}}, "task_id": {"type": "string"}, "request_id": {"type": "string"}, "root": {"type": "string"}, "path_prefix": {"type": "string"}, "risk_levels": {"type": "array", "maxItems": 50, "uniqueItems": True, "items": {"type": "string", "enum": list(RISK_LEVELS)}}, "errors_only": {"type": "boolean", "default": False}, "since": {"type": "number", "minimum": 0}, "until": {"type": "number", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}, "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0}}}},
    {"name": "wb_get_audit_event", "description": "Get one sanitized audit event by stable event_type:numeric_id identifier.", "inputSchema": {"type": "object", "properties": {"event_id": {"type": "string", "pattern": "^(request|tool_call|file_change|deleted_item|artifact):[0-9]+$"}}, "required": ["event_id"]}},
    {"name": "wb_list_file_changes", "description": "List bounded file-change history by root, path, operation, task, request, or time range.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string"}, "path": {"type": "string"}, "path_prefix": {"type": "string"}, "operations": {"type": "array", "maxItems": 50, "uniqueItems": True, "items": {"type": "string"}}, "task_id": {"type": "string"}, "request_id": {"type": "string"}, "since": {"type": "number", "minimum": 0}, "until": {"type": "number", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}, "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0}}}},
    {"name": "wb_get_task_history", "description": "Get one unified task plus its bounded top-level and child audit timeline and file-change summary.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "event_types": {"type": "array", "maxItems": 50, "uniqueItems": True, "items": {"type": "string", "enum": list(EVENT_TYPES)}}, "until": {"type": "number", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100}, "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0}}, "required": ["task_id"]}},
    {"name": "wb_get_system_info", "description": "Get operating system, CPU, memory, disk, and Python information.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "wb_get_storage_status", "description": "Inspect service-owned state storage and retention candidates without deleting anything.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "wb_cleanup_storage", "description": "Preview or execute fixed-policy cleanup of old WorkspaceBridge state. Dry-run is enabled by default.", "inputSchema": {"type": "object", "properties": {"categories": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "enum": ["jobs", "tasks", "results", "snapshots", "trash", "logs"]}}, "dry_run": {"type": "boolean", "default": True}, "max_items": {"type": "integer", "minimum": 1}}}},
    {"name": "wb_list_recovery_items", "description": "List bounded snapshot and trash recovery items by stable ID, state, path, request, task, or time.", "inputSchema": {"type": "object", "properties": {"item_types": {"type": "array", "minItems": 1, "maxItems": 50, "uniqueItems": True, "items": {"type": "string", "enum": list(RECOVERY_ITEM_TYPES)}, "default": list(RECOVERY_ITEM_TYPES)}, "statuses": {"type": "array", "minItems": 1, "maxItems": 50, "uniqueItems": True, "items": {"type": "string", "enum": list(RECOVERY_STATUSES)}, "default": ["active", "missing"]}, "root": {"type": "string"}, "path": {"type": "string"}, "path_prefix": {"type": "string"}, "task_id": {"type": "string"}, "request_id": {"type": "string"}, "since": {"type": "number", "minimum": 0}, "until": {"type": "number", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}, "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0}}}},
    {"name": "wb_get_recovery_item", "description": "Get one snapshot or trash recovery item by stable snapshot:numeric_id or trash:numeric_id identifier.", "inputSchema": {"type": "object", "properties": {"item_id": {"type": "string", "pattern": "^(snapshot|trash):[0-9]+$"}}, "required": ["item_id"]}},
    {"name": "wb_restore_snapshot", "description": "Preview or restore one recovery file snapshot. Existing targets require an exact current SHA-256 and are safety-snapshotted first.", "inputSchema": {"type": "object", "properties": {"snapshot_id": {"type": "string", "pattern": "^snapshot:[0-9]+$"}, "dry_run": {"type": "boolean", "default": True}, "expected_current_sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"}}, "required": ["snapshot_id"]}},
    {"name": "wb_restore_trash_item", "description": "Preview or restore one recovery trash item to its recorded root-relative path when the destination is absent.", "inputSchema": {"type": "object", "properties": {"trash_id": {"type": "string", "pattern": "^trash:[0-9]+$"}, "dry_run": {"type": "boolean", "default": True}}, "required": ["trash_id"]}},
    {"name": "wb_cleanup_recovery_items", "description": "Preview or permanently clean up to 100 explicitly selected snapshot or trash item IDs.", "inputSchema": {"type": "object", "properties": {"item_ids": {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True, "items": {"type": "string", "pattern": "^(snapshot|trash):[0-9]+$"}}, "dry_run": {"type": "boolean", "default": True}}, "required": ["item_ids"]}},
    {"name": "wb_get_task", "description": "Get one persisted unified task state by task_id.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "wb_list_tasks", "description": "List persisted unified tasks with bounded status and type filters.", "inputSchema": {"type": "object", "properties": {"statuses": {"type": "array", "uniqueItems": True, "items": {"type": "string", "enum": list(TASK_STATUSES)}}, "task_types": {"type": "array", "uniqueItems": True, "items": {"type": "string", "enum": list(TASK_TYPES)}}, "active_only": {"type": "boolean", "default": False}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}}}},
    {"name": "wb_wait_task", "description": "Wait for any unified task to reach a terminal state or for the wait timeout to expire.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "timeout_sec": {"type": "integer", "minimum": 1, "default": 120}}, "required": ["task_id"]}},
    {"name": "wb_cancel_task", "description": "Cancel a unified task when its underlying operation supports cancellation.", "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "wb_read_result", "description": "Read a result manifest or a bounded character slice from one stored result entry.", "inputSchema": {"type": "object", "properties": {"result_ref": {"type": "string"}, "entry": {"type": "string"}, "offset_chars": {"type": "integer", "minimum": 0, "default": 0}, "max_chars": {"type": "integer", "minimum": 1, "default": 10000}}, "required": ["result_ref"]}},
    {"name": "wb_read_result_range", "description": "Read a 1-based inclusive line range from one stored result entry.", "inputSchema": {"type": "object", "properties": {"result_ref": {"type": "string"}, "entry": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1, "default": 1}, "end_line": {"type": "integer", "minimum": 1}, "max_chars": {"type": "integer", "minimum": 1, "default": 10000}}, "required": ["result_ref", "entry"]}},
    {"name": "wb_get_disk_usage", "description": "Get disk usage for a path inside an allowed root.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": "."}}}},
    {"name": "wb_list_processes", "description": "List processes ordered by CPU and memory usage.", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 50}}}},
    {"name": "wb_list_ports", "description": "List local listening TCP and UDP ports.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "wb_list_workflows", "description": "List built-in and reloadable configured workflows with bounded filtering and optional single-workflow details.", "inputSchema": {"type": "object", "properties": {"workflow": {"type": "string"}, "include_details": {"type": "boolean", "default": False}, "include_invalid": {"type": "boolean", "default": True}, "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50}}}},
    {"name": "wb_run_workflow", "description": "Run a built-in workflow or a validated configured workflow with typed inputs.", "inputSchema": {"type": "object", "properties": {"workflow": {"type": "string"}, "inputs": {"type": "object", "description": "Typed inputs declared by a configured workflow."}, "root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "summary"}, "tail_chars": {"type": "integer", "minimum": 1, "default": 4000}, "timeout_sec": {"type": "integer", "minimum": 1, "default": 300}, "run_ruff": {"type": "boolean", "default": True}, "run_pytest": {"type": "boolean", "default": True}, "include_doctor": {"type": "boolean", "default": False}}, "required": ["workflow"]}},
    {"name": "wb_project_context", "description": "Build a bounded live project-context snapshot with a deterministic context version.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "summary"}, "preview_chars": {"type": "integer", "minimum": 1, "maximum": 4000, "default": 1000}, "max_recent_files": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}, "max_structure_entries": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}}}},
    {"name": "wb_batch", "description": "Execute a bounded dependency-aware batch with previous-result references and explicit failure compensation without bypassing validation or audit.", "inputSchema": {"type": "object", "properties": {"mode": {"type": "string", "enum": ["sequential", "parallel"], "default": "sequential"}, "stop_on_error": {"type": "boolean", "default": True}, "return_mode": {"type": "string", "enum": ["summary", "errors", "full"], "default": "summary"}, "operations": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "object", "properties": {"id": {"type": "string"}, "tool": {"type": "string"}, "arguments": {"type": "object", "default": {}, "description": "Tool arguments. Any nested value may be a bounded reference object: {$ref: dependency id, path: [result, ...], optional select, take, or default}."}, "depends_on": {"type": "array", "uniqueItems": True, "items": {"type": "string"}, "default": []}, "on_failure": {"type": "string", "enum": ["inherit", "continue", "stop", "compensate"], "default": "inherit"}, "compensation": {"type": "object", "description": "Explicit best-effort compensation executed only when this operation fails and on_failure=compensate. Sequential mode only.", "properties": {"tool": {"type": "string"}, "arguments": {"type": "object", "default": {}}, "after": {"type": "string", "enum": ["continue", "stop"], "default": "stop"}}, "required": ["tool"]}}, "required": ["id", "tool"]}}}, "required": ["operations"]}},

    {"name": "wb_list_directory", "description": "List directory entries inside an allowed root.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}, "max_entries": {"type": "integer"}}}},
    {"name": "wb_read_file", "description": "Read a text or binary file. Binary data is returned as hexadecimal text.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "wb_read_files", "description": "Read up to 10 files in one request with bounded aggregate output.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "paths": {"type": "array", "minItems": 1, "maxItems": 10, "items": {"type": "string"}}, "max_chars_per_file": {"type": "integer", "minimum": 1}, "max_total_chars": {"type": "integer", "minimum": 1}}, "required": ["paths"]}},
    {"name": "wb_read_file_range", "description": "Read a 1-based inclusive line range from a UTF-8 text file.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1, "default": 1}, "end_line": {"type": "integer", "minimum": 1}, "max_chars": {"type": "integer", "minimum": 1}}, "required": ["path"]}},
    {"name": "wb_write_file", "description": "Atomically write a file, optionally checking its previous SHA-256.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string"}, "content": {"type": "string"}, "encoding": {"type": "string", "enum": ["utf-8", "hex", "base64"], "default": "utf-8"}, "expected_sha256": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "wb_apply_patch", "description": "Apply a unified diff patch to one file.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string"}, "patch_content": {"type": "string"}, "expected_sha256": {"type": "string"}}, "required": ["path", "patch_content"]}},
    {"name": "wb_apply_changes", "description": "Preflight and transactionally apply up to 20 file writes or patches with rollback on failure.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "dry_run": {"type": "boolean", "default": False}, "changes": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "object", "properties": {"id": {"type": "string", "maxLength": 64}, "operation": {"type": "string", "enum": ["write", "patch"]}, "path": {"type": "string"}, "content": {"type": "string"}, "encoding": {"type": "string", "enum": ["utf-8", "hex", "base64"], "default": "utf-8"}, "patch_content": {"type": "string"}, "expected_sha256": {"type": "string"}}, "required": ["operation", "path"]}}}, "required": ["changes"]}},
    {"name": "wb_copy_path", "description": "Copy a file or directory inside one allowed root.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "source": {"type": "string"}, "destination": {"type": "string"}}, "required": ["source", "destination"]}},
    {"name": "wb_move_path", "description": "Move or rename a file or directory inside one allowed root.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "source": {"type": "string"}, "destination": {"type": "string"}}, "required": ["source", "destination"]}},
    {"name": "wb_delete_path", "description": "Delete a path. By default it is moved to recoverable trash.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "wb_restore_deleted", "description": "Restore a path previously moved to WorkspaceBridge trash.", "inputSchema": {"type": "object", "properties": {"original_path": {"type": "string"}}, "required": ["original_path"]}},

    {"name": "wb_find_files", "description": "Find files and directories by name pattern.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "pattern": {"type": "string", "default": "*"}, "path": {"type": "string", "default": ""}, "max_results": {"type": "integer", "default": 200}}}},
    {"name": "wb_search_text", "description": "Search text with optional compact summary or tail output.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "query": {"type": "string"}, "path": {"type": "string", "default": ""}, "max_results": {"type": "integer", "default": 100}, "case_sensitive": {"type": "boolean", "default": False}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "full"}, "tail_results": {"type": "integer", "minimum": 1, "default": 20}}, "required": ["query"]}},
    {"name": "wb_inspect_project", "description": "Inspect a project with optional compact document previews.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "full"}, "preview_chars": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 1000}}}},

    {"name": "wb_run_process", "description": "Run an executable with full, summary, tail, or errors-only output.", "inputSchema": {"type": "object", "properties": {"executable": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}, "default": []}, "root": {"type": "string", "default": "workspace"}, "cwd": {"type": "string", "default": ""}, "timeout_sec": {"type": "integer", "default": 120}, "env": {"type": "object"}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "full"}, "tail_chars": {"type": "integer", "minimum": 1, "default": 4000}}, "required": ["executable"]}},
    {"name": "wb_run_shell", "description": "Run an audited shell command with compact output options.", "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}, "root": {"type": "string", "default": "workspace"}, "cwd": {"type": "string", "default": ""}, "timeout_sec": {"type": "integer", "default": 120}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "full"}, "tail_chars": {"type": "integer", "minimum": 1, "default": 4000}}, "required": ["command"]}},
    {"name": "wb_start_job", "description": "Start a long-running background job. Command may be a shell string or an object with executable and args.", "inputSchema": {"type": "object", "properties": {"command": {}, "root": {"type": "string", "default": "workspace"}, "cwd": {"type": "string", "default": ""}, "timeout_sec": {"type": "integer"}, "env": {"type": "object"}}, "required": ["command"]}},
    {"name": "wb_get_job_status", "description": "Get background job status.", "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
    {"name": "wb_wait_job", "description": "Wait for a background job to finish or for the wait timeout to expire.", "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}, "timeout_sec": {"type": "integer", "minimum": 1, "default": 120}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "summary"}, "tail_chars": {"type": "integer", "minimum": 1, "default": 4000}}, "required": ["job_id"]}},
    {"name": "wb_read_job_log", "description": "Read captured stdout and stderr for a background job.", "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
    {"name": "wb_stop_job", "description": "Stop a queued or running background job and its process tree.", "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},

    {"name": "wb_git_status", "description": "Read Git working-tree status. The path may be inside a repository.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}}}},
    {"name": "wb_git_diff", "description": "Read Git diff with full, summary, tail, or errors-only output.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}, "staged": {"type": "boolean", "default": False}, "file_path": {"type": "string"}, "return_mode": {"type": "string", "enum": ["full", "summary", "tail", "errors"], "default": "full"}, "tail_chars": {"type": "integer", "minimum": 1, "default": 4000}}}},
    {"name": "wb_git_log", "description": "Read recent Git commit history.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "path": {"type": "string", "default": ""}, "max_count": {"type": "integer", "default": 20}}}},

    {"name": "wb_create_archive", "description": "Create a ZIP, TAR, or TAR.GZ artifact from workspace paths.", "inputSchema": {"type": "object", "properties": {"root": {"type": "string", "default": "workspace"}, "paths": {"type": "array", "items": {"type": "string"}}, "format": {"type": "string", "enum": ["zip", "tar", "tar.gz"], "default": "zip"}, "archive_name": {"type": "string"}}, "required": ["paths"]}},
    {"name": "wb_extract_archive", "description": "Safely extract a WorkspaceBridge artifact into an allowed root.", "inputSchema": {"type": "object", "properties": {"artifact_name": {"type": "string"}, "root": {"type": "string", "default": "workspace"}, "destination": {"type": "string", "default": ""}}, "required": ["artifact_name"]}},
    {"name": "wb_list_artifacts", "description": "List generated archive artifacts.", "inputSchema": {"type": "object", "properties": {}}},
]

TOOL_NAMES = [item["name"] for item in TOOL_DEFINITIONS]

TRACKED_TASK_TOOLS = {
    "wb_run_process": "process",
    "wb_run_shell": "shell",
    "wb_start_job": "job",
    "wb_run_workflow": "workflow",
    "wb_batch": "batch",
    "wb_apply_changes": "transaction",
    "wb_cleanup_storage": "maintenance",
    "wb_cleanup_recovery_items": "maintenance",
}


class WorkspaceBridgeServer:
    def __init__(self, config: Config):
        self.config = config
        self.audit = AuditLogger(config.state.database)
        self.guard = PathGuard(config)
        self.result_store = ResultStore(config, self.audit)
        self.file_tools = FileTools(config, self.audit)
        self.search_tools = SearchTools(config, self.audit, self.result_store)
        self.process_tools = ProcessTools(config, self.audit, self.result_store)
        self.git_tools = GitTools(config, self.audit, self.result_store)
        self.archive_tools = ArchiveTools(config, self.audit)
        self.project_context_tools = ProjectContextTools(config, self.audit)
        self.transaction_tools = FileTransactionTools(config, self.audit)
        self.job_manager = JobManager(
            job_dir=config.state.job_dir,
            max_parallel=config.execution.max_parallel_jobs,
            max_timeout=config.execution.max_timeout_sec,
            max_stdout=config.execution.max_stdout_chars,
            max_stderr=config.execution.max_stderr_chars,
            kill_tree=config.execution.kill_process_tree_on_timeout,
        )
        self.task_manager = TaskManager(
            config.state.task_dir, self.job_manager, config.execution.max_timeout_sec
        )
        self.storage_manager = StorageManager(
            config, self.audit, self.job_manager, self.task_manager
        )
        self.audit_history = AuditHistoryTools(self.audit, self.task_manager)
        self.recovery_manager = RecoveryManager(config, self.audit, self.task_manager)
        batch_allowed_tools = set(TOOL_NAMES) - {
            "wb_batch", "wb_wait_job", "wb_run_workflow", "wb_apply_changes",
            "wb_cleanup_storage", "wb_cleanup_recovery_items", "wb_wait_task", "wb_cancel_task",
        }
        self.batch_executor = BatchExecutor(
            dispatch=self.dispatch,
            allowed_tools=batch_allowed_tools,
            max_parallel=config.execution.max_parallel_jobs,
            max_output_chars=config.execution.max_stdout_chars,
        )
        self.tool_help = ToolHelpCatalog(TOOL_DEFINITIONS, self.audit)
        self.workflow_runner = WorkflowRunner(config, self.audit, self.dispatch)
        self.configured_workflows = ConfiguredWorkflowManager(
            config,
            self.audit,
            self.batch_executor,
            batch_allowed_tools,
            WorkflowRunner.WORKFLOW_NAMES,
        )

    @staticmethod
    def _ok(
        operation: str, result: Any, request_id: str, duration_ms: int, task_id: str | None = None
    ) -> dict:
        response = {
            "ok": True,
            "operation": operation,
            "request_id": request_id,
            "duration_ms": duration_ms,
            "result": result,
            "warnings": [],
            "errors": [],
        }
        if task_id:
            response["task_id"] = task_id
        return response

    @staticmethod
    def _error(
        operation: str, code: ErrorCode, message: str, request_id: str, duration_ms: int,
        task_id: str | None = None,
    ) -> dict:
        response = {
            "ok": False,
            "operation": operation,
            "request_id": request_id,
            "duration_ms": duration_ms,
            "result": None,
            "warnings": [],
            "errors": [{"code": code.value, "message": message}],
        }
        if task_id:
            response["task_id"] = task_id
        return response

    def dispatch(self, request_id: str, tool_name: str, params: dict) -> dict:
        started = time.time()
        task_id = None
        try:
            self.audit.log_request(
                request_id, tool_name, self._request_audit_params(tool_name, params)
            )
            if self._should_track_task(request_id, tool_name):
                task_type = TRACKED_TASK_TOOLS[tool_name]
                task_id = self.task_manager.create(
                    task_type,
                    tool_name,
                    request_id,
                    status="queued" if task_type == "job" else "running",
                    phase="queued" if task_type == "job" else "executing",
                    cancel_supported=task_type == "job",
                    metadata=self._task_metadata(tool_name, params),
                )
            root = params.get("root", "workspace")

            if tool_name == "wb_get_capabilities":
                result = self._capabilities()
            elif tool_name == "wb_get_tool_help":
                result = self.tool_help.get_help(
                    request_id,
                    params.get("tool"),
                    params.get("query"),
                    params.get("limit", 100),
                )
            elif tool_name == "wb_list_audit_events":
                result = self.audit_history.list_audit_events(
                    request_id,
                    event_types=params.get("event_types"),
                    tools=params.get("tools"),
                    task_id=params.get("task_id"),
                    request_id=params.get("request_id"),
                    root=params.get("root"),
                    path_prefix=params.get("path_prefix"),
                    risk_levels=params.get("risk_levels"),
                    errors_only=params.get("errors_only", False),
                    since=params.get("since"),
                    until=params.get("until"),
                    limit=params.get("limit", 50),
                    offset=params.get("offset", 0),
                )
            elif tool_name == "wb_get_audit_event":
                result = self.audit_history.get_audit_event(
                    request_id, params["event_id"]
                )
            elif tool_name == "wb_list_file_changes":
                result = self.audit_history.list_file_changes(
                    request_id,
                    root=params.get("root"),
                    path=params.get("path"),
                    path_prefix=params.get("path_prefix"),
                    operations=params.get("operations"),
                    task_id=params.get("task_id"),
                    request_id=params.get("request_id"),
                    since=params.get("since"),
                    until=params.get("until"),
                    limit=params.get("limit", 50),
                    offset=params.get("offset", 0),
                )
            elif tool_name == "wb_get_task_history":
                result = self.audit_history.get_task_history(
                    request_id,
                    params["task_id"],
                    event_types=params.get("event_types"),
                    until=params.get("until"),
                    limit=params.get("limit", 100),
                    offset=params.get("offset", 0),
                )
            elif tool_name == "wb_get_system_info":
                result = self._system_info()
            elif tool_name == "wb_get_storage_status":
                result = self.storage_manager.get_status(request_id)
            elif tool_name == "wb_cleanup_storage":
                result = self.storage_manager.cleanup(
                    request_id,
                    params.get("categories"),
                    params.get("dry_run", True),
                    params.get("max_items"),
                )
            elif tool_name == "wb_list_recovery_items":
                result = self.recovery_manager.list_items(
                    request_id,
                    item_types=params.get("item_types"),
                    statuses=params.get("statuses"),
                    root=params.get("root"),
                    path=params.get("path"),
                    path_prefix=params.get("path_prefix"),
                    task_id=params.get("task_id"),
                    request_id=params.get("request_id"),
                    since=params.get("since"),
                    until=params.get("until"),
                    limit=params.get("limit", 50),
                    offset=params.get("offset", 0),
                )
            elif tool_name == "wb_get_recovery_item":
                result = self.recovery_manager.get_item(request_id, params["item_id"])
            elif tool_name == "wb_restore_snapshot":
                result = self.recovery_manager.restore_snapshot(
                    request_id,
                    params["snapshot_id"],
                    dry_run=params.get("dry_run", True),
                    expected_current_sha256=params.get("expected_current_sha256"),
                )
            elif tool_name == "wb_restore_trash_item":
                result = self.recovery_manager.restore_trash_item(
                    request_id,
                    params["trash_id"],
                    dry_run=params.get("dry_run", True),
                )
            elif tool_name == "wb_cleanup_recovery_items":
                result = self.recovery_manager.cleanup_items(
                    request_id,
                    params["item_ids"],
                    dry_run=params.get("dry_run", True),
                )
            elif tool_name == "wb_get_task":
                result = self.task_manager.get_task(params["task_id"])
            elif tool_name == "wb_list_tasks":
                result = self.task_manager.list_tasks(
                    statuses=params.get("statuses"),
                    task_types=params.get("task_types"),
                    active_only=params.get("active_only", False),
                    limit=params.get("limit", 50),
                )
            elif tool_name == "wb_wait_task":
                result = self.task_manager.wait_task(
                    params["task_id"], params.get("timeout_sec", 120)
                )
            elif tool_name == "wb_cancel_task":
                result = self.task_manager.cancel_task(params["task_id"])
            elif tool_name == "wb_read_result":
                result = self.result_store.read_result(
                    request_id, params["result_ref"], params.get("entry"),
                    params.get("offset_chars", 0), params.get("max_chars", 10000),
                )
            elif tool_name == "wb_read_result_range":
                result = self.result_store.read_result_range(
                    request_id, params["result_ref"], params["entry"],
                    params.get("start_line", 1), params.get("end_line"),
                    params.get("max_chars", 10000),
                )
            elif tool_name == "wb_get_disk_usage":
                result = self._disk_usage(root, params.get("path", "."))
            elif tool_name == "wb_list_processes":
                result = self._list_processes(params.get("limit", 50))
            elif tool_name == "wb_list_ports":
                result = self._list_ports()
            elif tool_name == "wb_batch":
                result = self.batch_executor.execute(request_id, params)
            elif tool_name == "wb_list_workflows":
                result = self.configured_workflows.list_workflows(
                    request_id,
                    params.get("include_invalid", True),
                    params.get("workflow"),
                    params.get("include_details", False),
                    params.get("limit", 50),
                )
            elif tool_name == "wb_run_workflow":
                if params.get("workflow") in WorkflowRunner.WORKFLOW_NAMES:
                    if "inputs" in params:
                        raise ValueError("built-in workflows do not accept inputs")
                    result = self.workflow_runner.run(request_id, params)
                else:
                    result = self.configured_workflows.run(request_id, params)
            elif tool_name == "wb_project_context":
                result = self.project_context_tools.project_context(
                    request_id, root, params.get("path", ""),
                    params.get("return_mode", "summary"),
                    params.get("preview_chars", 1000),
                    params.get("max_recent_files", 20),
                    params.get("max_structure_entries", 100),
                )
            elif tool_name == "wb_list_directory":
                result = self.file_tools.list_directory(request_id, root, params.get("path", ""), params.get("max_entries"))
            elif tool_name == "wb_read_file":
                result = self.file_tools.read_file(request_id, root, params["path"])
            elif tool_name == "wb_read_files":
                result = self.file_tools.read_files(request_id, root, params["paths"], params.get("max_chars_per_file"), params.get("max_total_chars"))
            elif tool_name == "wb_read_file_range":
                result = self.file_tools.read_file_range(request_id, root, params["path"], params.get("start_line", 1), params.get("end_line"), params.get("max_chars"))
            elif tool_name == "wb_write_file":
                result = self.file_tools.write_file(request_id, root, params["path"], params["content"], params.get("encoding", "utf-8"), params.get("expected_sha256", ""))
            elif tool_name == "wb_apply_patch":
                result = self.file_tools.apply_patch(request_id, root, params["path"], params["patch_content"], params.get("expected_sha256", ""))
            elif tool_name == "wb_apply_changes":
                result = self.transaction_tools.apply_changes(
                    request_id, root, params["changes"], params.get("dry_run", False)
                )
            elif tool_name == "wb_copy_path":
                result = self.file_tools.copy_path(request_id, root, params["source"], params["destination"])
            elif tool_name == "wb_move_path":
                result = self.file_tools.move_path(request_id, root, params["source"], params["destination"])
            elif tool_name == "wb_delete_path":
                result = self.file_tools.delete_path(request_id, root, params["path"])
            elif tool_name == "wb_restore_deleted":
                result = self.file_tools.restore_deleted(request_id, params["original_path"])
            elif tool_name == "wb_find_files":
                result = self.search_tools.find_files(request_id, root, params.get("pattern", "*"), params.get("path", ""), params.get("max_results", 200))
            elif tool_name == "wb_search_text":
                result = self.search_tools.search_text(request_id, root, params["query"], params.get("path", ""), params.get("max_results", 100), params.get("case_sensitive", False), params.get("return_mode", "full"), params.get("tail_results", 20))
            elif tool_name == "wb_inspect_project":
                result = self.search_tools.inspect_project(request_id, root, params.get("path", ""), params.get("return_mode", "full"), params.get("preview_chars", 1000))
            elif tool_name == "wb_run_process":
                result = self.process_tools.run_process(request_id, params["executable"], params.get("args", []), root, params.get("cwd", ""), params.get("timeout_sec", 120), params.get("env"), params.get("return_mode", "full"), params.get("tail_chars", 4000))
            elif tool_name == "wb_run_shell":
                result = self.process_tools.run_shell(request_id, params["command"], root, params.get("cwd", ""), params.get("timeout_sec", 120), params.get("return_mode", "full"), params.get("tail_chars", 4000))
            elif tool_name == "wb_start_job":
                result = self._start_job(params, task_id)
            elif tool_name == "wb_get_job_status":
                job = self.job_manager.get_status(params["job_id"])
                if job is None:
                    raise ValueError(f"Job not found: {params['job_id']}")
                result = job.model_dump()
            elif tool_name == "wb_wait_job":
                result = self.job_manager.wait_job(
                    params["job_id"],
                    params.get("timeout_sec", 120),
                    params.get("return_mode", "summary"),
                    params.get("tail_chars", 4000),
                )
                if result is None:
                    raise ValueError(f"Job not found: {params['job_id']}")
                self._attach_job_result_reference(
                    request_id, params["job_id"], result, logs_omitted=True
                )
            elif tool_name == "wb_read_job_log":
                result = self.job_manager.read_log(params["job_id"])
                if result is None:
                    raise ValueError(f"Job not found: {params['job_id']}")
                self._attach_job_result_reference(request_id, params["job_id"], result)
            elif tool_name == "wb_stop_job":
                if not self.job_manager.stop_job(params["job_id"]):
                    raise ValueError(f"Cannot stop job: {params['job_id']}")
                result = {"job_id": params["job_id"], "status": JobStatus.CANCELLED.value}
            elif tool_name == "wb_git_status":
                result = self.git_tools.git_status(request_id, root, params.get("path", ""))
            elif tool_name == "wb_git_diff":
                result = self.git_tools.git_diff(request_id, root, params.get("path", ""), params.get("staged", False), params.get("file_path"), params.get("return_mode", "full"), params.get("tail_chars", 4000))
            elif tool_name == "wb_git_log":
                result = self.git_tools.git_log(request_id, root, params.get("path", ""), params.get("max_count", 20))
            elif tool_name == "wb_create_archive":
                result = self.archive_tools.create_archive(request_id, root, params["paths"], params.get("format", "zip"), params.get("archive_name"))
            elif tool_name == "wb_extract_archive":
                result = self.archive_tools.extract_archive(request_id, params["artifact_name"], root, params.get("destination", ""))
            elif tool_name == "wb_list_artifacts":
                result = self.archive_tools.list_artifacts(request_id)
            else:
                raise ValueError(f"Unknown tool: {tool_name}")

            if task_id:
                if tool_name == "wb_start_job":
                    self.task_manager.bind_source(
                        task_id,
                        result["job_id"],
                        {"job_id": result["job_id"], "status": result["status"]},
                    )
                    self.job_manager.set_task_id(result["job_id"], task_id)
                    self.task_manager.sync_job(task_id)
                else:
                    self.task_manager.complete_from_result(task_id, tool_name, result)
                if isinstance(result, dict):
                    result.setdefault("task_id", task_id)
            return self._ok(
                tool_name, result, request_id, int((time.time() - started) * 1000), task_id
            )
        except FileTransactionError as exc:
            self.task_manager.fail(task_id, str(exc))
            duration_ms = int((time.time() - started) * 1000)
            self._audit_failed_call(
                request_id, tool_name, params, ErrorCode.TRANSACTION_FAILED, duration_ms
            )
            return self._error(
                tool_name, ErrorCode.TRANSACTION_FAILED, str(exc), request_id,
                duration_ms, task_id,
            )
        except AuditEventNotFound as exc:
            duration_ms = int((time.time() - started) * 1000)
            self._audit_failed_call(
                request_id, tool_name, params, ErrorCode.AUDIT_EVENT_NOT_FOUND, duration_ms
            )
            return self._error(
                tool_name, ErrorCode.AUDIT_EVENT_NOT_FOUND, str(exc), request_id,
                duration_ms, task_id,
            )
        except RecoveryItemNotFound as exc:
            duration_ms = int((time.time() - started) * 1000)
            self._audit_failed_call(
                request_id, tool_name, params, ErrorCode.RECOVERY_ITEM_NOT_FOUND, duration_ms
            )
            return self._error(
                tool_name, ErrorCode.RECOVERY_ITEM_NOT_FOUND, str(exc), request_id,
                duration_ms, task_id,
            )
        except ValueError as exc:
            message = str(exc)
            self.task_manager.fail(task_id, message)
            lowered = message.lower()
            if "task not found" in lowered:
                code = ErrorCode.TASK_NOT_FOUND
            elif "escape" in lowered or "traversal" in lowered:
                code = ErrorCode.PATH_ESCAPE
            elif (
                "unknown root" in lowered
                or "not allowed" in lowered
                or "not writable" in lowered
            ):
                code = ErrorCode.PATH_NOT_ALLOWED
            elif "not found" in lowered or "does not exist" in lowered or "not a file" in lowered or "cannot stop job" in lowered:
                code = ErrorCode.PATH_NOT_FOUND
            elif "too large" in lowered or "exceeds" in lowered:
                code = ErrorCode.FILE_TOO_LARGE
            elif "rejected" in lowered or "dangerous" in lowered:
                code = ErrorCode.DANGEROUS_COMMAND
            elif "conflict" in lowered or "sha256" in lowered:
                code = ErrorCode.FILE_CONFLICT
            elif "shell execution is disabled" in lowered:
                code = ErrorCode.PATH_NOT_ALLOWED
            elif "disabled" in lowered:
                code = ErrorCode.GIT_DISABLED
            else:
                code = ErrorCode.INVALID_PARAMS
            duration_ms = int((time.time() - started) * 1000)
            self._audit_failed_call(request_id, tool_name, params, code, duration_ms)
            return self._error(
                tool_name, code, message, request_id, duration_ms, task_id
            )
        except Exception as exc:
            logger.exception("Tool failed: %s", tool_name)
            self.task_manager.fail(task_id, str(exc))
            duration_ms = int((time.time() - started) * 1000)
            self._audit_failed_call(
                request_id, tool_name, params, ErrorCode.INTERNAL_ERROR, duration_ms
            )
            return self._error(
                tool_name, ErrorCode.INTERNAL_ERROR, str(exc), request_id,
                duration_ms, task_id,
            )

    def _audit_failed_call(
        self,
        request_id: str,
        tool_name: str,
        params: dict,
        error_code: ErrorCode,
        duration_ms: int,
    ) -> None:
        root = params.get("root") if isinstance(params.get("root"), str) else None
        relative_path = None
        for key in ("path", "cwd", "destination", "source"):
            if isinstance(params.get(key), str):
                relative_path = params[key]
                break
        try:
            self.audit.log_tool_failure_if_absent(
                request_id,
                tool_name,
                root=root,
                relative_path=relative_path,
                risk_level=self._tool_risk_level(tool_name),
                error_code=error_code.value,
                duration_ms=duration_ms,
            )
        except Exception:
            logger.exception("Failed to record audit failure for %s", tool_name)

    @staticmethod
    def _tool_risk_level(tool_name: str) -> str:
        if tool_name in {
            "wb_delete_path",
            "wb_restore_deleted",
            "wb_stop_job",
            "wb_run_shell",
            "wb_apply_changes",
            "wb_cleanup_storage",
            "wb_restore_snapshot",
            "wb_restore_trash_item",
            "wb_cleanup_recovery_items",
        }:
            return "high"
        if tool_name in {
            "wb_write_file",
            "wb_apply_patch",
            "wb_copy_path",
            "wb_move_path",
            "wb_extract_archive",
            "wb_run_process",
            "wb_start_job",
        }:
            return "medium"
        return "low"

    def _capabilities(self) -> dict:
        return {
            "name": "WorkspaceBridge",
            "version": __version__,
            "roots": self.guard.get_allowed_roots(),
            "git_enabled": self.config.git.enabled,
            "shell_enabled": self.config.policy.shell_enabled,
            "shell_path": self.config.execution.default_shell,
            "remote_workers": False,
            "agent_execution": False,
            "public_file_transfer": False,
            "workflows": [
                *WorkflowRunner.WORKFLOW_NAMES,
                *self.configured_workflows.enabled_names(),
            ],
            "workflow_catalog": self.configured_workflows.capability_summary(),
            "task_model": {
                "statuses": list(TASK_STATUSES),
                "types": list(TASK_TYPES),
                "tracked_tools": sorted(TRACKED_TASK_TOOLS),
                "persistent": True,
                "max_list_tasks": TaskManager.MAX_LIST_TASKS,
            },
            "compact_output": {
                "return_modes": list(RETURN_MODES),
                "default": "full",
                "tools": [
                    "wb_run_process",
                    "wb_run_shell",
                    "wb_search_text",
                    "wb_inspect_project",
                    "wb_git_diff",
                    "wb_run_workflow",
                    "wb_project_context",
                ],
            },
            "tools": TOOL_NAMES,
            "tool_help": {
                "tool": "wb_get_tool_help",
                "mcp_discovery_method": "tools/list",
                "catalog_search": True,
                "exact_tool_details": True,
            },
            "audit_history": {
                "event_types": list(EVENT_TYPES),
                "risk_levels": list(RISK_LEVELS),
                "max_limit": AuditHistoryTools.MAX_LIMIT,
                "max_offset": AuditHistoryTools.MAX_OFFSET,
                "request_values_redacted": True,
                "internal_storage_paths_hidden": True,
            },
            "recovery_management": {
                "item_types": list(RECOVERY_ITEM_TYPES),
                "statuses": list(RECOVERY_STATUSES),
                "max_limit": RecoveryManager.MAX_LIMIT,
                "max_offset": RecoveryManager.MAX_OFFSET,
                "max_cleanup_items": RecoveryManager.MAX_CLEANUP_ITEMS,
                "dry_run_by_default": True,
                "internal_storage_paths_hidden": True,
            },
            "storage_retention": {
                "enabled": self.config.retention.enabled,
                "categories": list(STORAGE_CATEGORIES),
                "days": {
                    category: getattr(self.config.retention, f"{category}_days")
                    for category in STORAGE_CATEGORIES
                },
            },
            "limits": {
                "max_read_file_mb": self.config.limits.max_read_file_mb,
                "max_write_file_mb": self.config.limits.max_write_file_mb,
                "max_archive_mb": self.config.limits.max_archive_mb,
                "max_directory_entries": self.config.limits.max_directory_entries,
                "max_result_mb": self.config.limits.max_result_mb,
                "max_timeout_sec": self.config.execution.max_timeout_sec,
                "max_stdout_chars": self.config.execution.max_stdout_chars,
                "max_parallel_jobs": self.config.execution.max_parallel_jobs,
                "max_wait_job_sec": self.config.execution.max_timeout_sec,
                "max_batch_operations": BatchExecutor.MAX_OPERATIONS,
                "max_read_files": FileTools.MAX_MULTI_READ_FILES,
                "max_apply_changes": FileTransactionTools.MAX_CHANGES,
                "max_transaction_mb": FileTransactionTools.MAX_TOTAL_MB,
                "max_cleanup_items": self.config.retention.max_cleanup_items,
                "snapshot_before_write": self.config.policy.snapshot_before_write,
                "trash_instead_of_delete": self.config.policy.trash_instead_of_delete,
            },
        }

    @staticmethod
    def _request_audit_params(tool_name: str, params: dict) -> dict:
        if tool_name != "wb_run_workflow" or not isinstance(params.get("inputs"), dict):
            return params
        safe = dict(params)
        input_names = sorted(str(name) for name in params["inputs"])
        safe["inputs"] = {
            "count": len(input_names),
            "names": input_names[:100],
            "values_redacted": True,
        }
        return safe

    @staticmethod
    def _should_track_task(request_id: str, tool_name: str) -> bool:
        return ":" not in request_id and tool_name in TRACKED_TASK_TOOLS

    @staticmethod
    def _task_metadata(tool_name: str, params: dict) -> dict:
        metadata = {"tool": tool_name}
        for key in ("root", "cwd", "path", "workflow", "mode", "dry_run"):
            if key in params and isinstance(params[key], (str, bool, int, float)):
                metadata[key] = params[key]
        if tool_name == "wb_batch" and isinstance(params.get("operations"), list):
            metadata["operation_count"] = len(params["operations"])
        if tool_name == "wb_apply_changes" and isinstance(params.get("changes"), list):
            metadata["change_count"] = len(params["changes"])
        return metadata

    def _system_info(self) -> dict:
        first_root = self.config.roots[0].path
        usage = psutil.disk_usage(first_root)
        memory = psutil.virtual_memory()
        return {
            "hostname": platform.node(),
            "os": f"{platform.system()} {platform.release()}",
            "kernel": platform.version(),
            "arch": platform.machine(),
            "cpu_count": psutil.cpu_count(),
            "memory_total_mb": int(memory.total / 1024 / 1024),
            "memory_available_mb": int(memory.available / 1024 / 1024),
            "disk_total_gb": round(usage.total / 1024 ** 3, 1),
            "disk_free_gb": round(usage.free / 1024 ** 3, 1),
            "python_version": sys.version,
        }

    def _disk_usage(self, root: str, relative_path: str) -> dict:
        resolved = self.guard.resolve(root, relative_path)
        target = resolved if os.path.exists(resolved) else str(Path(resolved).parent)
        usage = psutil.disk_usage(target)
        return {
            "path": resolved,
            "total_gb": round(usage.total / 1024 ** 3, 1),
            "used_gb": round(usage.used / 1024 ** 3, 1),
            "free_gb": round(usage.free / 1024 ** 3, 1),
            "percent": usage.percent,
        }

    @staticmethod
    def _list_processes(limit: int) -> dict:
        processes = []
        for process in psutil.process_iter(["pid", "name", "username", "cpu_percent", "memory_percent"]):
            try:
                info = process.info
                info["cpu_percent"] = round(info.get("cpu_percent") or 0, 1)
                info["memory_percent"] = round(info.get("memory_percent") or 0, 1)
                processes.append(info)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        processes.sort(key=lambda item: (item["cpu_percent"], item["memory_percent"]), reverse=True)
        requested = min(max(1, int(limit)), 200)
        return {"processes": processes[:requested], "count": len(processes)}

    @staticmethod
    def _list_ports() -> dict:
        rows = []
        for connection in psutil.net_connections(kind="inet"):
            if connection.status != psutil.CONN_LISTEN and connection.type != 2:
                continue
            address = connection.laddr
            if not address:
                continue
            process_name = None
            if connection.pid:
                try:
                    process_name = psutil.Process(connection.pid).name()
                except psutil.Error:
                    pass
            rows.append({
                "protocol": "tcp" if connection.type == 1 else "udp",
                "host": address.ip,
                "port": address.port,
                "pid": connection.pid,
                "process": process_name,
            })
        rows.sort(key=lambda row: (row["port"], row["protocol"], row["host"]))
        return {"ports": rows, "count": len(rows)}

    def _attach_job_result_reference(
        self,
        request_id: str,
        job_id: str,
        result: dict,
        logs_omitted: bool = False,
    ) -> None:
        source = self.job_manager.read_log_source(job_id)
        if source is None:
            return
        existing_ref = source.get("result_ref")
        if existing_ref:
            try:
                existing = self.result_store.reference_info(existing_ref)
            except ValueError:
                existing = None
            if existing:
                result["result_ref"] = existing["result_ref"]
                result["result_entries"] = [
                    item["name"] for item in existing["entries"]
                ]
                result["result_storage_truncated"] = existing["storage_truncated"]
                return
        stdout = source.get("stdout", "")
        stderr = source.get("stderr", "")
        if len(stdout) + len(stderr) < 1000:
            return
        logs = result.get("logs") if isinstance(result.get("logs"), dict) else result
        incomplete = (
            logs_omitted
            or bool(logs.get("stdout_truncated"))
            or bool(logs.get("stderr_truncated"))
            or result.get("return_mode") in {"summary", "errors", "tail"}
        )
        if not incomplete:
            return
        created = self.result_store.create(
            request_id,
            "wb_job_log",
            {"stdout": stdout, "stderr": stderr},
            metadata={
                "job_id": job_id,
                "status": str(source.get("status", "")),
            },
        )
        if created:
            result["result_ref"] = created["result_ref"]
            result["result_entries"] = [item["name"] for item in created["entries"]]
            result["result_storage_truncated"] = created["storage_truncated"]
            self.job_manager.set_result_ref(job_id, created["result_ref"])

    def _start_job(self, params: dict, task_id: str | None = None) -> dict:
        root = params.get("root", "workspace")
        command = params["command"]
        if isinstance(command, str):
            self.process_tools.require_shell_allowed(root)
            allowed, reason = audit_command(command)
            if not allowed:
                raise ValueError(f"Command rejected: {reason}")
            shell = self.config.execution.default_shell
            shell_name = Path(shell).name.lower()
            if shell_name in {"cmd", "cmd.exe"}:
                cmd = [shell, "/d", "/s", "/c", command]
            elif shell_name in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
                cmd = [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command]
            else:
                cmd = [shell, "-lc", command]
        elif isinstance(command, dict) and isinstance(command.get("executable"), str):
            self.process_tools.require_process_allowed(root)
            args = command.get("args", [])
            if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
                raise ValueError("command.args must be an array of strings")
            cmd = [command["executable"], *args]
        else:
            raise ValueError("command must be a shell string or {executable, args}")

        work_dir = self.guard.resolve(root, params.get("cwd", "") or ".")
        environment = self.process_tools._environment(work_dir, params.get("env"))
        job_id = self.job_manager.start_job(
            cmd, root=root, cwd=work_dir, env=environment,
            timeout_sec=params.get("timeout_sec"),
            task_id=task_id,
        )
        return {
            "job_id": job_id,
            "task_id": task_id,
            "status": JobStatus.QUEUED.value,
        }


def create_server(config: Config) -> Server:
    bridge = WorkspaceBridgeServer(config)
    server = Server("workspace-bridge")

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [Tool(**definition) for definition in TOOL_DEFINITIONS]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[TextContent]:
        request_id = f"req_{uuid.uuid4().hex[:12]}"
        if name in {
            "wb_wait_job", "wb_run_workflow", "wb_project_context", "wb_apply_changes",
            "wb_read_result", "wb_read_result_range", "wb_get_storage_status",
            "wb_cleanup_storage"
        }:
            result = await asyncio.to_thread(bridge.dispatch, request_id, name, arguments or {})
        else:
            result = bridge.dispatch(request_id, name, arguments or {})
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False, indent=2, default=str))]

    return server


def readiness_checks(config: Config) -> dict[str, bool]:
    pid_file = Path(config.state.pid_file)
    try:
        pid_matches = int(pid_file.read_text(encoding="ascii").strip()) == os.getpid()
    except (OSError, ValueError):
        pid_matches = False

    state_directories = (
        Path(config.state.artifact_dir),
        Path(config.state.trash_dir),
        Path(config.state.job_dir),
        Path(config.state.task_dir),
        Path(config.state.result_dir),
        Path(config.state.log_dir),
    )
    roots_ready = all(Path(root.path).is_dir() for root in config.roots)
    state_ready = all(path.is_dir() for path in state_directories)
    database_ready = False
    database_path = Path(config.state.database)
    if database_path.is_file():
        try:
            with sqlite3.connect(database_path, timeout=1) as connection:
                connection.execute("SELECT 1").fetchone()
            database_ready = True
        except sqlite3.Error:
            database_ready = False
    return {
        "pid_file": pid_matches,
        "database": database_ready,
        "state_directories": state_ready,
        "roots": roots_ready,
    }


class HealthMiddleware:
    def __init__(self, app: Any, config: Config):
        self.app = app
        self.config = config

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path == "/healthz":
                await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
                await send({"type": "http.response.body", "body": b"ok"})
                return
            if path == "/readyz":
                checks = readiness_checks(self.config)
                ready = all(checks.values())
                body = b"ready" if ready else json.dumps({"ready": False, "checks": checks}).encode("utf-8")
                content_type = b"text/plain; charset=utf-8" if ready else b"application/json; charset=utf-8"
                await send({"type": "http.response.start", "status": 200 if ready else 503, "headers": [(b"content-type", content_type)]})
                await send({"type": "http.response.body", "body": body})
                return
            if path == "/.well-known/oauth-protected-resource/mcp":
                body = json.dumps({
                    "resource": f"http://{self.config.server.host}:{self.config.server.port}/mcp",
                    "authorization_servers": [],
                }).encode("utf-8")
                await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


async def serve(config: Config) -> None:
    import uvicorn
    from mcp.server.fastmcp.server import StreamableHTTPASGIApp
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    mcp_server = create_server(config)
    session_manager = StreamableHTTPSessionManager(app=mcp_server, json_response=True, stateless=True)
    app = HealthMiddleware(StreamableHTTPASGIApp(session_manager), config)
    uvicorn_config = uvicorn.Config(app, host=config.server.host, port=config.server.port, log_level=config.server.log_level)
    uvicorn_server = uvicorn.Server(uvicorn_config)

    Path(config.state.pid_file).write_text(str(os.getpid()), encoding="ascii")
    logger.info("WorkspaceBridge listening on http://%s:%s/mcp", config.server.host, config.server.port)
    try:
        async with session_manager.run():
            await uvicorn_server.serve()
    finally:
        try:
            Path(config.state.pid_file).unlink(missing_ok=True)
        except OSError:
            pass


def configure_logging(config: Config) -> None:
    Path(config.state.log_dir).mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=getattr(logging, config.server.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(Path(config.state.log_dir) / "workspace-bridge.log", encoding="utf-8"),
            logging.StreamHandler(sys.stderr),
        ],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WorkspaceBridge MCP Server")
    parser.add_argument("--config", default=os.environ.get("WORKSPACE_BRIDGE_CONFIG", "config/workspace-bridge.toml"))
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    arguments = parser.parse_args(argv)

    config = load_config(arguments.config)
    if arguments.host:
        config.server.host = arguments.host
    if arguments.port:
        config.server.port = arguments.port
    configure_logging(config)
    asyncio.run(serve(config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
