import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from virtual_cnc import app_paths


class AppDirTests(unittest.TestCase):
    def test_script_uses_source_folder(self) -> None:
        self.assertEqual(app_paths.app_dir(), Path(app_paths.__file__).resolve().parent)

    def test_executable_uses_exe_folder(self) -> None:
        exe = Path("C:/Tools/CNC/CNC_Control.exe")
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
            sys, "executable", str(exe)
        ):
            self.assertEqual(app_paths.app_dir(), exe.resolve().parent)


class DataDirTests(unittest.TestCase):
    def test_project_folder_uses_app_virtual_cnc(self) -> None:
        base = Path(tempfile.mkdtemp())
        (base / "app_virtual_cnc" / "nc_programms").mkdir(parents=True)
        self.assertEqual(app_paths.data_dir(base), base / "app_virtual_cnc")

    def test_program_inside_the_app_folder_uses_its_own_folder(self) -> None:
        base = Path(tempfile.mkdtemp())
        (base / "nc_programms").mkdir()
        self.assertEqual(app_paths.data_dir(base), base)
        self.assertEqual(app_paths.data_dir(Path(tempfile.mkdtemp())).name != "app_virtual_cnc", True)

    def test_real_layout(self) -> None:
        # development: dev_install\ is the "unzipped release", app_virtual_cnc\ its defaults
        self.assertEqual(app_paths.HOME_DIR.name, "dev_install")
        self.assertTrue((app_paths.DEV_SOURCE_DIR / "start_solidcraft.bat").is_file())
        self.assertEqual(app_paths.DEFAULTS_DIR, app_paths.HOME_DIR / "defaults")
        # the work folder is fixed: %USERPROFILE%\VirtualCNC_dev for Python starts
        self.assertEqual(app_paths.DATA_DIR, app_paths.user_profile() / "VirtualCNC_dev")
        self.assertEqual(app_paths.APP_CONFIG, app_paths.DATA_DIR / "cnc_control.ini")
        self.assertEqual(app_paths.PROGRAMS_DIR.name, "nc_programms")
        self.assertEqual(app_paths.TOOLS_DIR.name, "nc_tools")


if __name__ == "__main__":
    unittest.main()
