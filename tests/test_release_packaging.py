from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest import mock
import zipfile

from release import (
    BackupManager,
    ConfigurationWizard,
    CrashRecoveryManager,
    ReleaseInstaller,
    ReleaseManifestBuilder,
    ReleasePackage,
    ReleasePackageBuilder,
    ReleaseValidator,
    StartupManager,
    parse_version,
)


ROOT = Path(__file__).resolve().parent.parent


class ReleasePackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_source(self, name: str, version: str, marker: str) -> Path:
        source = self.root / name
        (source / "voices").mkdir(parents=True)
        files = {
            "main.py": f"VERSION_MARKER = {marker!r}\n",
            "shell.html": "<html>JARVIS</html>\n",
            "start_jarvis.vbs": "' portable launcher\n",
            "requirements.txt": "example==1.0\n",
            ".env.example": "GEMINI_API_KEY=placeholder\n",
            "VERSION": version + "\n",
            "README.md": "# JARVIS\n",
            "RELEASE_NOTES.md": f"# {version}\n",
            "voices/jarvis-high.onnx": "model-" + marker,
            "voices/jarvis-high.onnx.json": "{}\n",
        }
        for relative, content in files.items():
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return source

    def package(self, source: Path, version: str, name: str) -> Path:
        destination = self.root / name
        ReleasePackageBuilder(source).build(destination, version)
        return destination

    def test_semantic_versions_are_strict(self):
        self.assertEqual(parse_version("1.2.3"), (1, 2, 3))
        with self.assertRaises(ValueError):
            parse_version("1.2")

    def test_manifest_includes_voice_and_excludes_secrets_and_caches(self):
        source = self.make_source("source", "1.0.0", "one")
        (source / ".env").write_text("GEMINI_API_KEY=secret", encoding="utf-8")
        (source / "jarvis_memory.db").write_text("data", encoding="utf-8")
        (source / "__pycache__").mkdir()
        (source / "__pycache__/main.pyc").write_bytes(b"cache")
        names = {item.path for item in ReleaseManifestBuilder(source).build("1.0.0").files}
        self.assertIn("voices/jarvis-high.onnx", names)
        self.assertNotIn(".env", names)
        self.assertNotIn("jarvis_memory.db", names)
        self.assertFalse(any("__pycache__" in name for name in names))

    def test_release_archives_are_reproducible(self):
        source = self.make_source("source", "1.0.0", "one")
        first = self.package(source, "1.0.0", "one.zip")
        second = self.package(source, "1.0.0", "two.zip")
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_package_inspection_rejects_tampering(self):
        source = self.make_source("source", "1.0.0", "one")
        package = self.package(source, "1.0.0", "release.zip")
        with zipfile.ZipFile(package, "a") as archive:
            archive.writestr("main.py", "tampered")
        with self.assertRaises(ValueError):
            ReleasePackage(package).inspect()

    def test_fresh_install_writes_verified_record(self):
        source = self.make_source("source", "1.0.0", "one")
        package = self.package(source, "1.0.0", "release.zip")
        install = self.root / "installed"
        result = ReleaseInstaller().install(package, install)
        record = json.loads((install / ".release/install-record.json").read_text(encoding="utf-8"))
        self.assertEqual(result.action, "fresh_install")
        self.assertEqual(record["version"], "1.0.0")
        self.assertIn("main.py", record["hashes"])

    def test_upgrade_preserves_user_data_and_unknown_files(self):
        v1 = self.make_source("v1", "1.0.0", "one")
        v2 = self.make_source("v2", "1.1.0", "two")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(v1, "1.0.0", "v1.zip"), install)
        (install / "jarvis_memory.db").write_bytes(b"user-memory")
        (install / "personal-note.txt").write_text("keep", encoding="utf-8")
        result = installer.install(self.package(v2, "1.1.0", "v2.zip"), install)
        self.assertEqual(result.action, "upgrade")
        self.assertIn("two", (install / "main.py").read_text(encoding="utf-8"))
        self.assertEqual((install / "jarvis_memory.db").read_bytes(), b"user-memory")
        self.assertEqual((install / "personal-note.txt").read_text(encoding="utf-8"), "keep")
        self.assertTrue(tuple((install / ".release/rollbacks").glob("rollback-*.zip")))

    def test_rollback_restores_previous_code_and_keeps_data(self):
        v1 = self.make_source("v1", "1.0.0", "one")
        v2 = self.make_source("v2", "1.1.0", "two")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(v1, "1.0.0", "v1.zip"), install)
        (install / "jarvis_memory.db").write_bytes(b"memory")
        installer.install(self.package(v2, "1.1.0", "v2.zip"), install)
        result = installer.rollback(install)
        self.assertEqual(result.version, "1.0.0")
        self.assertIn("one", (install / "main.py").read_text(encoding="utf-8"))
        self.assertEqual((install / "jarvis_memory.db").read_bytes(), b"memory")

    def test_downgrade_is_rejected_without_changing_install(self):
        v1 = self.make_source("v1", "1.0.0", "one")
        v2 = self.make_source("v2", "1.1.0", "two")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(v2, "1.1.0", "v2.zip"), install)
        before = (install / "main.py").read_bytes()
        with self.assertRaises(ValueError):
            installer.install(self.package(v1, "1.0.0", "v1.zip"), install)
        self.assertEqual((install / "main.py").read_bytes(), before)

    def test_failed_upgrade_removes_external_rollback_artifact(self):
        v1 = self.make_source("v1", "1.0.0", "one")
        v2 = self.make_source("v2", "1.1.0", "two")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(v1, "1.0.0", "v1.zip"), install)
        with mock.patch.object(installer, "_copy_unowned", side_effect=RuntimeError("copy failed")):
            with self.assertRaisesRegex(RuntimeError, "copy failed"):
                installer.install(self.package(v2, "1.1.0", "v2.zip"), install)
        self.assertEqual(tuple(self.root.glob(".installed-rollback-*.zip")), ())
        self.assertIn("one", (install / "main.py").read_text(encoding="utf-8"))

    def test_uninstall_removes_owned_code_but_preserves_user_data(self):
        source = self.make_source("source", "1.0.0", "one")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(source, "1.0.0", "release.zip"), install)
        (install / "jarvis_memory.db").write_bytes(b"memory")
        (install / "unknown.txt").write_text("keep", encoding="utf-8")
        installer.uninstall(install)
        self.assertFalse((install / "main.py").exists())
        self.assertEqual((install / "jarvis_memory.db").read_bytes(), b"memory")
        self.assertTrue((install / "unknown.txt").is_file())

    def test_uninstall_after_upgrade_removes_installer_rollback_artifacts(self):
        v1 = self.make_source("v1", "1.0.0", "one")
        v2 = self.make_source("v2", "1.1.0", "two")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(v1, "1.0.0", "v1.zip"), install)
        installer.install(self.package(v2, "1.1.0", "v2.zip"), install)
        self.assertTrue(tuple((install / ".release/rollbacks").glob("rollback-*.zip")))
        installer.uninstall(install)
        self.assertFalse(install.exists())

    def test_explicit_purge_removes_known_data_only(self):
        source = self.make_source("source", "1.0.0", "one")
        install = self.root / "installed"
        installer = ReleaseInstaller()
        installer.install(self.package(source, "1.0.0", "release.zip"), install)
        (install / "jarvis_memory.db").write_bytes(b"memory")
        (install / "unknown.txt").write_text("keep", encoding="utf-8")
        installer.uninstall(install, purge_user_data=True)
        self.assertFalse((install / "jarvis_memory.db").exists())
        self.assertTrue((install / "unknown.txt").is_file())

    def test_startup_launcher_is_owned_reversible_and_portable(self):
        source = self.make_source("source", "1.0.0", "one")
        manager = StartupManager(self.root / "Startup")
        status = manager.enable(source)
        content = manager.launcher.read_text(encoding="utf-8")
        self.assertTrue(status.enabled)
        self.assertIn("JARVIS_STARTUP_MANAGED=1", content)
        self.assertIn(str((source / "start_jarvis.vbs").resolve()), content)
        self.assertFalse(manager.disable().enabled)

    def test_startup_manager_refuses_unmanaged_file(self):
        manager = StartupManager(self.root / "Startup")
        manager.directory.mkdir(parents=True)
        manager.launcher.write_text("user owned", encoding="utf-8")
        with self.assertRaises(PermissionError):
            manager.disable()

    def test_configuration_is_atomic_and_never_returns_secret(self):
        source = self.make_source("source", "1.0.0", "one")
        secret = "AIzaABCDEFGHIJKLMNOPQRSTUV"
        result = ConfigurationWizard().configure(source, secret)
        self.assertNotIn(secret, repr(result))
        self.assertIn("GEMINI_API_KEY", result.settings_written)
        self.assertIn(secret, (source / ".env").read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            ConfigurationWizard().configure(source, secret)

    def test_configuration_rejects_placeholder(self):
        source = self.make_source("source", "1.0.0", "one")
        with self.assertRaises(ValueError):
            ConfigurationWizard().configure(source, "paste_your_key_here")

    def test_backup_excludes_secrets_and_restores_verified_data(self):
        source = self.make_source("source", "1.0.0", "one")
        database = sqlite3.connect(source / "jarvis_memory.db")
        database.execute("CREATE TABLE memory(value TEXT)")
        database.execute("INSERT INTO memory VALUES ('keep')")
        database.commit(); database.close()
        (source / ".env").write_text("GEMINI_API_KEY=secret", encoding="utf-8")
        backup = BackupManager().create(source, self.root / "backup.zip")
        with zipfile.ZipFile(backup) as archive:
            self.assertIn("jarvis_memory.db", archive.namelist())
            self.assertNotIn(".env", archive.namelist())
        restored = self.root / "restored"
        self.assertEqual(BackupManager().restore(backup, restored), ("jarvis_memory.db",))

    def test_tampered_backup_is_rejected(self):
        source = self.make_source("source", "1.0.0", "one")
        database = sqlite3.connect(source / "jarvis_memory.db")
        database.execute("CREATE TABLE memory(value TEXT)"); database.commit(); database.close()
        backup = BackupManager().create(source, self.root / "backup.zip")
        with zipfile.ZipFile(backup, "a") as archive:
            archive.writestr("jarvis_memory.db", b"tampered")
        with self.assertRaises(ValueError):
            BackupManager().restore(backup, self.root / "restored")

    def test_repeated_unclean_launches_enter_safe_mode_and_clean_exit_resets(self):
        manager = CrashRecoveryManager(self.root / "crash.json", safe_mode_threshold=3)
        self.assertFalse(manager.begin_launch().safe_mode)
        self.assertFalse(manager.begin_launch().safe_mode)
        self.assertFalse(manager.begin_launch().safe_mode)
        self.assertTrue(manager.begin_launch().safe_mode)
        self.assertEqual(manager.mark_clean_exit().consecutive_crashes, 0)
        self.assertFalse(manager.begin_launch().safe_mode)

    def test_release_validator_reports_required_checks(self):
        source = self.make_source("source", "1.0.0", "one")
        result = ReleaseValidator().validate_source(source, "1.0.0")
        self.assertTrue(result.valid, result.errors)
        self.assertIn("voice model", result.checks)

    def test_live_launcher_has_no_machine_specific_absolute_path(self):
        content = (ROOT / "start_jarvis.vbs").read_text(encoding="utf-8")
        self.assertIn("GetParentFolderName(WScript.ScriptFullName)", content)
        self.assertIn("pyw.exe -3", content)
        self.assertNotIn("C:\\Users\\", content)


if __name__ == "__main__":
    unittest.main()
