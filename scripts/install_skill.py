#!/usr/bin/env python3
"""Install the canonical meme-radar skill without overwriting existing data."""

import argparse
import shutil
import sys
from pathlib import Path
from typing import List, Optional, Sequence


HOST_DIRS = {
    "codex": Path(".agents/skills"),
    "claude": Path(".claude/skills"),
    "dsh": Path(".dsh/skills"),
}
HOSTS = ("codex", "claude", "dsh")
SKILL_NAME = "meme-radar"


def install_destinations(
    host: str, home: Path, project_root: Optional[Path]
) -> List[Path]:
    """Return the requested host destinations in a stable host order."""
    if host == "all":
        selected_hosts = HOSTS
    elif host in HOST_DIRS:
        selected_hosts = (host,)
    else:
        raise ValueError("unsupported host: %s" % host)

    root = project_root if project_root is not None else home
    return [root / HOST_DIRS[selected_host] / SKILL_NAME for selected_host in selected_hosts]


def _destination_exists(destination: Path) -> bool:
    """Treat both ordinary and broken symbolic links as existing destinations."""
    return destination.exists() or destination.is_symlink()


def install_one(source: Path, destination: Path, mode: str, dry_run: bool) -> str:
    """Install one canonical payload, refusing to replace any destination."""
    if mode not in ("copy", "symlink"):
        raise ValueError("unsupported install mode: %s" % mode)
    if _destination_exists(destination):
        raise FileExistsError("destination already exists: %s" % destination)

    action = "%s %s -> %s" % (mode, source, destination)
    if dry_run:
        return action

    destination.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        destination.symlink_to(source.resolve(), target_is_directory=True)
        return action

    claimed = False
    try:
        destination.mkdir(exist_ok=False)
        claimed = True
        shutil.copytree(
            str(source),
            str(destination),
            dirs_exist_ok=True,
            symlinks=True,
        )
        return action
    except Exception:
        if claimed:
            shutil.rmtree(str(destination), ignore_errors=True)
        raise


def _remove_created(destination: Path, mode: str) -> None:
    """Remove a destination known to have been created by this invocation."""
    if mode == "symlink":
        destination.unlink()
    else:
        shutil.rmtree(str(destination))


def _canonical_source() -> Path:
    return Path(__file__).resolve().parents[1] / "skills" / SKILL_NAME


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely install the canonical meme-radar skill."
    )
    parser.add_argument("--host", required=True, choices=(*HOSTS, "all"))
    parser.add_argument("--project", type=Path)
    parser.add_argument("--mode", default="copy", choices=("copy", "symlink"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    source = _canonical_source()
    if not source.is_dir() or not (source / "SKILL.md").is_file():
        print("error: canonical skill payload is missing: %s" % source, file=sys.stderr)
        return 2

    destinations = install_destinations(args.host, Path.home(), args.project)
    conflicts = [
        destination for destination in destinations if _destination_exists(destination)
    ]
    if conflicts:
        for destination in conflicts:
            print("error: destination already exists: %s" % destination, file=sys.stderr)
        return 2

    created = []
    try:
        for destination in destinations:
            action = install_one(source, destination, args.mode, args.dry_run)
            print(action)
            if not args.dry_run:
                created.append(destination)
    except Exception as error:
        for destination in reversed(created):
            try:
                _remove_created(destination, args.mode)
            except OSError as rollback_error:
                print(
                    "error: could not roll back %s: %s" % (destination, rollback_error),
                    file=sys.stderr,
                )
        print("error: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
