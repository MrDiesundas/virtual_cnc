"""Copying a release's defaults\\ into the app folder without overwriting the user's files."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from virtual_cnc import app_paths
from virtual_cnc.user_files import (MANIFEST_NAME, copy_earlier_files, default_sources,
                                    differing_defaults, earlier_app_dir, earlier_files, folder_is_empty, lock_file,
                                    file_hash, migrate_settings_to_machine, refresh_defaults,
                                    restore_defaults, sync_defaults)


class SyncDefaultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Path(tempfile.mkdtemp())
        self.defaults = self.app / "defaults"
        self.write_default("cnc_settings_3axis.ini", "[feed]\n")
        self.write_default("nc_programms/probe_test.nc", "G0 X0\n")
        self.write_default("nc_tools/T60.tol", "T60 v1\n")

    def write_default(self, name: str, text: str) -> None:
        path = self.defaults / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def user(self, name: str) -> Path:
        return self.app / name

    def test_first_start_copies_everything(self) -> None:
        report = sync_defaults(self.app)
        self.assertEqual(sorted(report.copied),
                         ["cnc_settings_3axis.ini", "nc_programms/probe_test.nc", "nc_tools/T60.tol"])
        self.assertEqual(self.user("nc_tools/T60.tol").read_text(encoding="utf-8"), "T60 v1\n")
        self.assertTrue(self.user(MANIFEST_NAME).is_file())
        again = sync_defaults(self.app)
        self.assertEqual((again.copied, again.updated, again.differs, again.summary()),
                         ([], [], [], ""))

    def test_old_tool_files_no_longer_shipped_go_to_backup(self) -> None:
        self.write_default("nc_tools/T99.sc", "probe v1\n")
        self.write_default("nc_tools/T120.sc", "mill v1\n")
        sync_defaults(self.app)
        self.user("nc_tools/T120.sc").write_text("mine\n", encoding="utf-8")
        (self.defaults / "nc_tools" / "T99.sc").unlink()  # renumbered: T1 instead
        (self.defaults / "nc_tools" / "T120.sc").unlink()
        self.write_default("nc_tools/T1.sc", "probe v2\n")
        report = sync_defaults(self.app)
        self.assertFalse(self.user("nc_tools/T99.sc").exists())
        self.assertEqual(self.user("nc_tools/T120.sc").read_text(encoding="utf-8"), "mine\n")
        self.assertTrue(self.user("nc_tools/T1.sc").is_file())
        saved = list((self.app / "backup").rglob("T99.sc"))
        self.assertEqual(len(saved), 1)
        self.assertIn("1 old tool file(s) moved", report.summary())
        self.assertIn("kept your changed old tool file(s): T120.sc", report.summary())
        self.assertEqual(sync_defaults(self.app).summary(), "")  # told once
        self.assertTrue(self.user("cnc_settings_3axis.ini").is_file())  # other folders untouched

    def test_unchanged_file_gets_the_newer_default(self) -> None:
        sync_defaults(self.app)
        self.write_default("nc_tools/T60.tol", "T60 v2\n")  # the next release
        report = sync_defaults(self.app)
        self.assertEqual(report.updated, ["nc_tools/T60.tol"])
        self.assertEqual(self.user("nc_tools/T60.tol").read_text(encoding="utf-8"), "T60 v2\n")

    def test_changed_file_is_kept_and_reported_once(self) -> None:
        sync_defaults(self.app)
        self.user("nc_tools/T60.tol").write_text("mine\n", encoding="utf-8")
        self.write_default("nc_tools/T60.tol", "T60 v2\n")
        report = sync_defaults(self.app)
        self.assertEqual(self.user("nc_tools/T60.tol").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual((report.updated, report.newer_default, report.differs),
                         ([], ["nc_tools/T60.tol"], ["nc_tools/T60.tol"]))
        self.assertIn("kept your changed nc_tools/T60.tol", report.summary())
        later = sync_defaults(self.app)
        self.assertEqual((later.newer_default, later.differs, later.summary()),
                         ([], ["nc_tools/T60.tol"], ""))
        self.write_default("nc_tools/T60.tol", "T60 v3\n")  # yet another release: tell again
        self.assertEqual(sync_defaults(self.app).newer_default, ["nc_tools/T60.tol"])
        self.assertEqual(self.user("nc_tools/T60.tol").read_text(encoding="utf-8"), "mine\n")

    def test_user_changes_back_to_the_default(self) -> None:
        sync_defaults(self.app)
        self.user("nc_tools/T60.tol").write_text("mine\n", encoding="utf-8")
        sync_defaults(self.app)
        self.user("nc_tools/T60.tol").write_text("T60 v1\n", encoding="utf-8")
        self.assertEqual(sync_defaults(self.app).differs, [])
        self.write_default("nc_tools/T60.tol", "T60 v2\n")  # unchanged again: follows defaults
        self.assertEqual(sync_defaults(self.app).updated, ["nc_tools/T60.tol"])

    def test_deleted_file_stays_deleted(self) -> None:
        sync_defaults(self.app)
        self.user("nc_programms/probe_test.nc").unlink()
        self.write_default("nc_programms/probe_test.nc", "G0 X1\n")
        report = sync_defaults(self.app)
        self.assertFalse(self.user("nc_programms/probe_test.nc").exists())
        self.assertEqual((report.copied, report.updated), ([], []))

    def test_new_default_in_a_later_release_is_copied(self) -> None:
        sync_defaults(self.app)
        self.write_default("nc_programms/new.nc", "G0 Z5\n")
        self.assertEqual(sync_defaults(self.app).copied, ["nc_programms/new.nc"])

    def test_upgrade_from_a_release_without_defaults(self) -> None:
        # 1.5.0 and older: the user's files lie in the folder, no manifest yet
        self.user("nc_tools").mkdir()
        self.user("nc_tools/T60.tol").write_text("old or mine\n", encoding="utf-8")
        self.user("cnc_settings_3axis.ini").write_text("[feed]\n", encoding="utf-8")  # same as default
        report = sync_defaults(self.app)
        self.assertEqual(self.user("nc_tools/T60.tol").read_text(encoding="utf-8"), "old or mine\n")
        self.assertEqual(report.copied, ["nc_programms/probe_test.nc"])
        self.assertEqual(report.differs, ["nc_tools/T60.tol"])
        self.write_default("cnc_settings_3axis.ini", "[feed]\nrapid = 1\n")  # identical before: now tracked
        self.assertEqual(sync_defaults(self.app).updated, ["cnc_settings_3axis.ini"])

    def test_broken_manifest_overwrites_nothing(self) -> None:
        sync_defaults(self.app)
        self.user(MANIFEST_NAME).write_text("{broken", encoding="utf-8")
        self.user("nc_tools/T60.tol").write_text("mine\n", encoding="utf-8")
        self.write_default("nc_tools/T60.tol", "T60 v2\n")
        report = sync_defaults(self.app)
        self.assertEqual(self.user("nc_tools/T60.tol").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(report.updated, [])
        self.assertEqual(json.loads(self.user(MANIFEST_NAME).read_text(encoding="utf-8"))["files"]
                         ["nc_tools/T60.tol"]["installed"], None)

    def test_locks_logs_and_backups_are_not_defaults(self) -> None:
        for name in (".~optimill_f20_cpl.sc.lock", "cnc_control.log", "cnc_control.log.1", "x.bak"):
            self.write_default(name, "x")
        report = sync_defaults(self.app)
        self.assertEqual(len(report.copied), 3)
        self.assertFalse(self.user("cnc_control.log").exists())

    def test_no_defaults_folder_does_nothing(self) -> None:
        empty = Path(tempfile.mkdtemp())
        self.assertEqual(sync_defaults(empty).summary(), "")
        self.assertFalse((empty / MANIFEST_NAME).exists())


class WorkFolderTests(unittest.TestCase):
    def test_old_settings_become_the_3axis_settings(self) -> None:
        work = Path(tempfile.mkdtemp())
        (work / "cnc_settings.ini").write_text("mine\n", encoding="utf-8")
        defaults = work / "defaults"
        defaults.mkdir()
        (defaults / "cnc_settings_3axis.ini").write_text("default\n", encoding="utf-8")
        (defaults / "cnc_settings_5axis.ini").write_text("five\n", encoding="utf-8")
        report = sync_defaults(work)
        self.assertFalse((work / "cnc_settings.ini").exists())
        self.assertEqual((work / "cnc_settings_3axis.ini").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(report.copied, ["cnc_settings_5axis.ini"])
        self.assertEqual(report.differs, ["cnc_settings_3axis.ini"])
        self.assertIn("cnc_settings.ini renamed to cnc_settings_3axis.ini", report.summary())

    def test_empty_work_folder_gets_everything_from_another_folder(self) -> None:
        home = Path(tempfile.mkdtemp())
        (home / "defaults" / "nc_tools").mkdir(parents=True)
        (home / "defaults" / "nc_tools" / "T1.tol").write_text("t\n", encoding="utf-8")
        work = Path(tempfile.mkdtemp()) / "new work"
        self.assertTrue(folder_is_empty(work))
        report = sync_defaults(work, home / "defaults")
        self.assertEqual(report.copied, ["nc_tools/T1.tol"])
        self.assertFalse(folder_is_empty(work))
        self.assertFalse((home / MANIFEST_NAME).exists())  # the manifest belongs to the work folder

    def test_development_refresh_mirrors_the_project_app_folder(self) -> None:
        project = Path(tempfile.mkdtemp())
        source, defaults = project / "app_virtual_cnc", project / "dev_install" / "defaults"
        (source / "nc_programms").mkdir(parents=True)
        for name in ("model.sc", "cnc_settings_3axis.ini", "nc_programms/a.nc",
                     ".~model.sc.lock", "cnc_control.log", "cnc_control.ini"):
            (source / name).write_text("x", encoding="utf-8")
        self.assertEqual(refresh_defaults(source, defaults),
                         ["cnc_settings_3axis.ini", "model.sc", "nc_programms/a.nc"])
        self.assertEqual(refresh_defaults(source, defaults), [])  # unchanged: nothing copied
        (source / "nc_programms" / "a.nc").unlink()  # removed from the project
        (source / "model.sc").write_text("new model", encoding="utf-8")
        self.assertEqual(refresh_defaults(source, defaults), ["model.sc"])
        self.assertEqual(sorted(default_sources(defaults)), ["cnc_settings_3axis.ini", "model.sc"])
        self.assertFalse((defaults / "nc_programms").exists())


class RestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.defaults = self.work / "defaults"
        (self.defaults / "nc_tools").mkdir(parents=True)
        (self.defaults / "cnc_settings_3axis.ini").write_text("default settings\n", encoding="utf-8")
        (self.defaults / "nc_tools" / "T1.tol").write_text("T1\n", encoding="utf-8")
        (self.defaults / "model.sc").write_text("model\n", encoding="utf-8")
        self.sources = default_sources(self.defaults)
        sync_defaults(self.work, sources=self.sources)

    def test_lists_changed_and_missing_files(self) -> None:
        self.assertEqual(differing_defaults(self.work, self.sources), [])
        (self.work / "cnc_settings_3axis.ini").write_text("my G54\n", encoding="utf-8")
        (self.work / "nc_tools" / "T1.tol").unlink()
        self.assertEqual(differing_defaults(self.work, self.sources),
                         [("cnc_settings_3axis.ini", "changed"), ("nc_tools/T1.tol", "missing")])

    def test_restore_keeps_a_backup_and_tracks_the_file_again(self) -> None:
        (self.work / "cnc_settings_3axis.ini").write_text("my G54\n", encoding="utf-8")
        (self.work / "nc_tools" / "T1.tol").unlink()  # deleted: sync leaves it deleted
        self.assertEqual(sync_defaults(self.work, sources=self.sources).copied, [])
        restored, backup, errors = restore_defaults(
            self.work, self.sources, ["cnc_settings_3axis.ini", "nc_tools/T1.tol"], "2026-12-05_220000")
        self.assertEqual((restored, errors), (["cnc_settings_3axis.ini", "nc_tools/T1.tol"], []))
        self.assertEqual(backup, self.work / "backup" / "2026-12-05_220000")
        self.assertEqual((backup / "cnc_settings_3axis.ini").read_text(encoding="utf-8"), "my G54\n")
        self.assertEqual((self.work / "cnc_settings_3axis.ini").read_text(encoding="utf-8"),
                         "default settings\n")
        self.assertTrue((self.work / "nc_tools" / "T1.tol").is_file())
        self.assertEqual(differing_defaults(self.work, self.sources), [])
        # restored files follow the next release's defaults again
        (self.defaults / "cnc_settings_3axis.ini").write_text("v2\n", encoding="utf-8")
        self.assertEqual(sync_defaults(self.work, sources=self.sources).updated, ["cnc_settings_3axis.ini"])

    def test_a_model_open_in_solidcraft_is_not_restored(self) -> None:
        (self.work / "model.sc").write_text("changed\n", encoding="utf-8")
        lock_file(self.work / "model.sc").write_text("lock", encoding="utf-8")
        restored, _backup, errors = restore_defaults(self.work, self.sources, ["model.sc"], "x")
        self.assertEqual(restored, [])
        self.assertIn("open in SolidCraft", errors[0])
        self.assertEqual((self.work / "model.sc").read_text(encoding="utf-8"), "changed\n")


class AppConfigTests(unittest.TestCase):
    def test_reads_machine_and_screen(self) -> None:
        config = Path(tempfile.mkdtemp()) / "cnc_control.ini"
        self.assertEqual(app_paths.read_app_config(config), ("optimill_bf20", "3axis", ""))
        # 1.6.1 and before: only type
        config.write_text("[machine]\ntype = 5AXIS\n[screen]\norientation = landscape\n",
                          encoding="utf-8")
        self.assertEqual(app_paths.read_app_config(config), ("optimill_bf20", "5axis", "landscape"))
        config.write_text("[machine]\nname = my_mill\nconfig = 4axis\ntype = 5axis\n", encoding="utf-8")
        self.assertEqual(app_paths.read_app_config(config), ("my_mill", "4axis", ""))
        config.write_text("[machine]\nname = ..\\x\nconfig = a/b\n", encoding="utf-8")
        self.assertEqual(app_paths.read_app_config(config), ("optimill_bf20", "3axis", ""))

    def test_machine_choices(self) -> None:
        machines = Path(tempfile.mkdtemp()) / "nc_machines"
        for name in ("optimill_bf20/cnc_settings_5axis.ini", "optimill_bf20/cnc_settings_3axis.ini",
                     "my_mill/cnc_settings_4axis.ini", "my_mill/notes.ini", "cnc_settings_x.ini"):
            (machines / name).parent.mkdir(parents=True, exist_ok=True)
            (machines / name).write_text("", encoding="utf-8")
        self.assertEqual(app_paths.machine_choices(machines),
                         [("my_mill", "4axis"), ("optimill_bf20", "3axis"), ("optimill_bf20", "5axis")])
        self.assertEqual(app_paths.machine_choices(machines / "missing"), [])


SHIPPED = {"nc_machines/optimill_bf20/cnc_settings_3axis.ini",
           "nc_machines/optimill_bf20/cnc_settings_5axis.ini"}


class SettingsMoveTests(unittest.TestCase):
    """1.6.1 and before kept the settings in the work folder itself."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp()) / "VirtualCNC"
        self.work.mkdir()
        self.folder = self.work / "nc_machines" / "optimill_bf20"

    def settings(self, name: str, model: str, g54: str = "1.0") -> Path:
        path = self.work / name
        path.write_text(f"[work_offset]\ng54_x_mm = {g54}\n\n[machine]\nmodel = {model}\n",
                        encoding="utf-8")
        return path

    def test_changed_settings_move_with_the_light_model(self) -> None:
        self.settings("cnc_settings_3axis.ini", "optimill_f20_cpl.sc", "239.5")
        self.settings("cnc_settings_5axis.ini", "optimill_f20_5axis_cpl.sc")
        notes = migrate_settings_to_machine(self.work, {}, "x", SHIPPED)
        self.assertEqual(len(notes), 2)
        self.assertFalse((self.work / "cnc_settings_3axis.ini").exists())
        text = (self.folder / "cnc_settings_3axis.ini").read_text(encoding="utf-8")
        self.assertIn("g54_x_mm = 239.5", text)
        self.assertIn("model = _optimill_bf20_3axis_cpl.sc", text)
        self.assertIn("model = _optimill_bf20_5axis_cpl.sc",
                      (self.folder / "cnc_settings_5axis.ini").read_text(encoding="utf-8"))

    def test_own_models_keep_their_file(self) -> None:
        self.settings("cnc_settings_3axis.ini", "machine_cad/cnc_cpl.sc")
        self.settings("cnc_settings_5axis.ini", r"C:\machines\m.sc")
        migrate_settings_to_machine(self.work, {}, "x", SHIPPED)
        self.assertIn("model = ../../machine_cad/cnc_cpl.sc",
                      (self.folder / "cnc_settings_3axis.ini").read_text(encoding="utf-8"))
        self.assertIn(r"model = C:\machines\m.sc",
                      (self.folder / "cnc_settings_5axis.ini").read_text(encoding="utf-8"))

    def test_unchanged_settings_make_room_for_the_new_default(self) -> None:
        path = self.settings("cnc_settings_3axis.ini", "optimill_f20_cpl.sc")
        manifest = {"cnc_settings_3axis.ini": {"installed": file_hash(path), "seen": "x"}}
        self.assertEqual(migrate_settings_to_machine(self.work, manifest, "stamp", SHIPPED), [])
        self.assertEqual(manifest, {})
        self.assertFalse(path.exists())
        self.assertFalse((self.folder / "cnc_settings_3axis.ini").exists())
        self.assertTrue((self.work / "backup" / "stamp" / "cnc_settings_3axis.ini").is_file())

    def test_not_moved_while_the_defaults_keep_them_in_the_work_folder(self) -> None:
        self.settings("cnc_settings_3axis.ini", "optimill_f20_cpl.sc")
        self.assertEqual(migrate_settings_to_machine(self.work, {}, "x", {"cnc_settings_3axis.ini"}), [])
        self.assertTrue((self.work / "cnc_settings_3axis.ini").is_file())

    def test_moved_once_only(self) -> None:
        self.folder.mkdir(parents=True)
        (self.folder / "cnc_settings_3axis.ini").write_text("new\n", encoding="utf-8")
        self.settings("cnc_settings_3axis.ini", "optimill_f20_cpl.sc")
        self.assertEqual(migrate_settings_to_machine(self.work, {}, "x", SHIPPED), [])
        self.assertEqual((self.folder / "cnc_settings_3axis.ini").read_text(encoding="utf-8"), "new\n")

    def test_sync_moves_then_brings_the_defaults(self) -> None:
        defaults = Path(tempfile.mkdtemp())
        (defaults / "nc_machines" / "optimill_bf20").mkdir(parents=True)
        (defaults / "nc_machines" / "optimill_bf20" / "cnc_settings_3axis.ini").write_text(
            "[machine]\nmodel = _optimill_bf20_3axis_cpl.sc\n", encoding="utf-8")
        self.settings("cnc_settings_3axis.ini", "optimill_f20_cpl.sc", "239.5")
        report = sync_defaults(self.work, defaults)
        name = "nc_machines/optimill_bf20/cnc_settings_3axis.ini"
        self.assertIn(name, report.differs)  # the user's moved file is kept
        self.assertTrue(any("moved" in note for note in report.notes))
        self.assertIn("239.5", (self.work / name).read_text(encoding="utf-8"))


