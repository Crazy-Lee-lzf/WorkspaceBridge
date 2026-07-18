"""Server-side batch execution for WorkspaceBridge tools."""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

DispatchCallable = Callable[[str, str, dict], dict]


class BatchExecutor:
    """Execute multiple existing tools without bypassing their validation or audit paths."""

    MAX_OPERATIONS = 20
    PARALLEL_SAFE_TOOLS = {
        "wb_get_capabilities",
        "wb_get_system_info",
        "wb_get_storage_status",
        "wb_get_task",
        "wb_list_tasks",
        "wb_get_disk_usage",
        "wb_read_result",
        "wb_read_result_range",
        "wb_list_processes",
        "wb_list_ports",
        "wb_list_directory",
        "wb_read_file",
        "wb_read_files",
        "wb_read_file_range",
        "wb_find_files",
        "wb_search_text",
        "wb_inspect_project",
        "wb_project_context",
        "wb_get_job_status",
        "wb_read_job_log",
        "wb_git_status",
        "wb_git_diff",
        "wb_git_log",
        "wb_list_artifacts",
    }
    _ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

    def __init__(
        self,
        dispatch: DispatchCallable,
        allowed_tools: set[str],
        max_parallel: int,
        max_output_chars: int,
    ) -> None:
        self._dispatch = dispatch
        self._allowed_tools = allowed_tools
        self._max_parallel = max(1, max_parallel)
        self._max_output_chars = max(1000, max_output_chars)

    def execute(self, request_id: str, params: dict) -> dict:
        started = time.perf_counter()
        mode, stop_on_error, return_mode, operations = self._validate(params)
        batch_id = f"batch_{uuid.uuid4().hex[:12]}"

        child_request_prefix = f"{request_id}:{batch_id}"
        if mode == "parallel":
            raw_results = self._execute_parallel(child_request_prefix, operations)
        else:
            raw_results = self._execute_sequential(child_request_prefix, operations, stop_on_error)

        formatted = [self._format_result(item, return_mode) for item in raw_results]
        succeeded = sum(item["status"] == "succeeded" for item in raw_results)
        failed = sum(item["status"] == "failed" for item in raw_results)
        skipped = sum(item["status"] == "skipped" for item in raw_results)
        result = {
            "batch_id": batch_id,
            "mode": mode,
            "stop_on_error": stop_on_error,
            "return_mode": return_mode,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "counts": {
                "total": len(raw_results),
                "succeeded": succeeded,
                "failed": failed,
                "skipped": skipped,
            },
            "operations": formatted,
            "truncated": False,
        }
        return self._enforce_output_limit(result, raw_results)

    def _validate(self, params: dict) -> tuple[str, bool, str, list[dict]]:
        mode = params.get("mode", "sequential")
        if mode not in {"sequential", "parallel"}:
            raise ValueError("mode must be sequential or parallel")

        stop_on_error = params.get("stop_on_error", True)
        if not isinstance(stop_on_error, bool):
            raise ValueError("stop_on_error must be a boolean")
        if mode == "parallel" and stop_on_error:
            raise ValueError("stop_on_error=true is not supported in parallel mode")

        return_mode = params.get("return_mode", "summary")
        if return_mode not in {"summary", "errors", "full"}:
            raise ValueError("return_mode must be summary, errors, or full")

        operations = params.get("operations")
        if not isinstance(operations, list) or not operations:
            raise ValueError("operations must be a non-empty array")
        if len(operations) > self.MAX_OPERATIONS:
            raise ValueError(f"operations exceeds maximum of {self.MAX_OPERATIONS}")

        validated: list[dict] = []
        seen_ids: set[str] = set()
        for index, operation in enumerate(operations):
            if not isinstance(operation, dict):
                raise ValueError(f"operations[{index}] must be an object")
            operation_id = operation.get("id")
            tool = operation.get("tool")
            arguments = operation.get("arguments", {})
            if not isinstance(operation_id, str) or not self._ID_PATTERN.fullmatch(operation_id):
                raise ValueError(f"operations[{index}].id is invalid")
            if operation_id in seen_ids:
                raise ValueError(f"duplicate operation id: {operation_id}")
            seen_ids.add(operation_id)
            if tool == "wb_batch":
                raise ValueError("nested wb_batch is forbidden")
            if not isinstance(tool, str) or tool not in self._allowed_tools:
                raise ValueError(f"unknown batch tool: {tool}")
            if mode == "parallel" and tool not in self.PARALLEL_SAFE_TOOLS:
                raise ValueError(f"parallel mode only supports read-only tools: {tool}")
            if not isinstance(arguments, dict):
                raise ValueError(f"operations[{index}].arguments must be an object")
            validated.append({"id": operation_id, "tool": tool, "arguments": arguments})
        return mode, stop_on_error, return_mode, validated

    def _execute_one(self, parent_request_id: str, operation: dict) -> dict:
        response = self._dispatch(
            f"{parent_request_id}:{operation['id']}",
            operation["tool"],
            operation["arguments"],
        )
        return {
            "id": operation["id"],
            "tool": operation["tool"],
            "status": "succeeded" if response.get("ok") else "failed",
            "response": response,
        }

    def _execute_sequential(self, request_id: str, operations: list[dict], stop_on_error: bool) -> list[dict]:
        results: list[dict] = []
        failed = False
        for operation in operations:
            if failed and stop_on_error:
                results.append(
                    {
                        "id": operation["id"],
                        "tool": operation["tool"],
                        "status": "skipped",
                        "response": None,
                    }
                )
                continue
            item = self._execute_one(request_id, operation)
            results.append(item)
            failed = item["status"] == "failed"
        return results

    def _execute_parallel(self, request_id: str, operations: list[dict]) -> list[dict]:
        results: list[dict | None] = [None] * len(operations)
        workers = min(self._max_parallel, len(operations))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wb-batch") as executor:
            futures = {
                executor.submit(self._execute_one, request_id, operation): index
                for index, operation in enumerate(operations)
            }
            for future in as_completed(futures):
                index = futures[future]
                results[index] = future.result()
        return [item for item in results if item is not None]

    def _format_result(self, item: dict, return_mode: str) -> dict:
        base = {
            "id": item["id"],
            "tool": item["tool"],
            "status": item["status"],
        }
        response = item.get("response")
        if response is None:
            return base
        base["duration_ms"] = response.get("duration_ms", 0)
        if return_mode == "full":
            base["response"] = response
        elif return_mode == "errors":
            if not response.get("ok"):
                base["response"] = response
        elif response.get("ok"):
            base["summary"] = self._summarize_value(response.get("result"))
        else:
            base["errors"] = response.get("errors", [])
        return base

    def _summarize_value(self, value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, str):
            return self._clip(value, 500)
        if isinstance(value, list):
            return {"type": "list", "count": len(value)}
        if isinstance(value, dict):
            summary: dict[str, Any] = {}
            for key, item in value.items():
                if isinstance(item, (bool, int, float)) or item is None:
                    summary[key] = item
                elif isinstance(item, str):
                    summary[key] = self._clip(item, 500)
                elif isinstance(item, (list, dict)):
                    summary[key] = {"type": type(item).__name__, "count": len(item)}
                if len(summary) >= 12:
                    break
            return summary or {"type": "dict", "count": len(value)}
        return self._clip(str(value), 500)

    def _enforce_output_limit(self, result: dict, raw_results: list[dict]) -> dict:
        if self._serialized_size(result) <= self._max_output_chars:
            return result
        result["operations"] = [self._format_result(item, "summary") for item in raw_results]
        result["return_mode_applied"] = "summary"
        result["truncated"] = True
        if self._serialized_size(result) <= self._max_output_chars:
            return result
        for operation in result["operations"]:
            if "summary" in operation:
                operation["summary"] = self._clip(
                    json.dumps(operation["summary"], ensure_ascii=False, default=str),
                    200,
                )
        return result

    @staticmethod
    def _serialized_size(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=False, default=str))

    @staticmethod
    def _clip(value: str, limit: int) -> str:
        return value if len(value) <= limit else value[:limit] + "...[truncated]"
