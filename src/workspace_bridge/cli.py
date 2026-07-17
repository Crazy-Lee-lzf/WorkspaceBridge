"""Command-line management for WorkspaceBridge."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import psutil

from .config import Config, load_config
from .environment import normalized_environment


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_config_path() -> Path:
    value = os.environ.get("WORKSPACE_BRIDGE_CONFIG")
    return Path(value).expanduser().resolve() if value else project_root() / "config" / "workspace-bridge.toml"


def read_pid(config: Config) -> int | None:
    path = Path(config.state.pid_file)
    if not path.is_file():
        return None
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def process_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        return psutil.Process(pid).is_running()
    except psutil.Error:
        return False


def health_url(config: Config) -> str:
    host = config.server.host
    if host in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    return f"http://{host}:{config.server.port}/healthz"


def service_healthy(config: Config, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(health_url(config), timeout=timeout) as response:
            return response.status == 200 and response.read().strip() == b"ok"
    except (OSError, urllib.error.URLError):
        return False


def port_in_use(host: str, port: int) -> bool:
    target = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((target, port)) == 0


def stop_process_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.Error:
        return
    children = parent.children(recursive=True)
    for process in children:
        try:
            process.terminate()
        except psutil.Error:
            pass
    try:
        parent.terminate()
    except psutil.Error:
        pass
    _, alive = psutil.wait_procs(children + [parent], timeout=5)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            pass


def command_run(config_path: Path, extra: list[str]) -> int:
    from .server import main as server_main
    return server_main(["--config", str(config_path), *extra])


def command_start(config_path: Path, config: Config) -> int:
    pid = read_pid(config)
    if process_alive(pid) and service_healthy(config):
        print(f"WorkspaceBridge is already running (PID {pid}).")
        return 0
    if port_in_use(config.server.host, config.server.port):
        print(f"Port {config.server.port} is already in use by another process.", file=sys.stderr)
        return 2

    log_path = Path(config.state.log_dir) / "launcher.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "workspace_bridge.server", "--config", str(config_path)]
    options: dict = {
        "cwd": str(project_root()),
        "stdout": open(log_path, "ab", buffering=0),
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
        "env": normalized_environment(),
    }
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        options["start_new_session"] = True

    process = subprocess.Popen(command, **options)
    deadline = time.time() + 15
    while time.time() < deadline:
        if process.poll() is not None:
            print(f"WorkspaceBridge exited during startup. See {log_path}", file=sys.stderr)
            return process.returncode or 1
        if service_healthy(config, timeout=0.5):
            actual_pid = read_pid(config) or process.pid
            print(f"WorkspaceBridge started (PID {actual_pid}, port {config.server.port}).")
            return 0
        time.sleep(0.25)

    print(f"WorkspaceBridge did not become healthy. See {log_path}", file=sys.stderr)
    stop_process_tree(process.pid)
    return 1


def command_stop(config: Config) -> int:
    pid = read_pid(config)
    if not process_alive(pid):
        Path(config.state.pid_file).unlink(missing_ok=True)
        print("WorkspaceBridge is not running.")
        return 0
    stop_process_tree(pid)
    Path(config.state.pid_file).unlink(missing_ok=True)
    print(f"WorkspaceBridge stopped (PID {pid}).")
    return 0


def command_status(config: Config, as_json: bool = False) -> int:
    pid = read_pid(config)
    alive = process_alive(pid)
    healthy = service_healthy(config) if alive else False
    status = {
        "running": alive,
        "healthy": healthy,
        "pid": pid if alive else None,
        "host": config.server.host,
        "port": config.server.port,
        "mcp_url": f"http://{config.server.host}:{config.server.port}/mcp",
        "health_url": health_url(config),
        "log_file": str(Path(config.state.log_dir) / "workspace-bridge.log"),
    }
    if as_json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    elif healthy:
        print(f"WorkspaceBridge is healthy (PID {pid}, port {config.server.port}).")
    elif alive:
        print(f"WorkspaceBridge process exists but health check failed (PID {pid}).")
    else:
        print("WorkspaceBridge is stopped.")
    return 0 if healthy else 1


def command_logs(config: Config, lines: int) -> int:
    candidates = [
        Path(config.state.log_dir) / "workspace-bridge.log",
        Path(config.state.log_dir) / "launcher.log",
    ]
    found = False
    for path in candidates:
        if not path.is_file():
            continue
        found = True
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
        print(f"===== {path} =====")
        print("\n".join(content[-max(1, lines):]))
    if not found:
        print(f"No logs found in {config.state.log_dir}")
    return 0


def command_doctor(config_path: Path, config: Config) -> int:
    checks: list[tuple[str, bool, str]] = []
    checks.append(("Configuration", config_path.is_file(), str(config_path)))
    checks.append(("Python", sys.version_info >= (3, 11), sys.version.split()[0]))
    for module in ("mcp", "uvicorn", "pydantic", "psutil"):
        try:
            __import__(module)
            checks.append((f"Module {module}", True, "available"))
        except ImportError as exc:
            checks.append((f"Module {module}", False, str(exc)))
    for root in config.roots:
        path = Path(root.path)
        checks.append((f"Root {root.name}", path.is_dir(), str(path)))
    shell = config.execution.default_shell
    shell_available = bool(shutil.which(shell) or Path(shell).is_file())
    checks.append(("Default shell", shell_available, shell))
    if config.git.enabled:
        checks.append(("Git", shutil.which("git") is not None, shutil.which("git") or "not found"))
    pid = read_pid(config)
    own_service = process_alive(pid)
    checks.append(("MCP port", own_service or not port_in_use(config.server.host, config.server.port), str(config.server.port)))

    failed = 0
    for name, ok, detail in checks:
        marker = "OK" if ok else "FAIL"
        print(f"[{marker}] {name}: {detail}")
        failed += 0 if ok else 1
    return 0 if failed == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="workspace-bridge", description="Manage WorkspaceBridge")
    parser.add_argument("--config", type=Path, default=default_config_path())
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("run", help="Run in the foreground")
    subparsers.add_parser("start", help="Start in the background")
    subparsers.add_parser("stop", help="Stop the background service")
    subparsers.add_parser("restart", help="Restart the background service")
    status = subparsers.add_parser("status", help="Show service status")
    status.add_argument("--json", action="store_true")
    logs = subparsers.add_parser("logs", help="Show recent log lines")
    logs.add_argument("--lines", type=int, default=100)
    subparsers.add_parser("doctor", help="Check configuration and dependencies")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments, extra = parser.parse_known_args(argv)
    config_path = arguments.config.expanduser().resolve()
    if not config_path.is_file():
        print(f"Configuration not found: {config_path}", file=sys.stderr)
        return 2
    config = load_config(config_path)

    if arguments.command == "run":
        return command_run(config_path, extra)
    if arguments.command == "start":
        return command_start(config_path, config)
    if arguments.command == "stop":
        return command_stop(config)
    if arguments.command == "restart":
        command_stop(config)
        return command_start(config_path, config)
    if arguments.command == "status":
        return command_status(config, arguments.json)
    if arguments.command == "logs":
        return command_logs(config, arguments.lines)
    if arguments.command == "doctor":
        return command_doctor(config_path, config)
    parser.error(f"Unknown command: {arguments.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