class EarlierVersionTests(unittest.TestCase):
    def test_files_of_1_5_0_next_to_the_exe_are_taken_over(self) -> None:
        app = Path(tempfile.mkdtemp())  # an unzipped 1.5.0 with a 1.6.0 unzipped over it
        for name in ("CNC_Control.exe", "CHANGELOG.md", "cnc_settings.ini", "optimill_f20_cpl.sc",
                     ".~optimill_f20_cpl.sc.lock", "start_solidcraft.bat", "cnc_control.log",
                     "nc_programms/mine/a.nc", "nc_tools/T1.tol", "defaults/nc_tools/T1.tol"):
            (app / name).parent.mkdir(parents=True, exist_ok=True)
            (app / name).write_text(name, encoding="utf-8")
        names = earlier_files(app)
        self.assertEqual(names, ["cnc_settings.ini", "nc_programms/mine/a.nc", "nc_tools/T1.tol",
                                 "optimill_f20_cpl.sc", "start_solidcraft.bat"])
        work = Path(tempfile.mkdtemp()) / "VirtualCNC"
        work.mkdir()
        (work / "nc_tools").mkdir()
        (work / "nc_tools" / "T1.tol").write_text("already there", encoding="utf-8")
        copied, errors = copy_earlier_files(app, work, names)
        self.assertEqual(errors, [])
        self.assertNotIn("nc_tools/T1.tol", copied)  # never overwritten
        self.assertEqual((work / "nc_tools" / "T1.tol").read_text(encoding="utf-8"), "already there")
        self.assertTrue((app / "cnc_settings.ini").is_file())  # copied, not moved
        # then the defaults: the old settings become the 3-axis settings, G54 kept
        report = sync_defaults(work, app / "defaults")
        self.assertTrue((work / "cnc_settings_3axis.ini").is_file())
        self.assertIn("cnc_settings.ini renamed to cnc_settings_3axis.ini", report.summary())


