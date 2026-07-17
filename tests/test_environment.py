from workspace_bridge.environment import normalized_environment


def test_windows_environment_expands_system_drive(monkeypatch) -> None:
    monkeypatch.setattr("workspace_bridge.environment.os.name", "nt")
    result = normalized_environment(
        {
            "SYSTEMROOT": r"C:\Windows",
            "USERPROFILE": r"C:\Users\Developer",
            "PROGRAMDATA": r"%SystemDrive%\ProgramData",
        }
    )
    assert result["SYSTEMDRIVE"] == "C:"
    assert result["PROGRAMDATA"] == r"C:\ProgramData"
    assert result["LOCALAPPDATA"] == r"C:\Users\Developer\AppData\Local"
