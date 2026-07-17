"""Shell command approval / dangerous-command detection for WorkspaceBridge.

Version 1: high-risk commands are REJECTED outright — no automatic approval.
"""

from __future__ import annotations

import re
from typing import Optional

# Commands that are ALWAYS rejected in v1
DANGEROUS_COMMANDS = [
    "sudo", "su",
    "mount", "umount",
    "mkfs", "fdisk", "parted", "mkswap", "swapon", "swapoff",
    "shutdown", "reboot", "halt", "poweroff", "init",
    "iptables", "nft", "ufw", "firewall-cmd",
    "chown", "chmod 777",
    "passwd", "chpasswd",
    "format", "diskpart", "bcdedit",
    "shutdown", "reboot", "halt", "poweroff",
]

# Patterns that are blocked if the command contains them
DANGEROUS_PATTERNS = [
    r">\s*/etc/",           # write to /etc
    r">\s*/root/",          # write to /root
    r">\s*/home/",          # write to other homes
    r"/etc/shadow",         # read shadow
    r"/etc/passwd",         # modify passwd
    r"~/.ssh",              # access SSH keys
    r"\.ssh/id_",           # SSH private keys
    r"credentials",         # cloud credentials
    r"\.aws/credentials",
    r"\.aws/config",
    r"\.config/gcloud",
    r"kubeconfig",
    r"docker\.sock",
    r"curl.*\|.*sh",        # download and execute
    r"curl.*\|.*bash",
    r"wget.*\|.*sh",
    r"wget.*\|.*bash",
    r"nc\s+-[lL]",          # netcat listener
    r"chmod\s+777",
    r"chmod\s+-R\s+777",
    r"(?i)\b(?:del|erase)\s+/[sqf]*\s+[a-z]:[\\/](?:\s|$)",
    r"(?i)\b(?:rd|rmdir)\s+/s(?:\s+/q)?\s+[a-z]:[\\/](?:\s|$)",
    r"(?i)\bremove-item\b[^\r\n]*-[^\r\n]*recurse[^\r\n]*-[^\r\n]*force[^\r\n]*[a-z]:[\\/]",
    r"(?i)\bset-executionpolicy\b",
    r"(?i)\b(?:stop-computer|restart-computer)\b",
]


def audit_command(command: str) -> tuple[bool, Optional[str]]:
    """Audit a shell command for dangerous operations.

    Returns (allowed, reason_if_rejected).
    """
    stripped = command.strip()

    # Check exact dangerous commands
    cmd_parts = stripped.split()
    if not cmd_parts:
        return False, "Empty command"

    base_cmd = cmd_parts[0]

    for danger in DANGEROUS_COMMANDS:
        if base_cmd == danger or stripped.startswith(danger + " "):
            return False, f"Dangerous command blocked: {danger}"

    # Check dangerous patterns
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, stripped):
            return False, f"Dangerous pattern detected: {pattern}"

    # Check for absolute path access outside allowed roots (heuristic)
    abs_paths = re.findall(r'(/[^\s]+)', stripped)
    for path in abs_paths:
        if path.startswith("/root/") or path.startswith("/home/") or path.startswith("/etc/"):
            return False, f"Access to restricted directory blocked: {path}"

    return True, None


def summarize_command(command: str, max_len: int = 200) -> str:
    """Create a safe, readable summary of a command for audit logs."""
    summary = command.strip()
    if len(summary) > max_len:
        summary = summary[:max_len - 3] + "..."
    # Redact potential secrets in the summary
    summary = re.sub(r'(password|secret|key|token)[=\s]+["\']?[^\s"\'&|;]+["\']?',
                     r'\1=[REDACTED]', summary, flags=re.IGNORECASE)
    return summary
