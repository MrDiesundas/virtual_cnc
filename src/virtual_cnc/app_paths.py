"""Where the CNC control app finds its files.

Two places:

- the app folder (HOME_DIR): where the program lies (a release: the .exe). It holds
  only what a release brings: the exe, CHANGELOG.md and defaults\\. An update may
  replace it as a whole.
- the work folder (DATA_DIR), fixed: %USERPROFILE%\\VirtualCNC (C:\\Users\\<name>\\
  VirtualCNC). The user's files: the settings of both machines
  (cnc_settings_3axis.ini, cnc_settings_5axis.ini), the models, start_solidcraft.bat,
  nc_programms, nc_tools, the log, backup\\ and cnc_control.ini (the machine and the
  screen layout chosen on F1). Visible in Explorer, writable without admin rights,
  per Windows user, not synced by OneDrive. Created and filled with the defaults at
  the first start (cnc_control.main); every later version uses it.

Development (python -m virtual_cnc) behaves like a release: the app folder is the
project's dev_install\\ (not in git), whose defaults\\ is refreshed from the
project's app_virtual_cnc\\ at every start (DEV_SOURCE_DIR), and the work folder is
%USERPROFILE%\\VirtualCNC_dev, so tests never touch an installed release's files.
With --data <folder> the app folder is <folder> and the work folder <folder>\\user.
"""

from __future__ import annotations

import configparser
import os
import sys
from pathlib import Path

APP_FOLDER_NAME = "app_virtual_cnc"
PROGRAMS_FOLDER_NAME = "nc_programms"
TOOLS_FOLDER_NAME = "nc_tools"
DEFAULTS_FOLDER_NAME = "defaults"  # the files a release ships, see user_files.py
DEV_INSTALL_NAME = "dev_install"  # development: the "unzipped release" in the project
APP_CONFIG_NAME = "cnc_control.ini"  # in the work folder: machine, screen
WORK_FOLDER_NAME = "VirtualCNC"  # in %USERPROFILE%
DEV_WORK_FOLDER_NAME = "VirtualCNC_dev"  # the same for Python starts
DATA_WORK_FOLDER_NAME = "user"  # with --data: <folder>\user
DATA_ENV = "VIRTUAL_CNC_DATA"  # app folder chosen with --data (or set directly)
MACHINES = ("3axis", "5axis")
DEFAULT_MACHINE = "3axis"


def app_dir() -> Path:
    """The folder the user sees the app in.

    As a script: the folder of the .py files. As a PyInstaller executable: the
    folder of the .exe (its own code is unpacked to a temporary folder, so
    __file__ would point there instead).
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir(base: Path) -> Path:
    """The app folder of a release: the exe's folder (it lies next to defaults\\ or,
    in 1.5.0 and before, next to nc_programms). Falls back to base."""
    for folder in (base, *base.parents):
        if (folder / PROGRAMS_FOLDER_NAME).is_dir() or (folder / DEFAULTS_FOLDER_NAME).is_dir():
            return folder
        if (folder / APP_FOLDER_NAME / PROGRAMS_FOLDER_NAME).is_dir():
            return folder / APP_FOLDER_NAME
    return base


def dev_project(base: Path) -> Path | None:
    """The project folder (the one with app_virtual_cnc\\) above the code, if any."""
    for folder in (base, *base.parents):
        if (folder / APP_FOLDER_NAME / PROGRAMS_FOLDER_NAME).is_dir():
            return folder
    return None


def user_profile() -> Path:
    """%USERPROFILE% (C:\\Users\\<name>)."""
    profile = os.environ.get("USERPROFILE")
    return Path(profile) if profile else Path.home()


def settings_file_name(machine: str) -> str:
    return f"cnc_settings_{machine}.ini"


def read_app_config(path: Path) -> tuple[str, str]:
    """(machine, screen orientation) from cnc_control.ini; orientation "" when not set."""
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        with path.open(encoding="utf-8-sig") as file:
            parser.read_file(file)
    except (OSError, configparser.Error):
        return DEFAULT_MACHINE, ""
    machine = parser.get("machine", "type", fallback=DEFAULT_MACHINE).strip().lower()
    orientation = parser.get("screen", "orientation", fallback="").strip().lower()
    return machine if machine in MACHINES else DEFAULT_MACHINE, orientation


def use_data_from_command_line(argv: list[str]) -> None:
    """--data <folder>: use that folder as the app folder (e.g. a test copy of a
    release). Call before the other modules are imported: they read DATA_DIR then."""
    if "--data" in argv:
        index = argv.index("--data")
        if index + 1 >= len(argv):
            raise SystemExit("--data needs a folder")
        folder = Path(argv[index + 1]).expanduser().resolve()
        folder.mkdir(parents=True, exist_ok=True)
        os.environ[DATA_ENV] = str(folder)
        _set_folders()  # this module is loaded already: its folders must follow


def _set_folders() -> None:
    global HOME_DIR, APP_CONFIG, DATA_DIR, DEFAULTS_DIR, PROGRAMS_DIR, TOOLS_DIR
    global MACHINE, SCREEN_ORIENTATION, DEV_SOURCE_DIR
    chosen = os.environ.get(DATA_ENV)
    project = None if chosen or getattr(sys, "frozen", False) else dev_project(APP_DIR)
    DEV_SOURCE_DIR = project / APP_FOLDER_NAME if project else None
    if chosen:
        HOME_DIR = Path(chosen).resolve()
        DATA_DIR = HOME_DIR / DATA_WORK_FOLDER_NAME
    elif project:
        HOME_DIR = project / DEV_INSTALL_NAME
        DATA_DIR = user_profile() / DEV_WORK_FOLDER_NAME
    else:
        HOME_DIR = data_dir(APP_DIR)
        DATA_DIR = user_profile() / WORK_FOLDER_NAME
    APP_CONFIG = DATA_DIR / APP_CONFIG_NAME
    MACHINE, SCREEN_ORIENTATION = read_app_config(APP_CONFIG)
    DEFAULTS_DIR = HOME_DIR / DEFAULTS_FOLDER_NAME
    PROGRAMS_DIR = DATA_DIR / PROGRAMS_FOLDER_NAME
    TOOLS_DIR = DATA_DIR / TOOLS_FOLDER_NAME


APP_DIR = app_dir()
HOME_DIR: Path
APP_CONFIG: Path
DATA_DIR: Path  # the work folder
DEFAULTS_DIR: Path
PROGRAMS_DIR: Path
TOOLS_DIR: Path
MACHINE: str  # "3axis" or "5axis"
DEV_SOURCE_DIR: Path | None  # development: app_virtual_cnc\\, the source of defaults\\
SCREEN_ORIENTATION: str  # "" = not in cnc_control.ini (older settings files have it)
_set_folders()
