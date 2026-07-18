"""Shared response and job schemas for WorkspaceBridge."""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class ErrorCode(str, Enum):
    OK = "OK"
    INVALID_PARAMS = "INVALID_PARAMS"
    PATH_NOT_ALLOWED = "PATH_NOT_ALLOWED"
    PATH_ESCAPE = "PATH_ESCAPE"
    PATH_NOT_FOUND = "PATH_NOT_FOUND"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    DANGEROUS_COMMAND = "DANGEROUS_COMMAND"
    TIMEOUT = "TIMEOUT"
    PROCESS_ERROR = "PROCESS_ERROR"
    GIT_DISABLED = "GIT_DISABLED"
    GIT_OPERATION_FORBIDDEN = "GIT_OPERATION_FORBIDDEN"
    ARCHIVE_ERROR = "ARCHIVE_ERROR"
    ARCHIVE_PATH_TRAVERSAL = "ARCHIVE_PATH_TRAVERSAL"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"
    AUDIT_EVENT_NOT_FOUND = "AUDIT_EVENT_NOT_FOUND"
    RECOVERY_ITEM_NOT_FOUND = "RECOVERY_ITEM_NOT_FOUND"
    FILE_CONFLICT = "FILE_CONFLICT"
    TRANSACTION_FAILED = "TRANSACTION_FAILED"
    BATCH_REFERENCE_ERROR = "BATCH_REFERENCE_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"


class ProcessResult(BaseModel):
    exit_code: int
    stdout: str
    stderr: str
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    duration_ms: int


class JobResult(BaseModel):
    job_id: str
    task_id: Optional[str] = None
    status: JobStatus
    command_summary: str
    root: str
    created_at: float
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    exit_code: Optional[int] = None
    duration_ms: Optional[int] = None


class UnifiedResponse(BaseModel):
    ok: bool
    operation: str = ""
    request_id: str = Field(default_factory=lambda: f"req_{uuid.uuid4().hex[:12]}")
    duration_ms: int = 0
    result: Any = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[dict] = Field(default_factory=list)
