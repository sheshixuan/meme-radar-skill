import builtins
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
            action = self.installer.install_one(SOURCE, destination, "copy", False)
            self.assertEqual("copy %s -> %s" % (SOURCE, destination), action)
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
            action = self.installer.install_one(
                SOURCE, destination, "symlink", False
            )
            self.assertEqual(
                "symlink %s -> %s" % (SOURCE, destination), action
            )
            self.assertTrue(destination.is_symlink())
            self.assertEqual(SOURCE.resolve(), destination.resolve())

    def test_dry_run_makes_no_changes(self):
        # Catches dry-run creating parents or an installation destination.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destination = self.installer.install_destinations("codex", home, None)[0]
            action = self.installer.install_one(SOURCE, destination, "copy", True)
            self.assertIn("copy", action)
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

    def test_all_preserves_prior_installations_after_later_failure(self):
        # Catches a later host failure deleting earlier byte-identical installs.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            sentinel_parent = destinations[2].parent
            sentinel_parent.mkdir(parents=True)
            sentinel = sentinel_parent / "keep.txt"
            sentinel.write_text("keep", encoding="utf-8")
            original_mkdir = Path.mkdir

            def fail_third_claim(path, *args, **kwargs):
                if path == destinations[2]:
                    raise RuntimeError("simulated failure")
                return original_mkdir(path, *args, **kwargs)

            errors = io.StringIO()
            with mock.patch.object(
                Path, "mkdir", new=fail_third_claim
            ), redirect_stderr(errors):
                result = self.installer.main(
                    ["--host", "all", "--project", str(home)]
                )
            self.assertEqual(2, result)
            self.assertTrue(destinations[0].is_dir())
            self.assertTrue(destinations[1].is_dir())
            manifests = []
            for destination in destinations[:2]:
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
            self.assertEqual("keep", sentinel.read_text(encoding="utf-8"))
            self.assertIn(
                "warning: installed/preserved: %s" % destinations[0],
                errors.getvalue(),
            )
            self.assertIn(
                "warning: installed/preserved: %s" % destinations[1],
                errors.getvalue(),
            )
            self.assertIn(
                "warning: failed/not installed: %s" % destinations[2],
                errors.getvalue(),
            )

    def test_copy_claim_window_preserves_competitor_and_refuses_leaf_overwrite(self):
        # Catches a pre-inspection competitor being mistaken for our copy claim.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            (source / "sentinel.txt").write_bytes(b"installer")
            destination = root / "installed"
            original_mkdir = Path.mkdir
            original_rmtree = shutil.rmtree

            def replace_before_mkdir_returns(path, *args, **kwargs):
                result = original_mkdir(path, *args, **kwargs)
                if path == destination:
                    original_rmtree(str(path))
                    original_mkdir(path)
                    (path / "sentinel.txt").write_bytes(b"competitor")
                return result

            with mock.patch.object(
                Path, "mkdir", new=replace_before_mkdir_returns
            ), mock.patch.object(
                shutil,
                "rmtree",
                side_effect=AssertionError("installer must not delete destination"),
            ), mock.patch.object(
                Path,
                "unlink",
                side_effect=AssertionError("installer must not unlink destination"),
            ):
                with self.assertRaises(FileExistsError):
                    self.installer.install_one(source, destination, "copy", False)

            self.assertEqual(
                b"competitor", (destination / "sentinel.txt").read_bytes()
            )

    def test_symlink_claim_window_preserves_competitor(self):
        # Catches a pre-inspection competitor link being accepted or unlinked.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            destination = root / "installed"
            competitor_target = root / "competitor-target"
            competitor_target.mkdir()
            original_symlink_to = Path.symlink_to
            original_unlink = Path.unlink

            def replace_before_symlink_returns(path, target, *args, **kwargs):
                result = original_symlink_to(path, target, *args, **kwargs)
                if path == destination:
                    original_unlink(path)
                    original_symlink_to(
                        path, competitor_target, target_is_directory=True
                    )
                return result

            with mock.patch.object(
                Path, "symlink_to", new=replace_before_symlink_returns
            ), mock.patch.object(
                Path,
                "unlink",
                side_effect=AssertionError("installer must not unlink destination"),
            ), mock.patch.object(
                shutil,
                "rmtree",
                side_effect=AssertionError("installer must not delete destination"),
            ):
                with self.assertRaisesRegex(RuntimeError, "unexpected target"):
                    self.installer.install_one(
                        source, destination, "symlink", False
                    )

            self.assertTrue(destination.is_symlink())
            self.assertEqual(competitor_target.resolve(), destination.resolve())

    def test_partial_copy_failure_preserves_destination_and_original_error(self):
        # Catches partial cleanup deleting the claim or masking the copy error.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            (source / "payload.txt").write_bytes(b"payload")
            destination = root / "installed"
            original_open = builtins.open

            def fail_destination_open(file, mode="r", *args, **kwargs):
                path = Path(file)
                if path.parent == destination and mode in ("wb", "xb"):
                    handle = original_open(file, mode, *args, **kwargs)
                    handle.write(b"partial")
                    handle.close()
                    raise RuntimeError("copy failed")
                return original_open(file, mode, *args, **kwargs)

            with mock.patch.object(
                builtins, "open", side_effect=fail_destination_open
            ), mock.patch.object(
                shutil,
                "rmtree",
                side_effect=AssertionError("installer must not delete destination"),
            ), mock.patch.object(
                Path,
                "unlink",
                side_effect=AssertionError("installer must not unlink destination"),
            ):
                with self.assertRaisesRegex(RuntimeError, "copy failed"):
                    self.installer.install_one(source, destination, "copy", False)

            self.assertTrue(destination.is_dir())
            self.assertEqual(
                b"partial", (destination / "payload.txt").read_bytes()
            )

    def test_all_copy_failure_preserves_prior_and_replaced_destinations(self):
        # Catches all-host recovery deleting successful or replaced directories.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            original_mkdir = Path.mkdir
            original_rmtree = shutil.rmtree

            def replace_first_and_fail_third(path, *args, **kwargs):
                if path == destinations[2]:
                    original_rmtree(str(destinations[0]))
                    original_mkdir(destinations[0])
                    (destinations[0] / "sentinel.txt").write_text(
                        "competitor", encoding="utf-8"
                    )
                    raise RuntimeError("later host failed")
                return original_mkdir(path, *args, **kwargs)

            errors = io.StringIO()
            with mock.patch.object(
                Path, "mkdir", new=replace_first_and_fail_third
            ), redirect_stderr(errors):
                result = self.installer.main(
                    ["--host", "all", "--project", str(home)]
                )

            self.assertEqual(2, result)
            self.assertEqual(
                "competitor",
                (destinations[0] / "sentinel.txt").read_text(encoding="utf-8"),
            )
            self.assertTrue((destinations[1] / "SKILL.md").is_file())
            self.assertFalse(destinations[2].exists())
            for destination in destinations[:2]:
                self.assertIn(
                    "warning: installed/preserved: %s" % destination,
                    errors.getvalue(),
                )
            self.assertIn(
                "warning: failed/not installed: %s" % destinations[2],
                errors.getvalue(),
            )

    def test_all_symlink_failure_preserves_prior_and_replaced_destinations(self):
        # Catches all-host recovery unlinking successful or replaced links.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            competitor_target = home / "competitor-target"
            competitor_target.mkdir()
            original_symlink_to = Path.symlink_to
            original_unlink = Path.unlink

            def replace_first_and_fail_third(path, target, *args, **kwargs):
                if path == destinations[2]:
                    original_unlink(destinations[0])
                    original_symlink_to(
                        destinations[0], competitor_target, target_is_directory=True
                    )
                    raise RuntimeError("later host failed")
                return original_symlink_to(path, target, *args, **kwargs)

            errors = io.StringIO()
            with mock.patch.object(
                Path, "symlink_to", new=replace_first_and_fail_third
            ), mock.patch.object(
                Path,
                "unlink",
                side_effect=AssertionError("installer must not unlink destination"),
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
            self.assertTrue(destinations[1].is_symlink())
            self.assertEqual(SOURCE.resolve(), destinations[1].resolve())
            self.assertFalse(destinations[2].exists())
            for destination in destinations[:2]:
                self.assertIn(
                    "warning: installed/preserved: %s" % destination,
                    errors.getvalue(),
                )
            self.assertIn(
                "warning: failed/not installed: %s" % destinations[2],
                errors.getvalue(),
            )

    def test_all_partial_current_and_not_attempted_are_reported(self):
        # Catches recovery deleting a partial path or omitting later path status.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destinations = self.installer.install_destinations("all", home, None)
            original_open = builtins.open

            def fail_second_destination_open(file, mode="r", *args, **kwargs):
                path = Path(file)
                if destinations[1] in path.parents and mode in ("wb", "xb"):
                    handle = original_open(file, mode, *args, **kwargs)
                    handle.write(b"partial")
                    handle.close()
                    raise RuntimeError("copy failed")
                return original_open(file, mode, *args, **kwargs)

            errors = io.StringIO()
            with mock.patch.object(
                builtins, "open", side_effect=fail_second_destination_open
            ), redirect_stderr(errors):
                result = self.installer.main(
                    ["--host", "all", "--project", str(home)]
                )

            self.assertEqual(2, result)
            self.assertTrue(destinations[0].is_dir())
            self.assertTrue(destinations[1].is_dir())
            self.assertFalse(destinations[2].exists())
            self.assertIn(
                "warning: installed/preserved: %s" % destinations[0],
                errors.getvalue(),
            )
            self.assertIn(
                "warning: partial-or-ownership-unknown/preserved: %s"
                % destinations[1],
                errors.getvalue(),
            )
            self.assertIn(
                "warning: not attempted: %s" % destinations[2],
                errors.getvalue(),
            )

    def test_stdout_failure_reports_completed_destination_as_installed_preserved(self):
        # Catches action-output failure downgrading a completed installation.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destination = self.installer.install_destinations(
                "codex", home, home
            )[0]
            original_print = builtins.print

            def fail_stdout(*args, **kwargs):
                if kwargs.get("file") is None:
                    raise OSError("stdout failed")
                return original_print(*args, **kwargs)

            errors = io.StringIO()
            with mock.patch.object(
                builtins, "print", side_effect=fail_stdout
            ), redirect_stderr(errors):
                result = self.installer.main(
                    ["--host", "codex", "--project", str(home)]
                )

            self.assertEqual(2, result)
            self.assertTrue((destination / "SKILL.md").is_file())
            self.assertIn(
                "warning: installed/preserved: %s" % destination,
                errors.getvalue(),
            )
            self.assertNotIn(
                "partial-or-ownership-unknown/preserved", errors.getvalue()
            )
            self.assertIn("error: stdout failed", errors.getvalue())

    def test_recovery_probe_failure_preserves_original_copy_error(self):
        # Catches recovery status inspection masking the installation exception.
        with tempfile.TemporaryDirectory() as temporary_home:
            home = Path(temporary_home)
            destination = self.installer.install_destinations(
                "codex", home, home
            )[0]
            original_open = builtins.open
            original_exists = Path.exists
            copy_failed = {"value": False}

            def fail_destination_open(file, mode="r", *args, **kwargs):
                path = Path(file)
                if destination in path.parents and mode == "xb":
                    handle = original_open(file, mode, *args, **kwargs)
                    handle.write(b"partial")
                    handle.close()
                    copy_failed["value"] = True
                    raise RuntimeError("copy failed")
                return original_open(file, mode, *args, **kwargs)

            def fail_recovery_probe(path):
                if copy_failed["value"] and path == destination:
                    raise OSError("status probe failed")
                return original_exists(path)

            errors = io.StringIO()
            with mock.patch.object(
                builtins, "open", side_effect=fail_destination_open
            ), mock.patch.object(
                Path, "exists", new=fail_recovery_probe
            ), redirect_stderr(errors):
                result = self.installer.main(
                    ["--host", "codex", "--project", str(home)]
                )

            self.assertEqual(2, result)
            self.assertTrue(destination.is_dir())
            self.assertIn(
                "warning: partial-or-ownership-unknown/preserved: %s"
                % destination,
                errors.getvalue(),
            )
            self.assertIn("error: copy failed", errors.getvalue())

    def test_copy_snapshot_rejects_unsupported_type_before_destination_write(self):
        # Catches unsupported source entries being discovered after the claim.
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO creation is unavailable")
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            (source / "SKILL.md").write_text("skill", encoding="utf-8")
            os.mkfifo(str(source / "unsupported"))
            destination = root / "project" / "installed"

            with self.assertRaises(Exception) as error:
                self.installer.install_one(source, destination, "copy", False)

            self.assertFalse(destination.parent.exists())
            self.assertIn("unsupported", str(error.exception).lower())

    def test_copy_preserves_raw_bundled_symlink_target(self):
        # Catches snapshot materialization resolving a bundled relative link.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            target = source / "target"
            target.mkdir()
            (target / "payload.txt").write_text("payload", encoding="utf-8")
            (source / "bundled-link").symlink_to(
                "target", target_is_directory=True
            )
            destination = root / "installed"

            self.installer.install_one(source, destination, "copy", False)

            copied_link = destination / "bundled-link"
            self.assertTrue(copied_link.is_symlink())
            self.assertEqual("target", os.readlink(str(copied_link)))

    def test_all_copy_uses_one_snapshot_before_first_claim(self):
        # Catches later hosts rereading a source that changed after the first claim.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            (source / "SKILL.md").write_text("skill", encoding="utf-8")
            payload = source / "payload.txt"
            payload.write_bytes(b"original")
            project = root / "project"
            destinations = self.installer.install_destinations(
                "all", root / "unused-home", project
            )
            original_mkdir = Path.mkdir

            def mutate_before_second_claim(path, *args, **kwargs):
                if path == destinations[1]:
                    payload.write_bytes(b"changed")
                return original_mkdir(path, *args, **kwargs)

            with mock.patch.object(
                self.installer, "_canonical_source", return_value=source
            ), mock.patch.object(Path, "mkdir", new=mutate_before_second_claim):
                result = self.installer.main(
                    ["--host", "all", "--project", str(project)]
                )

            self.assertEqual(0, result)
            for destination in destinations:
                self.assertEqual(
                    b"original", (destination / "payload.txt").read_bytes()
                )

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
