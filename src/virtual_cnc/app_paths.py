"""Where the CNC control app finds its files.

Two places:

- the app folder (HOME_DIR): where the program lies (a release: the .exe). It holds
  only what a release brings: the exe, CHANGELOG.md and defaults\\. An update may
  replace it as a whole.
- the work folder (DATA_DIR), fixed: %USERPROFILE%\\VirtualCNC (C:\\Users\\<name>\\
  VirtualCNC). The user's files: nc_machines\\<machine>\\ (per machine its models and
  one settings file per configuration: cnc_settings_3axis.ini, cnc_settings_5axis.ini),
  start_solidcraft.bat, nc_programms, nc_tools, the log, backup\\ and cnc_control.ini
  (machine, configuration and screen layout chosen on F1). Visible in Explorer, writable without admin rights,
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
MACHINES_FOLDER_NAME = "nc_machines"  # one subfolder per machine: models + settings
DEFAULTS_FOLDER_NAME = "defaults"  # the files a release ships, see user_files.py
DEV_INSTALL_NAME = "dev_install"  # development: the "unzipped release" in the project
APP_CONFIG_NAME = "cnc_control.ini"  # in the work folder: machine, screen
WORK_FOLDER_NAME = "VirtualCNC"  # in %USERPROFILE%
DEV_WORK_FOLDER_NAME = "VirtualCNC_dev"  # the same for Python starts
DATA_WORK_FOLDER_NAME = "user"  # with --data: <folder>\user
DATA_ENV = "VIRTUAL_CNC_DATA"  # app folder chosen with --data (or set directly)
DEFAULT_MACHINE = "optimill_bf20"  # folder in nc_machines
DEFAULT_CONFIG = "3axis"  # its settings: cnc_settings_<config>.ini
SETTINGS_PREFIX, SETTINGS_SUFFIX = "cnc_settings_", ".ini"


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


def settings_file_name(config: str) -> str:
    return f"{SETTINGS_PREFIX}{config}{SETTINGS_SUFFIX}"


def is_plain_name(name: str) -> bool:
    """A machine folder or configuration name: letters, digits, _ - . (no path)."""
    return bool(name) and name not in (".", "..") and all(c.isalnum() or c in "_-." for c in name)


def settings_file(machines_dir: Path, machine: str, config: str) -> Path:
    """nc_machines\\<machine>\\cnc_settings_<config>.ini"""
    return machines_dir / machine / settings_file_name(config)


def machine_choices(machines_dir: Path) -> list[tuple[str, str]]:
    """(machine, config) of every nc_machines\\<machine>\\cnc_settings_<config>.ini."""
    choices = []
    if machines_dir.is_dir():
        for path in machines_dir.glob(f"*/{SETTINGS_PREFIX}*{SETTINGS_SUFFIX}"):
            config = path.name[len(SETTINGS_PREFIX):-len(SETTINGS_SUFFIX)]
            if path.is_file() and is_plain_name(config) and is_plain_name(path.parent.name):
                choices.append((path.parent.name, config))
    return sorted(choices)


def read_app_config(path: Path) -> tuple[str, str, str]:
    """(machine, config, screen orientation) from cnc_control.ini; orientation "" when
    not set. [machine] name and config; up to 1.6.1 it had only type (3axis / 5axis),
    which is now the configuration of the default machine."""
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        with path.open(encoding="utf-8-sig") as file:
            parser.read_file(file)
    except (OSError, configparser.Error):
        return DEFAULT_MACHINE, DEFAULT_CONFIG, ""
    machine = parser.get("machine", "name", fallback=DEFAULT_MACHINE).strip()
    config = parser.get("machine", "config", fallback="").strip().lower()
    if not config:
        config = parser.get("machine", "type", fallback=DEFAULT_CONFIG).strip().lower()
    orientation = parser.get("screen", "orientation", fallback="").strip().lower()
    return (machine if is_plain_name(machine) else DEFAULT_MACHINE,
            config if is_plain_name(config) else DEFAULT_CONFIG, orientation)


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
    global MACHINES_DIR, MACHINE, CONFIG, SCREEN_ORIENTATION, DEV_SOURCE_DIR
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
    MACHINE, CONFIG, SCREEN_ORIENTATION = read_app_config(APP_CONFIG)
    DEFAULTS_DIR = HOME_DIR / DEFAULTS_FOLDER_NAME
    PROGRAMS_DIR = DATA_DIR / PROGRAMS_FOLDER_NAME
    TOOLS_DIR = DATA_DIR / TOOLS_FOLDER_NAME
    MACHINES_DIR = DATA_DIR / MACHINES_FOLDER_NAME


APP_DIR = app_dir()
HOME_DIR: Path
APP_CONFIG: Path
DATA_DIR: Path  # the work folder
DEFAULTS_DIR: Path
PROGRAMS_DIR: Path
TOOLS_DIR: Path
MACHINES_DIR: Path  # nc_machines in the work folder
MACHINE: str  # machine folder in nc_machines, e.g. "optimill_bf20"
CONFIG: str  # its configuration, e.g. "3axis" or "5axis" (cnc_settings_<config>.ini)
DEV_SOURCE_DIR: Path | None  # development: app_virtual_cnc\\, the source of defaults\\
SCREEN_ORIENTATION: str  # "" = not in cnc_control.ini (older settings files have it)
_set_folders()
