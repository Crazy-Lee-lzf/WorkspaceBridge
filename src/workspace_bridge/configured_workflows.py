"""Safe, reloadable configured workflows built on the bounded Batch executor."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .audit import AuditLogger
from .batch import BatchExecutor
from .config import Config


class ConfiguredWorkflowManager:
    """Load and run bounded JSON workflow definitions from one approved directory."""

    MAX_DESCRIPTION_LENGTH = 500
    MAX_VERSION_LENGTH = 64
    MAX_INPUT_REFERENCES = 50
    MAX_INPUT_DEPTH = 20
    MAX_STRING_LENGTH = 10000
    MAX_ARRAY_ITEMS = 100
    MAX_LIST_LIMIT = 100
    MAX_ERROR_LENGTH = 1000
    MAX_PUBLIC_DESCRIPTION_LENGTH = 300
    INPUT_TYPES = {
        "string",
        "integer",
        "number",
        "boolean",
        "string_array",
        "integer_array",
        "number_array",
        "boolean_array",
    }
    DEFINITION_KEYS = {
        "name",
        "description",
        "version",
        "enabled",
        "inputs",
        "allowed_tools",
        "mode",
        "stop_on_error",
        "return_mode",
        "operations",
    }
    INPUT_SCHEMA_KEYS = {
        "type",
        "description",
        "required",
        "default",
        "enum",
        "min_length",
        "max_length",
        "minimum",
        "maximum",
        "min_items",
        "max_items",
    }
    FORBIDDEN_TOOLS = {"wb_start_job"}
    MEDIUM_RISK_TOOLS = {
        "wb_write_file",
        "wb_apply_patch",
        "wb_copy_path",
        "wb_move_path",
        "wb_create_archive",
        "wb_extract_archive",
        "wb_run_process",
        "wb_run_shell",
    }
    HIGH_RISK_TOOLS = {
        "wb_delete_path",
        "wb_restore_deleted",
        "wb_restore_snapshot",
        "wb_restore_trash_item",
        "wb_cleanup_recovery_items",
        "wb_stop_job",
    }
    _NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
    _INPUT_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")

    def __init__(
        self,
        config: Config,
        audit: AuditLogger,
        batch_executor: BatchExecutor,
        allowed_tools: set[str],
        built_in_names: tuple[str, ...],
    ) -> None:
        self.config = config
        self.audit = audit
        self.batch_executor = batch_executor
        self.allowed_tools = set(allowed_tools)
        self.built_in_names = tuple(built_in_names)
        self.directory = Path(config.workflows.directory).resolve()
        self._validate_directory_boundary()
        self._lock = threading.RLock()
        self._signature: tuple[Any, ...] | None = None
        self._definitions: dict[str, dict] = {}
        self._invalid: list[dict] = []
        self._invalid_names: dict[str, list[str]] = {}
        self._loaded_at = 0.0
        self._revision = ""
        self.reload(force=True)

    def _validate_directory_boundary(self) -> None:
        if not self.config.workflows.enabled:
            return
        for root in self.config.roots:
            if root.permission != "read-write":
                continue
            root_path = Path(root.path).resolve()
            if self.directory == root_path or self.directory.is_relative_to(root_path):
                raise ValueError(
                    "configured workflow directory must not be inside a read-write root: "
                    f"{root.name}"
                )

    def reload(self, force: bool = False) -> None:
        """Atomically reload changed JSON definitions while preserving valid peers."""
        with self._lock:
            signature = self._directory_signature()
            if not force and signature == self._signature:
                return
            definitions: dict[str, dict] = {}
            invalid: list[dict] = []
            invalid_names: dict[str, list[str]] = {}

            if self.config.workflows.enabled:
                try:
                    files = self._workflow_files()
                except OSError as exc:
                    files = []
                    invalid.append(
                        {
                            "file": None,
                            "name": None,
                            "error": self._bounded_error(
                                f"configured workflow directory is unreadable: {exc}"
                            ),
                        }
                    )
                if len(files) > self.config.workflows.max_definitions:
                    invalid.append(
                        {
                            "file": None,
                            "name": None,
                            "error": (
                                "configured workflow file count exceeds limit of "
                                f"{self.config.workflows.max_definitions}"
                            ),
                        }
                    )
                else:
                    sources_by_name: dict[str, str] = {}
                    for path in files:
                        try:
                            definition = self._load_definition(path)
                        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                            raw_name = self._best_effort_name(path)
                            error = self._bounded_error(exc)
                            record = {"file": path.name, "name": raw_name, "error": error}
                            invalid.append(record)
                            if raw_name:
                                invalid_names.setdefault(raw_name, []).append(error)
                                if raw_name in definitions:
                                    previous_file = sources_by_name.pop(raw_name)
                                    definitions.pop(raw_name, None)
                                    duplicate_error = self._bounded_error(
                                        f"configured workflow name '{raw_name}' is claimed by "
                                        f"both {previous_file} and invalid file {path.name}"
                                    )
                                    invalid.append(
                                        {
                                            "file": previous_file,
                                            "name": raw_name,
                                            "error": duplicate_error,
                                        }
                                    )
                                    invalid_names[raw_name].append(duplicate_error)
                            continue
                        name = definition["name"]
                        if name in definitions:
                            previous_file = sources_by_name[name]
                            message = (
                                f"duplicate configured workflow name '{name}' in "
                                f"{previous_file} and {path.name}"
                            )
                            definitions.pop(name, None)
                            invalid.extend(
                                [
                                    {"file": previous_file, "name": name, "error": message},
                                    {"file": path.name, "name": name, "error": message},
                                ]
                            )
                            invalid_names.setdefault(name, []).append(message)
                            continue
                        if name in invalid_names:
                            message = f"configured workflow name '{name}' is already invalid"
                            invalid.append({"file": path.name, "name": name, "error": message})
                            invalid_names[name].append(message)
                            continue
                        definitions[name] = definition
                        sources_by_name[name] = path.name

            self._definitions = definitions
            self._invalid = invalid
            self._invalid_names = invalid_names
            self._signature = signature
            self._loaded_at = time.time()
            revision_payload = {
                "definitions": {
                    name: definition["definition_hash"]
                    for name, definition in sorted(definitions.items())
                },
                "invalid": invalid,
                "enabled": self.config.workflows.enabled,
            }
            self._revision = hashlib.sha256(
                json.dumps(
                    revision_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()

    def list_workflows(
        self,
        request_id: str,
        include_invalid: bool = True,
        workflow: str | None = None,
        include_details: bool = False,
        limit: int = 50,
    ) -> dict:
        if not isinstance(include_invalid, bool):
            raise ValueError("include_invalid must be a boolean")
        if not isinstance(include_details, bool):
            raise ValueError("include_details must be a boolean")
        if not self._plain_int(limit) or not 1 <= limit <= self.MAX_LIST_LIMIT:
            raise ValueError(f"limit must be an integer between 1 and {self.MAX_LIST_LIMIT}")
        if workflow is not None and (
            not isinstance(workflow, str) or not self._NAME_PATTERN.fullmatch(workflow)
        ):
            raise ValueError("workflow filter is invalid")
        if include_details and workflow is None:
            raise ValueError("include_details=true requires a workflow filter")
        self.reload()
        with self._lock:
            definitions = sorted(
                self._definitions.values(), key=lambda item: item["name"]
            )
            invalid_records = copy.deepcopy(self._invalid)
            if workflow is not None:
                definitions = [
                    definition
                    for definition in definitions
                    if definition["name"] == workflow
                ]
                invalid_records = [
                    item for item in invalid_records if item.get("name") == workflow
                ]
            configured_total = len(definitions)
            invalid_total = len(invalid_records)
            configured = [
                self._public_definition(definition, include_details)
                for definition in definitions[:limit]
            ]
            invalid = (
                [self._public_invalid(item) for item in invalid_records[:limit]]
                if include_invalid
                else []
            )
            all_enabled = sum(definition["enabled"] for definition in definitions)
            built_in = [
                {"name": name, "kind": "built-in", "enabled": True}
                for name in self.built_in_names
                if workflow is None or name == workflow
            ]
            result = {
                "configured_enabled": self.config.workflows.enabled,
                "directory": str(self.directory),
                "revision": self._revision,
                "loaded_at": self._loaded_at,
                "filters": {
                    "workflow": workflow,
                    "include_details": include_details,
                    "include_invalid": include_invalid,
                    "limit": limit,
                },
                "built_in": built_in,
                "configured": configured,
                "invalid": invalid,
                "counts": {
                    "built_in": len(built_in),
                    "configured": configured_total,
                    "configured_enabled": all_enabled,
                    "configured_disabled": configured_total - all_enabled,
                    "invalid": invalid_total,
                },
                "returned": {
                    "built_in": len(built_in),
                    "configured": len(configured),
                    "invalid": len(invalid),
                },
                "truncated": configured_total > limit
                or (include_invalid and invalid_total > limit),
            }
        self.audit.log_tool_call(request_id, "wb_list_workflows", risk_level="low")
        return result

    def enabled_names(self) -> list[str]:
        self.reload()
        with self._lock:
            return sorted(
                name for name, definition in self._definitions.items() if definition["enabled"]
            )

    def capability_summary(self) -> dict:
        self.reload()
        with self._lock:
            return {
                "configured_enabled": self.config.workflows.enabled,
                "directory": str(self.directory),
                "revision": self._revision,
                "configured": len(self._definitions),
                "enabled": sum(
                    definition["enabled"] for definition in self._definitions.values()
                ),
                "invalid": len(self._invalid),
                "max_definitions": self.config.workflows.max_definitions,
                "max_file_kb": self.config.workflows.max_file_kb,
                "max_inputs": self.config.workflows.max_inputs,
                "max_input_chars": self.config.workflows.max_input_chars,
            }

    def run(self, request_id: str, params: dict) -> dict:
        self.reload()
        if not self.config.workflows.enabled:
            raise ValueError("configured workflows are inactive")
        workflow_name = params.get("workflow")
        if not isinstance(workflow_name, str) or not self._NAME_PATTERN.fullmatch(workflow_name):
            raise ValueError("configured workflow name is invalid")
        extra = sorted(set(params) - {"workflow", "inputs", "return_mode"})
        if extra:
            raise ValueError(
                "configured workflows only accept workflow, inputs, and return_mode; "
                f"unsupported parameters: {', '.join(extra)}"
            )
        with self._lock:
            definition = copy.deepcopy(self._definitions.get(workflow_name))
            invalid_reasons = list(self._invalid_names.get(workflow_name, []))
        if definition is None:
            if invalid_reasons:
                raise ValueError(
                    f"configured workflow '{workflow_name}' is invalid: {invalid_reasons[0]}"
                )
            raise ValueError(f"configured workflow is unavailable: {workflow_name}")
        if not definition["enabled"]:
            raise ValueError("configured workflow is inactive")

        provided_inputs = params.get("inputs", {})
        values, provided_names, defaulted_names = self._validate_inputs(
            definition, provided_inputs
        )
        resolved_operations = self._substitute_inputs(definition["operations"], values)

        requested_mode = params.get("return_mode", definition["return_mode"])
        if requested_mode not in {"full", "summary", "tail", "errors"}:
            raise ValueError("return_mode must be full, summary, tail, or errors")
        batch_return_mode = "summary" if requested_mode == "tail" else requested_mode
        started = time.perf_counter()
        workflow_id = f"workflow_{uuid.uuid4().hex[:12]}"
        batch_result = self.batch_executor.execute(
            f"{request_id}:configured-workflow:{workflow_name}",
            {
                "mode": definition["mode"],
                "stop_on_error": definition["stop_on_error"],
                "return_mode": batch_return_mode,
                "operations": resolved_operations,
            },
        )
        duration_ms = int((time.perf_counter() - started) * 1000)
        counts = batch_result["counts"]
        non_success = sum(
            int(counts.get(key, 0) or 0) for key in ("failed", "skipped", "blocked")
        )
        succeeded = int(counts.get("succeeded", 0) or 0)
        status = "passed" if non_success == 0 else "partial" if succeeded else "failed"
        issues = self._issues(batch_result["operations"])
        applied_return_mode = batch_result.get("return_mode_applied", batch_return_mode)
        summary = {
            "counts": copy.deepcopy(counts),
            "inputs": {
                "declared": len(definition["inputs"]),
                "provided": provided_names,
                "defaulted": defaulted_names,
            },
            "mode": batch_result["mode"],
            "stop_on_error": batch_result["stop_on_error"],
            "has_dependencies": batch_result["has_dependencies"],
            "has_references": batch_result["has_references"],
            "references_resolved": batch_result["references_resolved"],
            "has_failure_policies": batch_result["has_failure_policies"],
            "has_compensations": batch_result["has_compensations"],
            "truncated": bool(batch_result.get("truncated", False)),
        }
        if "compensations" in batch_result:
            summary["compensations"] = copy.deepcopy(batch_result["compensations"])

        result = {
            "workflow_id": workflow_id,
            "workflow": workflow_name,
            "workflow_kind": "configured",
            "workflow_version": definition["version"],
            "definition_hash": definition["definition_hash"],
            "source_file": definition["source_file"],
            "batch_id": batch_result["batch_id"],
            "status": status,
            "summary": summary,
            "counts": copy.deepcopy(counts),
            "issues": issues,
            "steps": batch_result["operations"],
            "return_mode": requested_mode,
            "return_mode_applied": applied_return_mode,
            "truncated": bool(batch_result.get("truncated", False)),
            "duration_ms": duration_ms,
        }
        if isinstance(values.get("root"), str):
            result["root"] = values["root"]
        if isinstance(values.get("path"), str):
            result["path"] = values["path"]
        risk_level = definition["risk_level"]
        self.audit.log_tool_call(
            request_id,
            "wb_run_workflow",
            root=result.get("root"),
            relative_path=result.get("path"),
            command_summary=(
                f"configured:{workflow_name}@{definition['version']} "
                f"{definition['definition_hash'][:12]}"
            ),
            risk_level=risk_level,
            duration_ms=duration_ms,
        )
        return result

    def _directory_signature(self) -> tuple[Any, ...]:
        if not self.config.workflows.enabled:
            return ("disabled",)
        signature: list[Any] = []
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            entries = sorted(self.directory.iterdir(), key=lambda item: item.name.lower())
        except OSError as exc:
            return ("directory-error", str(exc))
        for path in entries:
            if path.suffix.lower() != ".json":
                continue
            try:
                stat = path.lstat()
                signature.append(
                    (path.name, stat.st_mtime_ns, stat.st_size, path.is_symlink(), path.is_file())
                )
            except OSError as exc:
                signature.append((path.name, "error", str(exc)))
        return tuple(signature)

    def _workflow_files(self) -> list[Path]:
        self.directory.mkdir(parents=True, exist_ok=True)
        return sorted(
            (
                path
                for path in self.directory.iterdir()
                if path.suffix.lower() == ".json"
            ),
            key=lambda item: item.name.lower(),
        )

    def _load_definition(self, path: Path) -> dict:
        if path.is_symlink():
            raise ValueError("workflow definition symlinks are not allowed")
        if not path.is_file():
            raise ValueError("workflow definition is not a regular file")
        size = path.stat().st_size
        max_bytes = self.config.workflows.max_file_kb * 1024
        if size > max_bytes:
            raise ValueError(
                f"workflow definition size {size} exceeds limit of {max_bytes} bytes"
            )
        raw_text = path.read_text(encoding="utf-8")
        raw = json.loads(
            raw_text,
            parse_constant=self._reject_json_constant,
            object_pairs_hook=self._reject_duplicate_keys,
        )
        definition = self._validate_definition(raw, path.name)
        canonical = json.dumps(
            raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        definition["definition_hash"] = hashlib.sha256(canonical).hexdigest()
        definition["source_file"] = path.name
        return definition

    def _best_effort_name(self, path: Path) -> str | None:
        try:
            if path.is_symlink() or path.stat().st_size > self.config.workflows.max_file_kb * 1024:
                return None
            raw = json.loads(
                path.read_text(encoding="utf-8"),
                parse_constant=self._reject_json_constant,
                object_pairs_hook=self._reject_duplicate_keys,
            )
            name = raw.get("name") if isinstance(raw, dict) else None
            return (
                name
                if isinstance(name, str) and self._NAME_PATTERN.fullmatch(name)
                else None
            )
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            return None

    def _validate_definition(self, raw: Any, source_file: str) -> dict:
        if not isinstance(raw, dict):
            raise ValueError("workflow definition must be a JSON object")
        unknown = sorted(set(raw) - self.DEFINITION_KEYS)
        if unknown:
            raise ValueError(f"unsupported workflow definition keys: {', '.join(unknown)}")
        name = raw.get("name")
        if not isinstance(name, str) or not self._NAME_PATTERN.fullmatch(name):
            raise ValueError(
                "workflow name must use lowercase letters, digits, dots, underscores, or hyphens"
            )
        if name in self.built_in_names:
            raise ValueError(f"configured workflow name collides with built-in workflow: {name}")
        description = raw.get("description", "")
        if not isinstance(description, str) or len(description) > self.MAX_DESCRIPTION_LENGTH:
            raise ValueError(
                f"workflow description must be a string up to {self.MAX_DESCRIPTION_LENGTH} characters"
            )
        version = raw.get("version", "1")
        if not isinstance(version, str) or not version or len(version) > self.MAX_VERSION_LENGTH:
            raise ValueError(
                f"workflow version must be a non-empty string up to {self.MAX_VERSION_LENGTH} characters"
            )
        enabled = raw.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("workflow enabled must be a boolean")
        input_schemas = self._validate_input_schemas(raw.get("inputs", {}))
        allowed_tools = raw.get("allowed_tools")
        if not isinstance(allowed_tools, list) or not allowed_tools:
            raise ValueError("allowed_tools must be a non-empty array")
        if not all(isinstance(tool, str) and tool for tool in allowed_tools):
            raise ValueError("allowed_tools must contain non-empty strings")
        if len(allowed_tools) != len(set(allowed_tools)):
            raise ValueError("allowed_tools contains duplicates")
        unknown_tools = sorted(set(allowed_tools) - self.allowed_tools)
        if unknown_tools:
            raise ValueError(
                f"configured workflow uses unavailable tools: {', '.join(unknown_tools)}"
            )
        forbidden = sorted(set(allowed_tools) & self.FORBIDDEN_TOOLS)
        if forbidden:
            raise ValueError(
                "configured workflows cannot use asynchronous tools: " + ", ".join(forbidden)
            )
        mode = raw.get("mode", "sequential")
        stop_on_error = raw.get("stop_on_error", True)
        return_mode = raw.get("return_mode", "summary")
        operations = raw.get("operations")
        batch_params = {
            "mode": mode,
            "stop_on_error": stop_on_error,
            "return_mode": return_mode,
            "operations": operations,
        }
        validation = self.batch_executor.validate_definition(batch_params)
        normalized_operations = validation["operations"]
        used_tools = {operation["tool"] for operation in normalized_operations}
        used_tools.update(
            operation["compensation"]["tool"]
            for operation in normalized_operations
            if operation["compensation"] is not None
        )
        undeclared = sorted(used_tools - set(allowed_tools))
        if undeclared:
            raise ValueError(
                "workflow operations use tools not declared in allowed_tools: "
                + ", ".join(undeclared)
            )
        input_references = self._validate_input_references(operations, input_schemas)
        risk_level = self._risk_level(used_tools)
        return {
            "name": name,
            "description": description,
            "version": version,
            "enabled": enabled,
            "inputs": input_schemas,
            "allowed_tools": list(allowed_tools),
            "unused_allowed_tools": sorted(set(allowed_tools) - used_tools),
            "mode": validation["mode"],
            "stop_on_error": validation["stop_on_error"],
            "return_mode": validation["return_mode"],
            "operations": copy.deepcopy(operations),
            "operation_count": validation["operation_count"],
            "execution_step_count": validation["execution_step_count"],
            "input_references": sorted(input_references),
            "risk_level": risk_level,
            "source_file": source_file,
        }

    def _validate_input_schemas(self, raw: Any) -> dict[str, dict]:
        if not isinstance(raw, dict):
            raise ValueError("inputs must be an object")
        if len(raw) > self.config.workflows.max_inputs:
            raise ValueError(
                f"inputs exceeds limit of {self.config.workflows.max_inputs}"
            )
        schemas: dict[str, dict] = {}
        for name, schema in raw.items():
            if not isinstance(name, str) or not self._INPUT_PATTERN.fullmatch(name):
                raise ValueError(f"invalid input name: {name}")
            schemas[name] = self._validate_input_schema(name, schema)
        serialized = json.dumps(
            schemas, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if len(serialized) > self.config.workflows.max_input_chars:
            raise ValueError(
                "workflow input schema has too many serialized characters; limit is "
                f"{self.config.workflows.max_input_chars}"
            )
        return schemas

    def _validate_input_schema(self, name: str, raw: Any) -> dict:
        if not isinstance(raw, dict):
            raise ValueError(f"input {name} schema must be an object")
        unknown = sorted(set(raw) - self.INPUT_SCHEMA_KEYS)
        if unknown:
            raise ValueError(
                f"input {name} schema contains unsupported keys: {', '.join(unknown)}"
            )
        input_type = raw.get("type")
        if input_type not in self.INPUT_TYPES:
            raise ValueError(
                f"input {name} type must be one of: {', '.join(sorted(self.INPUT_TYPES))}"
            )
        description = raw.get("description", "")
        if not isinstance(description, str) or len(description) > self.MAX_DESCRIPTION_LENGTH:
            raise ValueError(
                f"input {name} description must be a string up to {self.MAX_DESCRIPTION_LENGTH} characters"
            )
        required = raw.get("required", False)
        if not isinstance(required, bool):
            raise ValueError(f"input {name} required must be a boolean")
        has_default = "default" in raw
        if required and has_default:
            raise ValueError(f"input {name} cannot be required and also have a default")
        if not required and not has_default:
            raise ValueError(f"input {name} must be required or define a default")

        schema = {
            "type": input_type,
            "description": description,
            "required": required,
        }
        for key in (
            "min_length",
            "max_length",
            "minimum",
            "maximum",
            "min_items",
            "max_items",
        ):
            if key in raw:
                schema[key] = raw[key]
        self._validate_schema_limits(name, schema)
        if "enum" in raw:
            enum = raw["enum"]
            if not isinstance(enum, list) or not enum or len(enum) > self.MAX_ARRAY_ITEMS:
                raise ValueError(
                    f"input {name} enum must contain 1 to {self.MAX_ARRAY_ITEMS} values"
                )
            if input_type.endswith("_array"):
                raise ValueError(f"input {name} array types do not support enum")
            validated_enum = [self._validate_input_value(name, schema, value) for value in enum]
            serialized = [
                json.dumps(value, ensure_ascii=False, sort_keys=True) for value in validated_enum
            ]
            if len(serialized) != len(set(serialized)):
                raise ValueError(f"input {name} enum contains duplicates")
            schema["enum"] = validated_enum
        if has_default:
            schema["default"] = self._validate_input_value(name, schema, raw["default"])
        return schema

    def _validate_schema_limits(self, name: str, schema: dict) -> None:
        input_type = schema["type"]
        if input_type == "string":
            minimum = schema.get("min_length", 0)
            maximum = schema.get("max_length", self.MAX_STRING_LENGTH)
            if not self._plain_int(minimum) or not self._plain_int(maximum):
                raise ValueError(f"input {name} string lengths must be integers")
            if minimum < 0 or maximum < minimum or maximum > self.MAX_STRING_LENGTH:
                raise ValueError(
                    f"input {name} string length bounds must satisfy 0 <= min <= max <= {self.MAX_STRING_LENGTH}"
                )
            schema["min_length"] = minimum
            schema["max_length"] = maximum
        elif input_type.endswith("_array"):
            minimum = schema.get("min_items", 0)
            maximum = schema.get("max_items", self.MAX_ARRAY_ITEMS)
            if not self._plain_int(minimum) or not self._plain_int(maximum):
                raise ValueError(f"input {name} array item bounds must be integers")
            if minimum < 0 or maximum < minimum or maximum > self.MAX_ARRAY_ITEMS:
                raise ValueError(
                    f"input {name} array bounds must satisfy 0 <= min <= max <= {self.MAX_ARRAY_ITEMS}"
                )
            schema["min_items"] = minimum
            schema["max_items"] = maximum
        elif input_type in {"integer", "number"}:
            minimum = schema.get("minimum")
            maximum = schema.get("maximum")
            for label, value in (("minimum", minimum), ("maximum", maximum)):
                if value is not None and not self._plain_number(value):
                    raise ValueError(f"input {name} {label} must be a finite number")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ValueError(f"input {name} minimum cannot exceed maximum")
        irrelevant = {
            "string": {"minimum", "maximum", "min_items", "max_items"},
            "integer": {"min_length", "max_length", "min_items", "max_items"},
            "number": {"min_length", "max_length", "min_items", "max_items"},
            "boolean": {
                "min_length",
                "max_length",
                "minimum",
                "maximum",
                "min_items",
                "max_items",
            },
        }
        if input_type.endswith("_array"):
            invalid = {"min_length", "max_length", "minimum", "maximum"}
        else:
            invalid = irrelevant[input_type]
        present = sorted(invalid & set(schema))
        if present:
            raise ValueError(
                f"input {name} type {input_type} does not support: {', '.join(present)}"
            )

    def _validate_input_references(
        self, operations: Any, input_schemas: dict[str, dict]
    ) -> set[str]:
        references: list[str] = []

        def visit(value: Any, depth: int) -> None:
            if depth > self.MAX_INPUT_DEPTH:
                raise ValueError(
                    f"workflow input placeholder nesting exceeds {self.MAX_INPUT_DEPTH}"
                )
            if isinstance(value, dict):
                if "$input" in value:
                    if set(value) != {"$input"}:
                        raise ValueError("$input placeholder cannot contain other fields")
                    name = value["$input"]
                    if not isinstance(name, str) or name not in input_schemas:
                        raise ValueError(f"unknown workflow input placeholder: {name}")
                    references.append(name)
                    if len(references) > self.MAX_INPUT_REFERENCES:
                        raise ValueError(
                            f"workflow input placeholders exceed {self.MAX_INPUT_REFERENCES}"
                        )
                    return
                for item in value.values():
                    visit(item, depth + 1)
            elif isinstance(value, list):
                for item in value:
                    visit(item, depth + 1)

        visit(operations, 0)
        return set(references)

    def _validate_inputs(
        self, definition: dict, raw_inputs: Any
    ) -> tuple[dict[str, Any], list[str], list[str]]:
        if not isinstance(raw_inputs, dict):
            raise ValueError("inputs must be an object")
        schemas = definition["inputs"]
        unknown = sorted(set(raw_inputs) - set(schemas))
        if unknown:
            raise ValueError(f"unknown workflow inputs: {', '.join(unknown)}")
        values: dict[str, Any] = {}
        provided: list[str] = []
        defaulted: list[str] = []
        for name, schema in schemas.items():
            if name in raw_inputs:
                values[name] = self._validate_input_value(name, schema, raw_inputs[name])
                provided.append(name)
            elif schema["required"]:
                raise ValueError(f"missing required workflow input: {name}")
            else:
                values[name] = copy.deepcopy(schema["default"])
                defaulted.append(name)
        serialized = json.dumps(
            values, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if len(serialized) > self.config.workflows.max_input_chars:
            raise ValueError(
                "workflow inputs have too many serialized characters; limit is "
                f"{self.config.workflows.max_input_chars}"
            )
        return values, sorted(provided), sorted(defaulted)

    def _validate_input_value(self, name: str, schema: dict, value: Any) -> Any:
        input_type = schema["type"]
        if input_type == "string":
            if not isinstance(value, str):
                raise ValueError(f"input {name} must be a string")
            minimum = schema.get("min_length", 0)
            maximum = schema.get("max_length", self.MAX_STRING_LENGTH)
            if not minimum <= len(value) <= maximum:
                raise ValueError(
                    f"input {name} length must be between {minimum} and {maximum}"
                )
        elif input_type == "integer":
            if not self._plain_int(value):
                raise ValueError(f"input {name} must be an integer")
            self._validate_numeric_bounds(name, schema, value)
        elif input_type == "number":
            if not self._plain_number(value):
                raise ValueError(f"input {name} must be a finite number")
            self._validate_numeric_bounds(name, schema, value)
        elif input_type == "boolean":
            if not isinstance(value, bool):
                raise ValueError(f"input {name} must be a boolean")
        else:
            if not isinstance(value, list):
                raise ValueError(f"input {name} must be an array")
            minimum = schema.get("min_items", 0)
            maximum = schema.get("max_items", self.MAX_ARRAY_ITEMS)
            if not minimum <= len(value) <= maximum:
                raise ValueError(
                    f"input {name} item count must be between {minimum} and {maximum}"
                )
            element_type = input_type.removesuffix("_array")
            element_schema = {"type": element_type}
            if element_type == "string":
                element_schema.update(
                    {"min_length": 0, "max_length": self.MAX_STRING_LENGTH}
                )
            for index, item in enumerate(value):
                try:
                    self._validate_input_value(f"{name}[{index}]", element_schema, item)
                except ValueError as exc:
                    raise ValueError(str(exc)) from exc
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"input {name} must be one of its declared enum values")
        return copy.deepcopy(value)

    @staticmethod
    def _validate_numeric_bounds(name: str, schema: dict, value: int | float) -> None:
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and value < minimum:
            raise ValueError(f"input {name} must be >= {minimum}")
        if maximum is not None and value > maximum:
            raise ValueError(f"input {name} must be <= {maximum}")

    def _substitute_inputs(self, value: Any, inputs: dict[str, Any], depth: int = 0) -> Any:
        if depth > self.MAX_INPUT_DEPTH:
            raise ValueError(
                f"workflow input substitution nesting exceeds {self.MAX_INPUT_DEPTH}"
            )
        if isinstance(value, dict):
            if "$input" in value:
                if set(value) != {"$input"}:
                    raise ValueError("$input placeholder cannot contain other fields")
                name = value["$input"]
                if name not in inputs:
                    raise ValueError(f"workflow input is unavailable: {name}")
                return copy.deepcopy(inputs[name])
            return {
                key: self._substitute_inputs(item, inputs, depth + 1)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._substitute_inputs(item, inputs, depth + 1) for item in value]
        return copy.deepcopy(value)

    @staticmethod
    def _issues(operations: list[dict]) -> list[dict]:
        issues = []
        for operation in operations:
            status = operation.get("status")
            if status == "succeeded":
                continue
            severity = "error" if status == "failed" else "warning"
            issue = {
                "code": f"{operation.get('id', 'operation')}_{status}",
                "severity": severity,
                "message": f"Configured workflow step {operation.get('id')} is {status}",
            }
            if operation.get("blocked_by"):
                issue["blocked_by"] = operation["blocked_by"]
            compensation = operation.get("compensation")
            if isinstance(compensation, dict) and compensation.get("status") == "failed":
                issue["compensation_failed"] = True
            issues.append(issue)
        return issues

    def _public_definition(self, definition: dict, include_details: bool) -> dict:
        public = {
            "name": definition["name"],
            "kind": "configured",
            "description": definition["description"][: self.MAX_PUBLIC_DESCRIPTION_LENGTH],
            "version": definition["version"],
            "enabled": definition["enabled"],
            "source_file": definition["source_file"],
            "definition_hash": definition["definition_hash"],
            "operation_count": definition["operation_count"],
            "execution_step_count": definition["execution_step_count"],
            "input_count": len(definition["inputs"]),
            "allowed_tool_count": len(definition["allowed_tools"]),
            "risk_level": definition["risk_level"],
        }
        if include_details:
            public.update(
                {
                    "mode": definition["mode"],
                    "stop_on_error": definition["stop_on_error"],
                    "return_mode": definition["return_mode"],
                    "allowed_tools": definition["allowed_tools"],
                    "unused_allowed_tools": definition["unused_allowed_tools"],
                    "inputs": copy.deepcopy(definition["inputs"]),
                    "input_references": definition["input_references"],
                }
            )
        return public

    def _public_invalid(self, record: dict) -> dict:
        public = copy.deepcopy(record)
        public["error"] = self._bounded_error(public.get("error", ""))
        return public

    def _bounded_error(self, value: Any) -> str:
        return str(value)[: self.MAX_ERROR_LENGTH]

    def _risk_level(self, used_tools: set[str]) -> str:
        if used_tools & self.HIGH_RISK_TOOLS:
            return "high"
        if used_tools & self.MEDIUM_RISK_TOOLS:
            return "medium"
        return "low"

    @staticmethod
    def _reject_json_constant(value: str) -> Any:
        raise ValueError(f"non-finite JSON constant is not allowed: {value}")

    @staticmethod
    def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON object key is not allowed: {key}")
            result[key] = value
        return result

    @staticmethod
    def _plain_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    @staticmethod
    def _plain_number(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
