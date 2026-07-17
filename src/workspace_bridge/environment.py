"""Environment normalization helpers."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

_WINDOWS_VARIABLE = re.compile(r"%([^%]+)%")


def normalized_environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return an environment with essential Windows variables resolved."""
    source = base or os.environ
    if os.name != "nt":
        return {str(key): str(value) for key, value in source.items()}

    environment = {str(key).upper(): str(value) for key, value in source.items()}
    system_root = environment.get("SYSTEMROOT") or environment.get("WINDIR") or r"C:\Windows"
    system_drive = environment.get("SYSTEMDRIVE") or Path(system_root).drive or "C:"

    user_profile = environment.get("USERPROFILE") or environment.get("HOME")
    if not user_profile:
        temp_path = environment.get("TEMP") or environment.get("TMP")
        if temp_path:
            temp = Path(temp_path)
            parts = [part.casefold() for part in temp.parts]
            if "appdata" in parts:
                appdata_index = parts.index("appdata")
                user_profile = str(Path(*temp.parts[:appdata_index]))
    if not user_profile:
        username = environment.get("USERNAME") or "Default"
        user_profile = str(Path(system_drive + "\\") / "Users" / username)

    home_drive = Path(user_profile).drive or system_drive
    home_path = str(Path(user_profile)).removeprefix(home_drive) or "\\"
    defaults = {
        "SYSTEMROOT": system_root,
        "WINDIR": system_root,
        "SYSTEMDRIVE": system_drive,
        "COMSPEC": str(Path(system_root) / "System32" / "cmd.exe"),
        "PROGRAMDATA": str(Path(system_drive + "\\") / "ProgramData"),
        "USERPROFILE": user_profile,
        "HOMEDRIVE": home_drive,
        "HOMEPATH": home_path,
        "APPDATA": str(Path(user_profile) / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(Path(user_profile) / "AppData" / "Local"),
        "TEMP": str(Path(user_profile) / "AppData" / "Local" / "Temp"),
        "TMP": str(Path(user_profile) / "AppData" / "Local" / "Temp"),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC",
    }
    for key, value in defaults.items():
        environment.setdefault(key, value)

    for key, value in list(environment.items()):
        expanded = value
        for _ in range(4):
            updated = _WINDOWS_VARIABLE.sub(
                lambda match: environment.get(match.group(1).upper(), match.group(0)),
                expanded,
            )
            if updated == expanded:
                break
            expanded = updated
        environment[key] = expanded
    return environment
