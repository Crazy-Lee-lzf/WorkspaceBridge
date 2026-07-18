"""Server-side batch execution for WorkspaceBridge tools."""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .batch_references import BatchReferenceError, BatchReferenceResolver

DispatchCallable = Callable[[str, str, dict], dict]


class BatchExecutor:
    """Execute multiple existing tools without bypassing their validation or audit paths."""

    MAX_OPERATIONS = 20
    MAX_DEPENDENCY_DEPTH = 20
    FAILURE_POLICIES = {"inherit", "continue", "stop", "compensate"}
    COMPENSATION_AFTER = {"continue", "stop"}
    COMPENSATION_KEYS = {"tool", "arguments", "after"}
    COMPENSATION_FORBIDDEN_TOOLS = {"wb_start_job"}
    PARALLEL_SAFE_TOOLS = {
        "wb_get_capabilities",
        "wb_get_tool_help",
        "wb_list_audit_events",
        "wb_get_audit_event",
        "wb_list_file_changes",
        "wb_get_task_history",
        "wb_list_recovery_items",
        "wb_get_recovery_item",
        "wb_get_system_info",
        "wb_get_storage_status",
        "wb_list_workflows",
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
        self._reference_resolver = BatchReferenceResolver()

    def validate_definition(self, params: dict) -> dict:
        """Validate a reusable Batch definition without executing child tools."""
        mode, stop_on_error, return_mode, operations = self._validate(copy.deepcopy(params))
        return {
            "mode": mode,
            "stop_on_error": stop_on_error,
            "return_mode": return_mode,
            "operations": operations,
            "operation_count": len(operations),
            "execution_step_count": len(operations)
            + sum(operation["compensation"] is not None for operation in operations),
        }

    def execute(self, request_id: str, params: dict) -> dict:
        started = time.perf_counter()
        mode, stop_on_error, return_mode, operations = self._validate(params)
        batch_id = f"batch_{uuid.uuid4().hex[:12]}"

        child_request_prefix = f"{request_id}:{batch_id}"
        raw_results = self._execute_graph(
            child_request_prefix,
            operations,
            mode,
            stop_on_error,
        )

        formatted = [self._format_result(item, return_mode) for item in raw_results]
        succeeded = sum(item["status"] == "succeeded" for item in raw_results)
        failed = sum(item["status"] == "failed" for item in raw_results)
        skipped = sum(item["status"] == "skipped" for item in raw_results)
        blocked = sum(item["status"] == "blocked" for item in raw_results)
        primary_references_resolved = sum(
            item.get("references_resolved", 0) for item in raw_results
        )
        compensation_items = [
            item["compensation"]
            for item in raw_results
            if isinstance(item.get("compensation"), dict)
        ]
        compensation_counts = {
            "attempted": len(compensation_items),
            "succeeded": sum(item["status"] == "succeeded" for item in compensation_items),
            "failed": sum(item["status"] == "failed" for item in compensation_items),
        }
        references_resolved = primary_references_resolved + sum(
            item.get("references_resolved", 0) for item in compensation_items
        )
        counts = {
            "total": len(raw_results),
            "succeeded": succeeded,
            "failed": failed,
            "skipped": skipped,
        }
        if blocked:
            counts["blocked"] = blocked
        result = {
            "batch_id": batch_id,
            "mode": mode,
            "stop_on_error": stop_on_error,
            "return_mode": return_mode,
            "has_dependencies": any(operation["depends_on"] for operation in operations),
            "has_references": any(
                operation["reference_count"]
                or (
                    operation["compensation"] is not None
                    and operation["compensation"].get("reference_count", 0)
                )
                for operation in operations
            ),
            "references_resolved": references_resolved,
            "has_failure_policies": any(
                operation["on_failure"] != "inherit" for operation in operations
            ),
            "has_compensations": any(
                operation["compensation"] is not None for operation in operations
            ),
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "counts": counts,
            "operations": formatted,
            "truncated": False,
        }
        if compensation_counts["attempted"]:
            result["compensations"] = compensation_counts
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
            depends_on = operation.get("depends_on", [])
            on_failure = operation.get("on_failure", "inherit")
            compensation = operation.get("compensation")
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
            if not isinstance(depends_on, list):
                raise ValueError(f"operations[{index}].depends_on must be an array")
            if not all(
                isinstance(dependency, str) and self._ID_PATTERN.fullmatch(dependency)
                for dependency in depends_on
            ):
                raise ValueError(f"operations[{index}].depends_on contains an invalid id")
            if len(depends_on) != len(set(depends_on)):
                raise ValueError(f"operations[{index}].depends_on contains duplicates")
            if not isinstance(on_failure, str) or on_failure not in self.FAILURE_POLICIES:
                raise ValueError(
                    f"operations[{index}].on_failure must be inherit, continue, stop, or compensate"
                )
            if mode == "parallel" and on_failure in {"stop", "compensate"}:
                raise ValueError(
                    f"parallel mode does not support on_failure={on_failure}"
                )
            normalized_compensation = self._validate_compensation_definition(
                index,
                operation_id,
                on_failure,
                compensation,
            )
            validated.append(
                {
                    "id": operation_id,
                    "tool": tool,
                    "arguments": arguments,
                    "depends_on": list(depends_on),
                    "on_failure": on_failure,
                    "compensation": normalized_compensation,
                }
            )

        known_ids = {operation["id"] for operation in validated}
        for operation in validated:
            operation_id = operation["id"]
            dependencies = operation["depends_on"]
            if operation_id in dependencies:
                raise ValueError(f"operation {operation_id} cannot depend on itself")
            unknown = sorted(set(dependencies) - known_ids)
            if unknown:
                raise ValueError(
                    f"operation {operation_id} depends on unknown operations: {', '.join(unknown)}"
                )
        compensation_count = sum(
            operation["compensation"] is not None for operation in validated
        )
        if len(validated) + compensation_count > self.MAX_OPERATIONS:
            raise ValueError(
                "operations plus compensation definitions has too many execution steps; "
                f"limit is {self.MAX_OPERATIONS}"
            )
        self._validate_dependency_graph(validated)
        for operation in validated:
            operation["reference_count"] = self._reference_resolver.validate_operation(
                operation["id"],
                operation["arguments"],
                operation["depends_on"],
                known_ids,
            )
            compensation_definition = operation["compensation"]
            if compensation_definition is not None:
                compensation_definition["reference_count"] = (
                    self._reference_resolver.validate_operation(
                        f"{operation['id']}.compensation",
                        compensation_definition["arguments"],
                        operation["depends_on"],
                        known_ids,
                    )
                )
                total_references = (
                    operation["reference_count"]
                    + compensation_definition["reference_count"]
                )
                if total_references > self._reference_resolver.MAX_REFERENCES_PER_OPERATION:
                    raise ValueError(
                        f"operation {operation['id']} and its compensation references exceed "
                        f"maximum of {self._reference_resolver.MAX_REFERENCES_PER_OPERATION}"
                    )
        return mode, stop_on_error, return_mode, validated

    def _validate_compensation_definition(
        self,
        index: int,
        operation_id: str,
        on_failure: str,
        compensation: Any,
    ) -> dict | None:
        if on_failure != "compensate":
            if compensation is not None:
                raise ValueError(
                    f"operations[{index}].compensation requires on_failure=compensate"
                )
            return None
        if not isinstance(compensation, dict):
            raise ValueError(
                f"operations[{index}].compensation must be an object when on_failure=compensate"
            )
        unknown_keys = sorted(set(compensation) - self.COMPENSATION_KEYS)
        if unknown_keys:
            raise ValueError(
                f"operations[{index}].compensation contains unsupported keys: "
                f"{', '.join(unknown_keys)}"
            )
        tool = compensation.get("tool")
        arguments = compensation.get("arguments", {})
        after = compensation.get("after", "stop")
        if not isinstance(tool, str) or tool not in self._allowed_tools:
            raise ValueError(
                f"operations[{index}].compensation uses unknown batch tool: {tool}"
            )
        if tool in self.COMPENSATION_FORBIDDEN_TOOLS:
            raise ValueError(
                f"operations[{index}].compensation tool must complete synchronously: {tool}"
            )
        if not isinstance(arguments, dict):
            raise ValueError(
                f"operations[{index}].compensation.arguments must be an object"
            )
        if not isinstance(after, str) or after not in self.COMPENSATION_AFTER:
            raise ValueError(
                f"operations[{index}].compensation.after must be continue or stop"
            )
        return {
            "id": f"{operation_id}.compensation",
            "tool": tool,
            "arguments": arguments,
            "after": after,
        }

    def _validate_dependency_graph(self, operations: list[dict]) -> None:
        dependencies = {
            operation["id"]: operation["depends_on"]
            for operation in operations
        }
        state: dict[str, int] = {}
        stack: list[str] = []

        def visit(operation_id: str) -> None:
            current = state.get(operation_id, 0)
            if current == 2:
                return
            if current == 1:
                start = stack.index(operation_id)
                cycle = stack[start:] + [operation_id]
                raise ValueError(f"batch dependency cycle detected: {' -> '.join(cycle)}")
            if len(stack) >= self.MAX_DEPENDENCY_DEPTH:
                raise ValueError(
                    f"batch dependency depth exceeds maximum of {self.MAX_DEPENDENCY_DEPTH}"
                )
            state[operation_id] = 1
            stack.append(operation_id)
            for dependency in dependencies[operation_id]:
                visit(dependency)
            stack.pop()
            state[operation_id] = 2

        for operation in operations:
            visit(operation["id"])

    def _execute_one(
        self,
        parent_request_id: str,
        operation: dict,
        completed: dict[str, dict],
    ) -> dict:
        child_request_id = f"{parent_request_id}:{operation['id']}"
        try:
            arguments, references_resolved = self._reference_resolver.resolve(
                operation["arguments"], completed
            )
        except BatchReferenceError as exc:
            return self._reference_failure_item(operation, child_request_id, str(exc))
        response = self._dispatch(
            child_request_id,
            operation["tool"],
            arguments,
        )
        return {
            "id": operation["id"],
            "tool": operation["tool"],
            "depends_on": operation["depends_on"],
            "on_failure": operation["on_failure"],
            "references_declared": operation["reference_count"],
            "references_resolved": references_resolved,
            "status": "succeeded" if response.get("ok") else "failed",
            "response": response,
        }

    def _execute_graph(
        self,
        request_id: str,
        operations: list[dict],
        mode: str,
        stop_on_error: bool,
    ) -> list[dict]:
        pending = {operation["id"] for operation in operations}
        completed: dict[str, dict] = {}
        stop_requested = False

        while pending:
            progressed = False
            executable: list[dict] = []

            for operation in operations:
                operation_id = operation["id"]
                if operation_id not in pending:
                    continue
                dependencies = operation["depends_on"]
                if not all(dependency in completed for dependency in dependencies):
                    continue
                blocked_by = [
                    dependency
                    for dependency in dependencies
                    if completed[dependency]["status"] != "succeeded"
                ]
                if blocked_by:
                    completed[operation_id] = self._blocked_item(
                        operation,
                        blocked_by,
                        completed,
                    )
                    pending.remove(operation_id)
                    progressed = True
                elif stop_requested:
                    completed[operation_id] = self._skipped_item(operation)
                    pending.remove(operation_id)
                    progressed = True
                else:
                    executable.append(operation)

            if executable:
                if mode == "parallel":
                    items = self._execute_parallel(request_id, executable, completed)
                    for item in items:
                        completed[item["id"]] = item
                        pending.remove(item["id"])
                        if item["status"] == "failed":
                            item["failure_policy"] = self._effective_failure_policy(
                                next(
                                    operation
                                    for operation in executable
                                    if operation["id"] == item["id"]
                                ),
                                stop_on_error,
                            )
                    progressed = True
                else:
                    for operation in executable:
                        item = self._execute_one(request_id, operation, completed)
                        completed[item["id"]] = item
                        pending.remove(item["id"])
                        progressed = True
                        if item["status"] == "failed":
                            stop_requested = self._handle_failure(
                                request_id,
                                operation,
                                item,
                                completed,
                                stop_on_error,
                            )
                            if stop_requested:
                                break

            if not progressed:
                unresolved = ", ".join(
                    operation["id"] for operation in operations if operation["id"] in pending
                )
                raise RuntimeError(f"batch dependency scheduler stalled: {unresolved}")

        return [completed[operation["id"]] for operation in operations]

    @staticmethod
    def _effective_failure_policy(operation: dict, stop_on_error: bool) -> str:
        configured = operation["on_failure"]
        if configured != "inherit":
            return configured
        return "stop" if stop_on_error else "continue"

    def _handle_failure(
        self,
        request_id: str,
        operation: dict,
        item: dict,
        completed: dict[str, dict],
        stop_on_error: bool,
    ) -> bool:
        policy = self._effective_failure_policy(operation, stop_on_error)
        item["failure_policy"] = policy
        if policy == "continue":
            return False
        if policy == "stop":
            return True
        compensation = self._execute_compensation(
            request_id,
            operation,
            completed,
        )
        item["compensation"] = compensation
        item["compensated"] = compensation["status"] == "succeeded"
        return compensation["status"] != "succeeded" or compensation["after"] == "stop"

    def _execute_compensation(
        self,
        request_id: str,
        operation: dict,
        completed: dict[str, dict],
    ) -> dict:
        definition = operation["compensation"]
        if definition is None:  # pragma: no cover - guarded by validation
            raise RuntimeError("compensation definition is missing")
        child_request_id = f"{request_id}:{operation['id']}:compensation"
        try:
            arguments, references_resolved = self._reference_resolver.resolve(
                definition["arguments"], completed
            )
        except BatchReferenceError as exc:
            response = self._reference_error_response(
                definition["tool"],
                child_request_id,
                str(exc),
            )
            references_resolved = 0
        else:
            response = self._dispatch(
                child_request_id,
                definition["tool"],
                arguments,
            )
        return {
            "id": definition["id"],
            "tool": definition["tool"],
            "after": definition["after"],
            "references_declared": definition["reference_count"],
            "references_resolved": references_resolved,
            "status": "succeeded" if response.get("ok") else "failed",
            "response": response,
        }

    def _execute_parallel(
        self,
        request_id: str,
        operations: list[dict],
        completed: dict[str, dict],
    ) -> list[dict]:
        results: list[dict | None] = [None] * len(operations)
        workers = min(self._max_parallel, len(operations))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wb-batch") as executor:
            futures = {
                executor.submit(self._execute_one, request_id, operation, completed): index
                for index, operation in enumerate(operations)
            }
            for future in as_completed(futures):
                index = futures[future]
                results[index] = future.result()
        return [item for item in results if item is not None]

    @staticmethod
    def _blocked_item(
        operation: dict,
        blocked_by: list[str],
        completed: dict[str, dict],
    ) -> dict:
        return {
            "id": operation["id"],
            "tool": operation["tool"],
            "depends_on": operation["depends_on"],
            "on_failure": operation["on_failure"],
            "references_declared": operation["reference_count"],
            "references_resolved": 0,
            "status": "blocked",
            "blocked_by": blocked_by,
            "dependency_statuses": {
                dependency: completed[dependency]["status"]
                for dependency in blocked_by
            },
            "skip_reason": "dependency_not_succeeded",
            "response": None,
        }

    @staticmethod
    def _skipped_item(operation: dict) -> dict:
        return {
            "id": operation["id"],
            "tool": operation["tool"],
            "depends_on": operation["depends_on"],
            "on_failure": operation["on_failure"],
            "references_declared": operation["reference_count"],
            "references_resolved": 0,
            "status": "skipped",
            "skip_reason": "stop_on_error",
            "response": None,
        }

    @staticmethod
    def _reference_failure_item(
        operation: dict,
        request_id: str,
        message: str,
    ) -> dict:
        response = BatchExecutor._reference_error_response(
            operation["tool"], request_id, message
        )
        return {
            "id": operation["id"],
            "tool": operation["tool"],
            "depends_on": operation["depends_on"],
            "on_failure": operation["on_failure"],
            "references_declared": operation["reference_count"],
            "references_resolved": 0,
            "status": "failed",
            "response": response,
        }

    @staticmethod
    def _reference_error_response(tool: str, request_id: str, message: str) -> dict:
        return {
            "ok": False,
            "operation": tool,
            "request_id": request_id,
            "duration_ms": 0,
            "result": None,
            "warnings": [],
            "errors": [{"code": "BATCH_REFERENCE_ERROR", "message": message}],
        }

    def _format_result(self, item: dict, return_mode: str) -> dict:
        base = {
            "id": item["id"],
            "tool": item["tool"],
            "status": item["status"],
        }
        if item.get("depends_on"):
            base["depends_on"] = item["depends_on"]
        if item.get("on_failure") != "inherit":
            base["on_failure"] = item["on_failure"]
        if "failure_policy" in item:
            base["failure_policy"] = item["failure_policy"]
        if "compensated" in item:
            base["compensated"] = item["compensated"]
        if item.get("references_declared"):
            base["references_declared"] = item["references_declared"]
            base["references_resolved"] = item.get("references_resolved", 0)
        for key in ("blocked_by", "dependency_statuses", "skip_reason"):
            if key in item:
                base[key] = item[key]
        if isinstance(item.get("compensation"), dict):
            base["compensation"] = self._format_compensation(
                item["compensation"], return_mode
            )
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

    def _format_compensation(self, item: dict, return_mode: str) -> dict:
        formatted = {
            "id": item["id"],
            "tool": item["tool"],
            "status": item["status"],
            "after": item["after"],
        }
        if item.get("references_declared"):
            formatted["references_declared"] = item["references_declared"]
            formatted["references_resolved"] = item.get("references_resolved", 0)
        response = item["response"]
        formatted["duration_ms"] = response.get("duration_ms", 0)
        if return_mode == "full":
            formatted["response"] = response
        elif return_mode == "errors":
            if not response.get("ok"):
                formatted["response"] = response
        elif response.get("ok"):
            formatted["summary"] = self._summarize_value(response.get("result"))
        else:
            formatted["errors"] = response.get("errors", [])
        return formatted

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