class EarlierFolderTests(unittest.TestCase):
    def test_release_unzipped_beside_the_old_one(self) -> None:
        releases = Path(tempfile.mkdtemp())
        new = releases / "CNC_Control_1.6.0"
        (new / "defaults").mkdir(parents=True)
        self.assertIsNone(earlier_app_dir(new))
        for version, g54 in (("1.4.0", "old"), ("1.5.0", "newest"), ("1.10.0x", "not a version")):
            folder = releases / f"CNC_Control_{version}"
            folder.mkdir()
            (folder / "cnc_settings.ini").write_text(g54, encoding="utf-8")
        self.assertEqual(earlier_app_dir(new), releases / "CNC_Control_1.5.0")
        # unzipped over the old folder: its own files win
        (new / "cnc_settings.ini").write_text("here", encoding="utf-8")
        self.assertEqual(earlier_app_dir(new), new)


class DataFolderTests(unittest.TestCase):
    def test_release_folder_before_the_first_start(self) -> None:
        base = Path(tempfile.mkdtemp())
        (base / "defaults").mkdir()
        self.assertEqual(app_paths.data_dir(base), base)

    def test_data_option(self) -> None:
        folder = Path(tempfile.mkdtemp()) / "test app"
        before = app_paths.DATA_DIR
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(app_paths.DATA_ENV, None)
            try:
                app_paths.use_data_from_command_line(["prog", "--data", str(folder)])
                self.assertEqual(os.environ[app_paths.DATA_ENV], str(folder.resolve()))
                self.assertTrue(folder.is_dir())
                self.assertEqual(app_paths.HOME_DIR, folder.resolve())  # the loaded module follows
                self.assertEqual(app_paths.DATA_DIR, folder.resolve() / "user")
                self.assertEqual(app_paths.TOOLS_DIR, folder.resolve() / "user" / "nc_tools")
                self.assertEqual(app_paths.APP_CONFIG, folder.resolve() / "user" / "cnc_control.ini")
            finally:
                os.environ.pop(app_paths.DATA_ENV, None)
                app_paths._set_folders()
        self.assertEqual(app_paths.DATA_DIR, before)
        with self.assertRaises(SystemExit):
            app_paths.use_data_from_command_line(["prog", "--data"])


if __name__ == "__main__":
    unittest.main()
