"""Bounded previous-result references for dependency-aware batches."""

from __future__ import annotations

import copy
import json
import re
from typing import Any


class BatchReferenceError(ValueError):
    """A reference was valid at preflight time but could not resolve at runtime."""


class BatchReferenceResolver:
    """Validate and resolve a deliberately small reference and transform language."""

    MAX_REFERENCES_PER_OPERATION = 20
    MAX_ARGUMENT_DEPTH = 20
    MAX_PATH_DEPTH = 8
    MAX_SELECT_DEPTH = 4
    MAX_TAKE = 100
    MAX_REFERENCE_CHARS = 50_000
    MAX_RESOLVED_ARGUMENT_CHARS = 100_000

    _ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
    _KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
    _DESCRIPTOR_KEYS = {"$ref", "path", "select", "take", "default"}
    _MISSING = object()

    def validate_operation(
        self,
        operation_id: str,
        arguments: dict,
        depends_on: list[str],
        known_ids: set[str],
    ) -> int:
        count = self._validate_node(
            arguments,
            operation_id=operation_id,
            depends_on=set(depends_on),
            known_ids=known_ids,
            depth=0,
        )
        if count > self.MAX_REFERENCES_PER_OPERATION:
            raise ValueError(
                f"operation {operation_id} references exceed maximum of "
                f"{self.MAX_REFERENCES_PER_OPERATION}"
            )
        return count

    def resolve(self, arguments: dict, completed: dict[str, dict]) -> tuple[dict, int]:
        resolved, count = self._resolve_node(arguments, completed, depth=0)
        if not isinstance(resolved, dict):  # pragma: no cover - guarded by Batch validation
            raise BatchReferenceError("resolved arguments must remain an object")
        size = self._serialized_size(resolved)
        if size > self.MAX_RESOLVED_ARGUMENT_CHARS:
            raise BatchReferenceError(
                "resolved arguments exceed maximum serialized size of "
                f"{self.MAX_RESOLVED_ARGUMENT_CHARS} characters"
            )
        return resolved, count

    def _validate_node(
        self,
        value: Any,
        *,
        operation_id: str,
        depends_on: set[str],
        known_ids: set[str],
        depth: int,
    ) -> int:
        if depth > self.MAX_ARGUMENT_DEPTH:
            raise ValueError(
                f"operation {operation_id} arguments exceed maximum nesting depth of "
                f"{self.MAX_ARGUMENT_DEPTH}"
            )
        if isinstance(value, dict):
            if "$ref" in value:
                self._validate_descriptor(value, operation_id, depends_on, known_ids)
                return 1
            return sum(
                self._validate_node(
                    item,
                    operation_id=operation_id,
                    depends_on=depends_on,
                    known_ids=known_ids,
                    depth=depth + 1,
                )
                for item in value.values()
            )
        if isinstance(value, list):
            return sum(
                self._validate_node(
                    item,
                    operation_id=operation_id,
                    depends_on=depends_on,
                    known_ids=known_ids,
                    depth=depth + 1,
                )
                for item in value
            )
        return 0

    def _validate_descriptor(
        self,
        descriptor: dict,
        operation_id: str,
        depends_on: set[str],
        known_ids: set[str],
    ) -> None:
        unknown_keys = sorted(set(descriptor) - self._DESCRIPTOR_KEYS)
        if unknown_keys:
            raise ValueError(
                f"operation {operation_id} reference contains unsupported keys: "
                f"{', '.join(unknown_keys)}"
            )
        source = descriptor.get("$ref")
        if not isinstance(source, str) or not self._ID_PATTERN.fullmatch(source):
            raise ValueError(f"operation {operation_id} reference $ref is invalid")
        if source not in known_ids:
            raise ValueError(f"operation {operation_id} references unknown operation: {source}")
        if source == operation_id:
            raise ValueError(f"operation {operation_id} cannot reference itself")
        if source not in depends_on:
            raise ValueError(
                f"operation {operation_id} reference source {source} must be listed in depends_on"
            )

        path = descriptor.get("path")
        self._validate_path(path, "path", operation_id, self.MAX_PATH_DEPTH)
        if path[0] != "result":
            raise ValueError(
                f"operation {operation_id} reference path must start with result"
            )

        if "select" in descriptor:
            self._validate_path(
                descriptor["select"],
                "select",
                operation_id,
                self.MAX_SELECT_DEPTH,
            )
        if "take" in descriptor:
            take = descriptor["take"]
            if isinstance(take, bool) or not isinstance(take, int):
                raise ValueError(f"operation {operation_id} reference take must be an integer")
            if take < 1 or take > self.MAX_TAKE:
                raise ValueError(
                    f"operation {operation_id} reference take must be between 1 and "
                    f"{self.MAX_TAKE}"
                )
        if "default" in descriptor and self._contains_reference(descriptor["default"]):
            raise ValueError(
                f"operation {operation_id} reference default must be a literal value"
            )

    def _validate_path(
        self,
        path: Any,
        field_name: str,
        operation_id: str,
        max_depth: int,
    ) -> None:
        if not isinstance(path, list) or not path:
            raise ValueError(
                f"operation {operation_id} reference {field_name} must be a non-empty array"
            )
        if len(path) > max_depth:
            raise ValueError(
                f"operation {operation_id} reference {field_name} exceeds maximum depth of "
                f"{max_depth}"
            )
        for segment in path:
            valid_string = isinstance(segment, str) and bool(self._KEY_PATTERN.fullmatch(segment))
            valid_index = (
                isinstance(segment, int)
                and not isinstance(segment, bool)
                and 0 <= segment <= 9999
            )
            if not valid_string and not valid_index:
                raise ValueError(
                    f"operation {operation_id} reference {field_name} contains an invalid segment"
                )

    def _resolve_node(
        self,
        value: Any,
        completed: dict[str, dict],
        *,
        depth: int,
    ) -> tuple[Any, int]:
        if depth > self.MAX_ARGUMENT_DEPTH:
            raise BatchReferenceError(
                f"arguments exceed maximum nesting depth of {self.MAX_ARGUMENT_DEPTH}"
            )
        if isinstance(value, dict):
            if "$ref" in value:
                return self._resolve_descriptor(value, completed), 1
            resolved: dict = {}
            count = 0
            for key, item in value.items():
                resolved_item, item_count = self._resolve_node(
                    item, completed, depth=depth + 1
                )
                resolved[key] = resolved_item
                count += item_count
            return resolved, count
        if isinstance(value, list):
            resolved_list: list = []
            count = 0
            for item in value:
                resolved_item, item_count = self._resolve_node(
                    item, completed, depth=depth + 1
                )
                resolved_list.append(resolved_item)
                count += item_count
            return resolved_list, count
        return copy.deepcopy(value), 0

    def _resolve_descriptor(self, descriptor: dict, completed: dict[str, dict]) -> Any:
        source = descriptor["$ref"]
        source_item = completed.get(source)
        if source_item is None:
            raise BatchReferenceError(f"reference source has not completed: {source}")
        if source_item.get("status") != "succeeded":
            raise BatchReferenceError(
                f"reference source did not succeed: {source} ({source_item.get('status')})"
            )
        response = source_item.get("response")
        if not isinstance(response, dict):
            raise BatchReferenceError(f"reference source has no response: {source}")

        value = self._read_path(response, descriptor["path"])
        if value is self._MISSING:
            if "default" not in descriptor:
                rendered = ".".join(str(segment) for segment in descriptor["path"])
                raise BatchReferenceError(
                    f"reference path not found: {source}.{rendered}"
                )
            value = descriptor["default"]
        value = copy.deepcopy(value)

        if "take" in descriptor:
            if not isinstance(value, list):
                raise BatchReferenceError("reference take requires a list value")
            value = value[: descriptor["take"]]
        if isinstance(value, list) and len(value) > self.MAX_TAKE:
            raise BatchReferenceError(
                f"referenced list exceeds maximum of {self.MAX_TAKE} items; use take"
            )
        if "select" in descriptor:
            if not isinstance(value, list):
                raise BatchReferenceError("reference select requires a list value")
            selected: list = []
            for index, item in enumerate(value):
                selected_value = self._read_path(item, descriptor["select"])
                if selected_value is self._MISSING:
                    rendered = ".".join(str(segment) for segment in descriptor["select"])
                    raise BatchReferenceError(
                        f"reference select path not found at item {index}: {rendered}"
                    )
                selected.append(copy.deepcopy(selected_value))
            value = selected

        size = self._serialized_size(value)
        if size > self.MAX_REFERENCE_CHARS:
            raise BatchReferenceError(
                "referenced value exceeds maximum serialized size of "
                f"{self.MAX_REFERENCE_CHARS} characters"
            )
        return value

    def _read_path(self, value: Any, path: list) -> Any:
        current = value
        for segment in path:
            if isinstance(current, dict) and isinstance(segment, str):
                if segment not in current:
                    return self._MISSING
                current = current[segment]
            elif isinstance(current, list) and isinstance(segment, int):
                if segment >= len(current):
                    return self._MISSING
                current = current[segment]
            else:
                return self._MISSING
        return current

    def _contains_reference(self, value: Any) -> bool:
        if isinstance(value, dict):
            return "$ref" in value or any(
                self._contains_reference(item) for item in value.values()
            )
        if isinstance(value, list):
            return any(self._contains_reference(item) for item in value)
        return False

    @staticmethod
    def _serialized_size(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str))
