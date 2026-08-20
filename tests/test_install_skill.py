import hashlib
import importlib.util
import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
INSTALLER_PATH = ROOT / "scripts" / "install_skill.py"
SOURCE = ROOT / "skills" / "meme-radar"


def replace_with_directory(path, text="competitor"):
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(str(path))
    path.mkdir(parents=True)
    (path / "sentinel.txt").write_text(text, encoding="utf-8")


def replace_with_symlink(path, target):
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(str(path))
    path.symlink_to(target, target_is_directory=True)


class InstallSkillTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(INSTALLER_PATH.is_file(), "installer module is missing")
        spec = importlib.util.spec_from_file_location("install_skill", INSTALLER_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.installer = module

    def test_user_destinations_for_all_hosts(self):
        # Catches a host mapping or user-scope resolution regression.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            self.assertEqual(
                [
                    home / ".agents/skills/meme-radar",
                    home / ".claude/skills/meme-radar",
                    home / ".dsh/skills/meme-radar",
                ],
                self.installer.install_destinations("all", home, None),
            )

    def test_project_destination_uses_project_root(self):
        # Catches project installs accidentally using the user home.
        with tempfile.TemporaryDirectory() as temporary_home, tempfile.TemporaryDirectory() as temporary_project:
            self.assertEqual(
                [Path(temporary_project) / ".claude/skills/meme-radar"],
                self.installer.install_destinations(
                    "claude", Path(temporary_home), Path(temporary_project)
                ),
            )

    def test_copy_installs_only_canonical_payload(self):
        # Catches copying repository files beyond the canonical skill payload.
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = Path(temporary_directory) / "installed"
            result = self.installer.install_one(SOURCE, destination, "copy", False)
            self.assertEqual("copy %s -> %s" % (SOURCE, destination), result.action)
            self.assertIsNotNone(result.receipt)
            self.assertEqual(destination, result.receipt.destination)
            self.assertEqual("copy", result.receipt.mode)
            expected = sorted(
                path.relative_to(SOURCE).as_posix()
                for path in SOURCE.rglob("*")
                if path.is_file()
            )
            actual = sorted(
                path.relative_to(destination).as_posix()
                for path in destination.rglob("*")
                if path.is_file()
            )
            self.assertEqual(expected, actual)
            self.assertFalse((destination / "README.md").exists())

    def test_all_host_payloads_are_byte_identical(self):
        # Catches host-specific copy drift or incomplete payload copies.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            for destination in destinations:
                self.installer.install_one(SOURCE, destination, "copy", False)
            manifests = []
            for destination in destinations:
                manifests.append(
                    sorted(
                        (
                            path.relative_to(destination).as_posix(),
                            hashlib.sha256(path.read_bytes()).hexdigest(),
                        )
                        for path in destination.rglob("*")
                        if path.is_file()
                    )
                )
            self.assertEqual(manifests[0], manifests[1])
            self.assertEqual(manifests[1], manifests[2])

    def test_symlink_targets_canonical_payload(self):
        # Catches symlinks targeting a CWD-relative or noncanonical source.
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = Path(temporary_directory) / "installed"
            result = self.installer.install_one(
                SOURCE, destination, "symlink", False
            )
            self.assertEqual(
                "symlink %s -> %s" % (SOURCE, destination), result.action
            )
            self.assertIsNotNone(result.receipt)
            self.assertEqual(destination, result.receipt.destination)
            self.assertEqual("symlink", result.receipt.mode)
            self.assertEqual(str(SOURCE.resolve()), result.receipt.symlink_target)
            self.assertTrue(destination.is_symlink())
            self.assertEqual(SOURCE.resolve(), destination.resolve())

    def test_dry_run_makes_no_changes(self):
        # Catches dry-run creating parents or an installation destination.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destination = self.installer.install_destinations("codex", home, None)[0]
            result = self.installer.install_one(SOURCE, destination, "copy", True)
            self.assertIn("copy", result.action)
            self.assertIsNone(result.receipt)
            self.assertFalse((home / ".agents").exists())
            self.assertFalse(destination.exists())

    def test_existing_destination_is_refused_without_changes(self):
        # Catches destructive overwrite of an existing destination.
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = Path(temporary_directory) / "installed"
            destination.mkdir()
            sentinel = destination / "sentinel.txt"
            sentinel.write_text("preserve me", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                self.installer.install_one(SOURCE, destination, "copy", False)
            self.assertEqual("preserve me", sentinel.read_text(encoding="utf-8"))

            broken_destination = Path(temporary_directory) / "broken"
            broken_destination.symlink_to(Path(temporary_directory) / "missing")
            with self.assertRaises(FileExistsError):
                self.installer.install_one(SOURCE, broken_destination, "symlink", False)
            self.assertTrue(broken_destination.is_symlink())

    def test_all_preflights_conflicts_before_any_write(self):
        # Catches multi-host installs writing an earlier host before a later conflict.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            destinations[1].parent.mkdir(parents=True)
            destinations[1].mkdir()
            result = self.installer.main(
                ["--host", "all", "--project", str(home)]
            )
            self.assertEqual(2, result)
            self.assertFalse((home / ".agents").exists())
            self.assertFalse(destinations[0].exists())
            self.assertTrue(destinations[1].is_dir())
            self.assertFalse((home / ".dsh").exists())
            self.assertFalse(destinations[2].exists())

    def test_dry_run_from_unrelated_cwd_uses_installer_source(self):
        # Catches source resolution regressing from the installer file to the CWD.
        with tempfile.TemporaryDirectory() as temporary_home, tempfile.TemporaryDirectory() as temporary_cwd:
            home = Path(temporary_home)
            unrelated_cwd = Path(temporary_cwd)
            original_cwd = Path.cwd()
            output = io.StringIO()
            try:
                with mock.patch.dict(os.environ, {"HOME": str(home)}):
                    os.chdir(str(unrelated_cwd))
                    with redirect_stdout(output):
                        result = self.installer.main(["--host", "all", "--dry-run"])
            finally:
                os.chdir(str(original_cwd))

            destinations = self.installer.install_destinations("all", home, None)
            actions = output.getvalue().splitlines()
            self.assertEqual(0, result)
            self.assertEqual(
                ["copy %s -> %s" % (SOURCE, destination) for destination in destinations],
                actions,
            )
            self.assertEqual([], list(unrelated_cwd.iterdir()))
            for host_tree in (".agents", ".claude", ".dsh"):
                self.assertFalse((home / host_tree).exists())

    def test_copy_race_refuses_new_destination_without_clobber(self):
        # Catches a race that replaces a destination created after preflight.
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = Path(temporary_directory) / "installed"
            original_mkdir = Path.mkdir

            def competing_mkdir(path, *args, **kwargs):
                if path == destination:
                    original_mkdir(path, *args, **kwargs)
                    (path / "sentinel.txt").write_text("competitor", encoding="utf-8")
                return original_mkdir(path, *args, **kwargs)

            with mock.patch.object(Path, "mkdir", new=competing_mkdir):
                with self.assertRaises(FileExistsError):
                    self.installer.install_one(SOURCE, destination, "copy", False)
            self.assertEqual(
                "competitor", (destination / "sentinel.txt").read_text(encoding="utf-8")
            )

    def test_all_rolls_back_only_destinations_created_by_current_run(self):
        # Catches failed multi-host installs leaving partial installs or removing sentinels.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            sentinel_parent = destinations[2].parent
            sentinel_parent.mkdir(parents=True)
            sentinel = sentinel_parent / "keep.txt"
            sentinel.write_text("keep", encoding="utf-8")
            original_install_one = self.installer.install_one

            def fail_on_dsh(source, destination, mode, dry_run):
                if destination == destinations[2]:
                    raise RuntimeError("simulated failure")
                return original_install_one(source, destination, mode, dry_run)

            with mock.patch.object(self.installer, "install_one", side_effect=fail_on_dsh):
                result = self.installer.main(
                    ["--host", "all", "--project", str(home)]
                )
            self.assertEqual(2, result)
            self.assertFalse(destinations[0].exists())
            self.assertFalse(destinations[1].exists())
            self.assertEqual("keep", sentinel.read_text(encoding="utf-8"))

    def test_all_copy_rollback_preserves_concurrent_replacement(self):
        # Catches rollback deleting a competitor directory that replaced our claim.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            original_install_one = self.installer.install_one

            def fail_on_dsh(source, destination, mode, dry_run):
                if destination == destinations[2]:
                    replace_with_directory(destinations[0])
                    raise RuntimeError("later host failed")
                return original_install_one(source, destination, mode, dry_run)

            errors = io.StringIO()
            with mock.patch.object(
                self.installer, "install_one", side_effect=fail_on_dsh
            ), redirect_stderr(errors):
                result = self.installer.main(
                    ["--host", "all", "--project", str(home)]
                )

            self.assertEqual(2, result)
            self.assertTrue((destinations[0] / "sentinel.txt").is_file())
            self.assertEqual(
                "competitor",
                (destinations[0] / "sentinel.txt").read_text(encoding="utf-8"),
            )
            self.assertFalse(destinations[1].exists())
            self.assertFalse(destinations[2].exists())
            self.assertIn("ownership changed; skipped rollback", errors.getvalue())
            self.assertIn(str(destinations[0]), errors.getvalue())

    def test_all_symlink_rollback_preserves_concurrent_replacement(self):
        # Catches rollback unlinking a competitor symlink that replaced our claim.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            competitor_target = home / "competitor-target"
            competitor_target.mkdir()
            sentinel = competitor_target / "sentinel.txt"
            sentinel.write_text("competitor", encoding="utf-8")
            original_install_one = self.installer.install_one

            def fail_on_dsh(source, destination, mode, dry_run):
                if destination == destinations[2]:
                    replace_with_symlink(destinations[0], competitor_target)
                    raise RuntimeError("later host failed")
                return original_install_one(source, destination, mode, dry_run)

            errors = io.StringIO()
            with mock.patch.object(
                self.installer, "install_one", side_effect=fail_on_dsh
            ), redirect_stderr(errors):
                result = self.installer.main(
                    [
                        "--host",
                        "all",
                        "--project",
                        str(home),
                        "--mode",
                        "symlink",
                    ]
                )

            self.assertEqual(2, result)
            self.assertTrue(destinations[0].is_symlink())
            self.assertEqual(competitor_target.resolve(), destinations[0].resolve())
            self.assertEqual("competitor", sentinel.read_text(encoding="utf-8"))
            self.assertFalse(destinations[1].exists())
            self.assertFalse(destinations[1].is_symlink())
            self.assertFalse(destinations[2].exists())
            self.assertIn("ownership changed; skipped rollback", errors.getvalue())
            self.assertIn(str(destinations[0]), errors.getvalue())

    def test_partial_copy_cleanup_preserves_replacement_after_atomic_claim(self):
        # Catches copy-failure cleanup deleting a competitor after our claim is lost.
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = Path(temporary_directory) / "installed"

            def replace_after_claim(*args, **kwargs):
                replace_with_directory(destination)
                raise RuntimeError("copy failed")

            errors = io.StringIO()
            with mock.patch.object(
                shutil, "copytree", side_effect=replace_after_claim
            ), redirect_stderr(errors):
                with self.assertRaisesRegex(RuntimeError, "copy failed"):
                    self.installer.install_one(SOURCE, destination, "copy", False)

            self.assertTrue((destination / "sentinel.txt").is_file())
            self.assertEqual(
                "competitor",
                (destination / "sentinel.txt").read_text(encoding="utf-8"),
            )
            self.assertIn(
                "ownership changed; skipped partial cleanup", errors.getvalue()
            )
            self.assertIn(str(destination), errors.getvalue())

    def test_invalid_mode_and_host_are_rejected(self):
        # Catches unsupported install selections being silently accepted.
        with tempfile.TemporaryDirectory() as temporary_directory:
            destination = Path(temporary_directory) / "installed"
            with self.assertRaises(ValueError):
                self.installer.install_one(SOURCE, destination, "replace", False)
            output = io.StringIO()
            with redirect_stdout(output), self.assertRaises(SystemExit) as error:
                self.installer.main(["--host", "unknown"])
            self.assertEqual(2, error.exception.code)
