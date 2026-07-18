"""Bounded human-readable help for public WorkspaceBridge tools."""

from __future__ import annotationsimport copyfrom typing import Anyfrom .audit import AuditLoggerclass ToolHelpCatalog:
    """Expose the public MCP tool catalog without changing tool permissions."""

    MAX_LIMIT = 100
    MAX_QUERY_LENGTH = 200

    def __init__(self, definitions: list[dict], audit: AuditLogger) -> None:
        self._definitions = copy.deepcopy(definitions)
        self._by_name = {item["name"]: item for item in self._definitions}
        self._audit = audit

    def get_help(
        self,
        request_id: str,
        tool: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> dict:
        if tool is not None and query is not None:
            raise ValueError("tool and query cannot be used together")
        if tool is not None and (not isinstance(tool, str) or not tool.startswith("wb_")):
            raise ValueError("tool must be a public wb_* tool name")
        if query is not None:
            if not isinstance(query, str) or not query.strip():
                raise ValueError("query must be a non-empty string")
            if len(query) > self.MAX_QUERY_LENGTH:
                raise ValueError(
                    f"query exceeds maximum length of {self.MAX_QUERY_LENGTH} characters"
                )
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= self.MAX_LIMIT:
            raise ValueError(f"limit must be an integer between 1 and {self.MAX_LIMIT}")

        protocol_discovery = {
            "method": "tools/list",
            "automatic": True,
            "description": (
                "MCP clients receive public tool descriptions and input schemas "
                "automatically when they discover tools."
            ),
        }

        if tool is not None:
            definition = self._by_name.get(tool)
            if definition is None:
                raise ValueError(f"unknown public tool: {tool}")
            result = {
                "mode": "detail",
                "protocol_discovery": protocol_discovery,
                "tool_count": len(self._definitions),
                "matched": 1,
                "returned": 1,
                "truncated": False,
                "tools": [self._detail(definition)],
            }
        else:
            normalized_query = query.strip().lower() if query is not None else None
            matches = []
            for definition in self._definitions:
                compact = self._compact(definition)
                searchable = " ".join(
                    (
                        compact["name"],
                        compact["category"],
                        compact["description"],
                    )
                ).lower()
                if normalized_query is None or normalized_query in searchable:
                    matches.append(compact)
            result = {
                "mode": "catalog",
                "protocol_discovery": protocol_discovery,
                "tool_count": len(self._definitions),
                "filters": {"query": query, "limit": limit},
                "matched": len(matches),
                "returned": min(len(matches), limit),
                "truncated": len(matches) > limit,
                "tools": matches[:limit],
            }

        self._audit.log_tool_call(request_id, "wb_get_tool_help", risk_level="low")
        return result

    def _compact(self, definition: dict) -> dict:
        schema = definition.get("inputSchema", {})
        required = list(schema.get("required", []))
        properties = schema.get("properties", {})
        return {
            "name": definition["name"],
            "category": self._category(definition["name"]),
            "description": definition.get("description", ""),
            "required_parameters": required,
            "parameter_count": len(properties),
        }

    def _detail(self, definition: dict) -> dict:
        schema = copy.deepcopy(definition.get("inputSchema", {}))
        properties = schema.get("properties", {})
        required_names = list(schema.get("required", []))
        required = set(required_names)
        parameters = [
            self._parameter(name, parameter_schema, name in required)
            for name, parameter_schema in properties.items()
        ]

        minimal_arguments: dict[str, Any] = {}
        default_arguments: dict[str, Any] = {}
        call_template: dict[str, Any] = {}
        for name, parameter_schema in properties.items():
            if name in required:
                minimal_arguments[name] = self._example_value(name, parameter_schema)
                call_template[name] = copy.deepcopy(minimal_arguments[name])
            elif "default" in parameter_schema:
                default_arguments[name] = copy.deepcopy(parameter_schema["default"])
                call_template[name] = copy.deepcopy(parameter_schema["default"])

        return {
            "name": definition["name"],
            "category": self._category(definition["name"]),
            "description": definition.get("description", ""),
            "required_parameters": required_names,
            "optional_parameters": [name for name in properties if name not in required],
            "parameters": parameters,
            "minimal_arguments": minimal_arguments,
            "default_arguments": default_arguments,
            "call_template": call_template,
            "input_schema": schema,
        }

    def _parameter(self, name: str, schema: dict, required: bool) -> dict:
        result = {
            "name": name,
            "type": self._schema_type(schema),
            "required": required,
        }
        for key in (
            "description",
            "default",
            "enum",
            "minimum",
            "maximum",
            "minLength",
            "maxLength",
            "minItems",
            "maxItems",
            "uniqueItems",
        ):
            if key in schema:
                result[self._snake_case(key)] = copy.deepcopy(schema[key])
        if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
            result["item_type"] = self._schema_type(schema["items"])
        return result

    def _example_value(self, name: str, schema: dict) -> Any:
        if "default" in schema:
            return copy.deepcopy(schema["default"])
        enum = schema.get("enum")
        if isinstance(enum, list) and enum:
            return copy.deepcopy(enum[0])

        schema_type = schema.get("type")
        if schema_type == "string":
            return f"<{name}>"
        if schema_type == "integer":
            return int(schema.get("minimum", 0))
        if schema_type == "number":
            return schema.get("minimum", 0)
        if schema_type == "boolean":
            return False
        if schema_type == "array":
            minimum_items = schema.get("minItems", 0)
            if isinstance(minimum_items, int) and minimum_items > 0:
                item_schema = schema.get("items", {})
                return [self._example_value("item", item_schema)]
            return []
        if schema_type == "object" or "properties" in schema:
            nested_required = set(schema.get("required", []))
            return {
                child_name: self._example_value(child_name, child_schema)
                for child_name, child_schema in schema.get("properties", {}).items()
                if child_name in nested_required
            }
        return f"<{name}>"

    @staticmethod
    def _schema_type(schema: dict) -> str:
        schema_type = schema.get("type")
        if isinstance(schema_type, str):
            return schema_type
        if "properties" in schema:
            return "object"
        return "any"

    @staticmethod
    def _snake_case(value: str) -> str:
        output = []
        for character in value:
            if character.isupper():
                output.append("_")
                output.append(character.lower())
            else:
                output.append(character)
        return "".join(output)

    @staticmethod
    def _category(tool_name: str) -> str:
        if tool_name in {"wb_get_capabilities", "wb_get_tool_help"}:
            return "discovery"
        if tool_name in {"wb_get_system_info", "wb_get_disk_usage", "wb_list_processes", "wb_list_ports"}:
            return "system"
        if "storage" in tool_name or tool_name == "wb_cleanup_storage":
            return "storage"
        if tool_name.endswith("_task") or tool_name == "wb_list_tasks":
            return "tasks"
        if "result" in tool_name:
            return "results"
        if "workflow" in tool_name or tool_name in {"wb_batch", "wb_project_context"}:
            return "orchestration"
        if tool_name in {
            "wb_list_directory",
            "wb_read_file",
            "wb_read_files",
            "wb_read_file_range",
            "wb_write_file",
            "wb_apply_patch",
            "wb_apply_changes",
            "wb_copy_path",
            "wb_move_path",
            "wb_delete_path",
            "wb_restore_deleted",
        }:
            return "files"
        if tool_name in {"wb_find_files", "wb_search_text", "wb_inspect_project"}:
            return "search"
        if tool_name.startswith("wb_git_"):
            return "git"
        if tool_name in {"wb_create_archive", "wb_extract_archive", "wb_list_artifacts"}:
            return "archives"
        if "job" in tool_name or tool_name in {"wb_run_process", "wb_run_shell"}:
            return "execution"
        return "other"
