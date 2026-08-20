#!/usr/bin/env python3
"""Install the canonical meme-radar skill without overwriting existing data."""

import argparse
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import List, NamedTuple, Optional, Sequence


HOST_DIRS = {
    "codex": Path(".agents/skills"),
    "claude": Path(".claude/skills"),
    "dsh": Path(".dsh/skills"),
}
HOSTS = ("codex", "claude", "dsh")
SKILL_NAME = "meme-radar"


class OwnershipReceipt(NamedTuple):
    destination: Path
    mode: str
    device: int
    inode: int
    file_type: int
    symlink_target: Optional[str]


class InstallResult(NamedTuple):
    action: str
    receipt: Optional[OwnershipReceipt]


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


def _same_owner(receipt: OwnershipReceipt) -> bool:
    """Return whether a destination still has the captured filesystem identity."""
    current = os.lstat(str(receipt.destination))
    current_type = stat.S_IFMT(current.st_mode)
    if (
        current.st_dev != receipt.device
        or current.st_ino != receipt.inode
        or current_type != receipt.file_type
    ):
        return False
    if current_type == stat.S_IFLNK:
        return os.readlink(str(receipt.destination)) == receipt.symlink_target
    return True


def _capture_receipt(destination: Path, mode: str) -> OwnershipReceipt:
    """Capture and validate the identity created by an atomic claim."""
    expected_type = stat.S_IFLNK if mode == "symlink" else stat.S_IFDIR
    try:
        claimed = os.lstat(str(destination))
        claimed_type = stat.S_IFMT(claimed.st_mode)
        if claimed_type != expected_type:
            raise RuntimeError("claimed destination has unexpected file type")
        symlink_target = (
            os.readlink(str(destination)) if claimed_type == stat.S_IFLNK else None
        )
        receipt = OwnershipReceipt(
            destination=destination,
            mode=mode,
            device=claimed.st_dev,
            inode=claimed.st_ino,
            file_type=claimed_type,
            symlink_target=symlink_target,
        )
        if not _same_owner(receipt):
            raise RuntimeError("claimed destination changed during receipt capture")
    except (OSError, RuntimeError) as error:
        print(
            "warning: ownership changed; skipped ownership capture: %s"
            % destination,
            file=sys.stderr,
        )
        raise RuntimeError(
            "ownership changed while capturing claim: %s" % destination
        ) from error
    return receipt


def install_one(
    source: Path, destination: Path, mode: str, dry_run: bool
) -> InstallResult:
    """Install one canonical payload, refusing to replace any destination."""
    if mode not in ("copy", "symlink"):
        raise ValueError("unsupported install mode: %s" % mode)
    if _destination_exists(destination):
        raise FileExistsError("destination already exists: %s" % destination)

    action = "%s %s -> %s" % (mode, source, destination)
    if dry_run:
        return InstallResult(action=action, receipt=None)

    destination.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        destination.symlink_to(source.resolve(), target_is_directory=True)
        receipt = _capture_receipt(destination, mode)
        return InstallResult(action=action, receipt=receipt)

    receipt = None
    try:
        destination.mkdir(exist_ok=False)
        receipt = _capture_receipt(destination, mode)
        shutil.copytree(
            str(source),
            str(destination),
            dirs_exist_ok=True,
            symlinks=True,
        )
        return InstallResult(action=action, receipt=receipt)
    except Exception:
        if receipt is not None:
            _remove_if_owned(receipt, "partial cleanup")
        raise


def _remove_created(destination: Path, mode: str) -> None:
    """Remove a destination known to have been created by this invocation."""
    if mode == "symlink":
        destination.unlink()
    else:
        shutil.rmtree(str(destination))


def _remove_if_owned(receipt: OwnershipReceipt, phase: str) -> bool:
    """Remove a destination only while it still matches its claim receipt."""
    try:
        same_owner = _same_owner(receipt)
    except FileNotFoundError:
        return False
    if not same_owner:
        print(
            "warning: ownership changed; skipped %s: %s"
            % (phase, receipt.destination),
            file=sys.stderr,
        )
        return False
    try:
        _remove_created(receipt.destination, receipt.mode)
    except FileNotFoundError:
        return False
    return True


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
            result = install_one(source, destination, args.mode, args.dry_run)
            print(result.action)
            if result.receipt is not None:
                created.append(result.receipt)
    except Exception as error:
        for receipt in reversed(created):
            try:
                _remove_if_owned(receipt, "rollback")
            except OSError as rollback_error:
                print(
                    "error: could not roll back %s: %s"
                    % (receipt.destination, rollback_error),
                    file=sys.stderr,
                )
        print("error: %s" % error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
