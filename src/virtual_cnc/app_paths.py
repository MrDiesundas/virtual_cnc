"""Where the CNC control app finds its files (model, settings, NC programs, tools)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_FOLDER_NAME = "app_virtual_cnc"
PROGRAMS_FOLDER_NAME = "nc_programms"
TOOLS_FOLDER_NAME = "nc_tools"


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
    """The app folder with the model, cnc_settings.ini, nc_programms and nc_tools.

    Released: the .exe lies in it, next to nc_programms, so that is base itself.
    Development: the code lies in src/virtual_cnc, so the nearest app_virtual_cnc
    in base or a folder above it (the project folder). Falls back to base.
    """
    for folder in (base, *base.parents):
        if (folder / PROGRAMS_FOLDER_NAME).is_dir():
            return folder
        if (folder / APP_FOLDER_NAME / PROGRAMS_FOLDER_NAME).is_dir():
            return folder / APP_FOLDER_NAME
    return base


APP_DIR = app_dir()
DATA_DIR = data_dir(APP_DIR)
PROGRAMS_DIR = DATA_DIR / PROGRAMS_FOLDER_NAME
TOOLS_DIR = DATA_DIR / TOOLS_FOLDER_NAME
