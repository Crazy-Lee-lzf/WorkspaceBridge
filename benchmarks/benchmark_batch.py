from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def build_operations(root: str, path: str, max_entries: int) -> list[dict[str, Any]]:
    return [
        {"id": "capabilities", "tool": "wb_get_capabilities", "arguments": {}},
        {"id": "system", "tool": "wb_get_system_info", "arguments": {}},
        {
            "id": "disk",
            "tool": "wb_get_disk_usage",
            "arguments": {"root": root, "path": path or "."},
        },
        {
            "id": "directory",
            "tool": "wb_list_directory",
            "arguments": {"root": root, "path": path, "max_entries": max_entries},
        },
        {"id": "ports", "tool": "wb_list_ports", "arguments": {}},
    ]


async def call(session: ClientSession, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    response = await session.call_tool(name, arguments or {})
    text = "".join(getattr(item, "text", "") for item in response.content)
    return json.loads(text)


async def measure_direct(session: ClientSession, operations: list[dict[str, Any]]) -> float:
    started = time.perf_counter()
    for operation in operations:
        response = await call(session, operation["tool"], operation["arguments"])
        if not response.get("ok"):
            raise RuntimeError(f"{operation['tool']} failed: {response.get('errors')}")
    return (time.perf_counter() - started) * 1000


async def measure_batch(session: ClientSession, operations: list[dict[str, Any]], mode: str) -> float:
    started = time.perf_counter()
    response = await call(
        session,
        "wb_batch",
        {
            "mode": mode,
            "stop_on_error": mode == "sequential",
            "return_mode": "summary",
            "operations": operations,
        },
    )
    if not response.get("ok"):
        raise RuntimeError(f"wb_batch failed: {response.get('errors')}")
    counts = response["result"]["counts"]
    if counts["failed"] or counts["skipped"]:
        raise RuntimeError(f"wb_batch child operation failed: {response['result']['operations']}")
    return (time.perf_counter() - started) * 1000


def summarize(samples: list[float]) -> dict[str, float]:
    return {
        "median_ms": round(statistics.median(samples), 2),
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
    }


async def run(arguments: argparse.Namespace) -> int:
    operations = build_operations(arguments.root, arguments.path, arguments.max_entries)
    async with streamablehttp_client(arguments.url) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            if "wb_batch" not in {tool.name for tool in tools.tools}:
                raise RuntimeError("Connected server does not expose wb_batch")

            direct = [await measure_direct(session, operations) for _ in range(arguments.iterations)]
            sequential = [
                await measure_batch(session, operations, "sequential") for _ in range(arguments.iterations)
            ]
            parallel = [await measure_batch(session, operations, "parallel") for _ in range(arguments.iterations)]

    direct_summary = summarize(direct)
    sequential_summary = summarize(sequential)
    parallel_summary = summarize(parallel)
    result = {
        "url": arguments.url,
        "root": arguments.root,
        "path": arguments.path,
        "iterations": arguments.iterations,
        "operations_per_iteration": len(operations),
        "client_mcp_calls_per_iteration": {
            "direct": len(operations),
            "sequential_batch": 1,
            "parallel_batch": 1,
        },
        "direct": direct_summary,
        "sequential_batch": sequential_summary,
        "parallel_batch": parallel_summary,
        "median_speedup": {
            "sequential_batch": round(direct_summary["median_ms"] / sequential_summary["median_ms"], 2),
            "parallel_batch": round(direct_summary["median_ms"] / parallel_summary["median_ms"], 2),
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Benchmark direct MCP calls against wb_batch")
    parser.add_argument("--url", default="http://127.0.0.1:27677/mcp")
    parser.add_argument("--root", default="workspace-bridge-source")
    parser.add_argument("--path", default="")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--max-entries", type=int, default=20)
    return parser


def main() -> int:
    arguments = build_parser().parse_args()
    if arguments.iterations < 1:
        raise SystemExit("--iterations must be at least 1")
    return asyncio.run(run(arguments))


if __name__ == "__main__":
    raise SystemExit(main())
