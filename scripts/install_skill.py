#!/usr/bin/env python3
"""Install the canonical meme-radar skill without overwriting existing data."""

import argparse
import os
import sys
from pathlib import Path
from typing import List, NamedTuple, Optional, Sequence, Tuple


HOST_DIRS = {
    "codex": Path(".agents/skills"),
    "claude": Path(".claude/skills"),
    "dsh": Path(".dsh/skills"),
}
HOSTS = ("codex", "claude", "dsh")
SKILL_NAME = "meme-radar"


class SnapshotEntry(NamedTuple):
    relative_path: Path
    kind: str
    data: Optional[bytes]
    symlink_target: Optional[str]
    symlink_is_directory: bool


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


def _snapshot_payload(source: Path) -> Tuple[SnapshotEntry, ...]:
    """Read a payload into immutable records before any final destination claim."""
    snapshot = []

    def visit(directory: Path, relative_directory: Path) -> None:
        with os.scandir(str(directory)) as children:
            ordered_children = sorted(children, key=lambda child: child.name)
        for child in ordered_children:
            child_path = Path(child.path)
            relative_path = relative_directory / child.name
            if child.is_symlink():
                snapshot.append(
                    SnapshotEntry(
                        relative_path=relative_path,
                        kind="symlink",
                        data=None,
                        symlink_target=os.readlink(str(child_path)),
                        symlink_is_directory=child.is_dir(),
                    )
                )
            elif child.is_dir(follow_symlinks=False):
                snapshot.append(
                    SnapshotEntry(
                        relative_path=relative_path,
                        kind="directory",
                        data=None,
                        symlink_target=None,
                        symlink_is_directory=False,
                    )
                )
                visit(child_path, relative_path)
            elif child.is_file(follow_symlinks=False):
                with open(str(child_path), "rb") as source_file:
                    data = source_file.read()
                snapshot.append(
                    SnapshotEntry(
                        relative_path=relative_path,
                        kind="file",
                        data=data,
                        symlink_target=None,
                        symlink_is_directory=False,
                    )
                )
            else:
                raise ValueError("unsupported source entry: %s" % child_path)
    visit(source, Path())
    return tuple(snapshot)


def _materialize_snapshot(
    snapshot: Sequence[SnapshotEntry], destination: Path
) -> None:
    """Create every snapshotted child exclusively under a claimed root."""
    for entry in snapshot:
        target = destination / entry.relative_path
        if entry.kind == "directory":
            target.mkdir(exist_ok=False)
        elif entry.kind == "file":
            with open(str(target), "xb") as destination_file:
                destination_file.write(entry.data if entry.data is not None else b"")
        elif entry.kind == "symlink":
            target.symlink_to(
                entry.symlink_target,
                target_is_directory=entry.symlink_is_directory,
            )
        else:
            raise ValueError("unsupported snapshot entry: %s" % entry.relative_path)


def _install_one(
    source: Path,
    destination: Path,
    mode: str,
    dry_run: bool,
    snapshot: Optional[Sequence[SnapshotEntry]],
) -> str:
    """Install from a supplied snapshot while preserving the public action text."""
    if mode not in ("copy", "symlink"):
        raise ValueError("unsupported install mode: %s" % mode)
    if _destination_exists(destination):
        raise FileExistsError("destination already exists: %s" % destination)

    action = "%s %s -> %s" % (mode, source, destination)
    if dry_run:
        return action

    destination.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        expected_target = str(source.resolve())
        destination.symlink_to(expected_target, target_is_directory=True)
        try:
            target_matches = (
                destination.is_symlink()
                and os.readlink(str(destination)) == expected_target
            )
        except OSError:
            target_matches = False
        if not target_matches:
            raise RuntimeError(
                "symlink destination has unexpected target: %s" % destination
            )
        return action

    if snapshot is None:
        raise ValueError("copy snapshot is required")
    destination.mkdir(exist_ok=False)
    _materialize_snapshot(snapshot, destination)
    return action


def install_one(
    source: Path, destination: Path, mode: str, dry_run: bool
) -> str:
    """Install one canonical payload, refusing to replace any destination."""
    if mode not in ("copy", "symlink"):
        raise ValueError("unsupported install mode: %s" % mode)
    if _destination_exists(destination):
        raise FileExistsError("destination already exists: %s" % destination)
    snapshot = None
    if mode == "copy" and not dry_run:
        snapshot = _snapshot_payload(source)
    return _install_one(source, destination, mode, dry_run, snapshot)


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

    installed = []
    current_index = 0
    try:
        snapshot = None
        if args.mode == "copy" and not args.dry_run:
            snapshot = _snapshot_payload(source)
        for current_index, destination in enumerate(destinations):
            action = _install_one(
                source,
                destination,
                args.mode,
                args.dry_run,
                snapshot,
            )
            if not args.dry_run:
                installed.append(destination)
            print(action)
    except Exception as error:
        for destination in installed:
            print(
                "warning: installed/preserved: %s" % destination,
                file=sys.stderr,
            )
        current = destinations[current_index]
        if current not in installed:
            try:
                current_exists = _destination_exists(current)
            except OSError:
                current_exists = True
            if current_exists:
                current_status = "partial-or-ownership-unknown/preserved"
            else:
                current_status = "failed/not installed"
            print(
                "warning: %s: %s" % (current_status, current),
                file=sys.stderr,
            )
        for destination in destinations[current_index + 1 :]:
            print(
                "warning: not attempted: %s" % destination,
                file=sys.stderr,
            )
        print("error: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
