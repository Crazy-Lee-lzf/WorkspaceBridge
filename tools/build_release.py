from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path


def read_version(root: Path) -> str:
    with (root / "pyproject.toml").open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def release_label(version: str) -> str:
    match = re.fullmatch(r"(\d+\.\d+\.\d+)b(\d+)", version)
    if match:
        return f"{match.group(1)}-beta.{match.group(2)}"
    return version


def require_clean_git(root: Path) -> None:
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    if result.stdout.strip():
        raise RuntimeError("Git working tree must be clean before building release artifacts")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(root: Path, output: Path, allow_dirty: bool = False) -> list[Path]:
    if not allow_dirty:
        require_clean_git(root)
    version = read_version(root)
    label = release_label(version)
    output.mkdir(parents=True, exist_ok=True)

    source_zip = output / f"WorkspaceBridge-v{label}.zip"
    if source_zip.exists():
        source_zip.unlink()
    subprocess.run(
        [
            "git",
            "archive",
            "--format=zip",
            f"--prefix=WorkspaceBridge-v{label}/",
            "-o",
            str(source_zip),
            "HEAD",
        ],
        cwd=root,
        check=True,
    )

    for old_wheel in output.glob("workspace_bridge-*.whl"):
        old_wheel.unlink()
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "--wheel-dir", str(output)],
        cwd=root,
        check=True,
    )
    wheels = sorted(output.glob("workspace_bridge-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Expected exactly one wheel, found {len(wheels)}")

    artifacts = [source_zip, wheels[0]]
    checksums = output / "SHA256SUMS.txt"
    checksums.write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in artifacts),
        encoding="ascii",
        newline="\n",
    )
    return [*artifacts, checksums]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build clean WorkspaceBridge release artifacts")
    parser.add_argument("--output", default="dist", help="Artifact output directory")
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow a dirty tree; git archive still packages committed HEAD only",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = Path(args.output)
    if not output.is_absolute():
        output = root / output
    artifacts = build(root, output, allow_dirty=args.allow_dirty)
    for artifact in artifacts:
        print(f"{artifact.name}\t{artifact.stat().st_size}\t{sha256(artifact)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
