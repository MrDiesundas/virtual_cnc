"""Load the virtual CNC machine settings: nc_machines\\<machine>\\cnc_settings_<config>.ini
in the work folder (the machine and configuration chosen on F1 SETUP), and save the
app's own choices in cnc_control.ini (app_paths.APP_CONFIG)."""

from __future__ import annotations

import configparser
from dataclasses import dataclass
from pathlib import Path

from .app_paths import CONFIG, MACHINE, MACHINES_DIR, is_plain_name, settings_file
from .ini_file import set_ini_value


# nc_machines\<machine>\cnc_settings_<config>.ini of the machine chosen on F1
SETTINGS_FILE = settings_file(MACHINES_DIR, MACHINE, CONFIG)
CONFIG_NAMES = {"3axis": "3 axis (X Y Z)", "5axis": "5 axis (X Y Z A B)"}


def default_model(machine: str, config: str) -> str:
    """The model a settings file without [machine] model uses: _<machine>_<config>_cpl.sc
    next to it."""
    return f"_{machine}_{config}_cpl.sc"


def choice_text(machine: str, config: str) -> str:
    """F1 button text of a machine configuration."""
    return f"{machine}\n{CONFIG_NAMES.get(config, config)}"
# [work_offset] keys of X, Y, Z (mm) and A, B (degrees)
WORK_OFFSET_KEYS = ("g54_x_mm", "g54_y_mm", "g54_z_mm", "g54_a_deg", "g54_b_deg")
# Screen layout: "side" = narrow panel next to the SolidCraft window (full height),
# "landscape" = 1024 x 768 like a MASSO G3. "portrait" (the old touch layout) reads as side.
ORIENTATIONS = ("side", "landscape")
ORIENTATION_ALIASES = {"portrait": "side"}
DEFAULT_MODEL = "cnc_cpl.sc"
# Machine travel (min, max) in mm for X, Y, Z, the slider joint limits in cnc_cpl.sc.
# The GUI reads the real limits from the model's joints when it connects; these are
# used until then. MASSO style: machine zero is the home position, X and Y count up
# from it, Z is 0 at the top and negative downwards.
MACHINE_LIMITS: tuple[tuple[float, float], ...] = ((0.0, 100.0), (0.0, 80.0), (-100.0, 0.0))


@dataclass(frozen=True)
class CncSettings:
    rapid_feed: float = 5000.0  # G00, mm/min
    default_feed: float = 250.0  # G01 until F is programmed, mm/min
    home_x: float = 0.0  # machine coordinates, mm
    home_y: float = 0.0  # machine coordinates, mm
    home_z: float = 0.0  # machine coordinates, mm (Z0 is the top: tool clear of the table)
    orientation: str = "side"  # "side" (panel next to SolidCraft) or "landscape" (1024 x 768)
    # G54 work offset: machine position of the work zero (set with Axis Zero on F2/F3), mm
    g54_x: float = 0.0
    g54_y: float = 0.0
    g54_z: float = 0.0
    model: str = DEFAULT_MODEL  # SolidCraft design, relative to the settings file ([machine] model)
    g54_a: float = 0.0  # rotary axes A and B, degrees
    g54_b: float = 0.0

    @property
    def work_offset(self) -> tuple[float, float, float, float, float]:
        """G54 of X, Y, Z (mm), A, B (degrees)."""
        return (self.g54_x, self.g54_y, self.g54_z, self.g54_a, self.g54_b)


def load_settings(
    path: Path, limits: tuple[tuple[float, float], ...] | None = MACHINE_LIMITS,
    default_model: str = DEFAULT_MODEL,
) -> CncSettings:
    """Read the settings file. Raises ValueError naming the bad setting.

    limits checks the home position against the travel; None leaves that to the
    caller (the GUI checks it against the model's joint limits)."""
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        with path.open(encoding="utf-8-sig") as file:
            parser.read_file(file)
    except OSError as exc:
        raise ValueError(f"cannot read {path.name}: {exc}") from exc
    except configparser.Error as exc:
        raise ValueError(f"{path.name} is not a valid settings file: {exc}") from exc

    defaults = CncSettings()

    def number(section: str, key: str, default: float) -> float:
        try:
            return parser.getfloat(section, key, fallback=default)
        except ValueError as exc:
            raise ValueError(f"[{section}] {key} in {path.name} must be a number.") from exc

    rapid = number("feed", "rapid_feed_mm_per_min", defaults.rapid_feed)
    feed = number("feed", "default_feed_mm_per_min", defaults.default_feed)
    home_x = number("home", "x_mm", defaults.home_x)
    home_y = number("home", "y_mm", defaults.home_y)
    home_z = number("home", "z_mm", defaults.home_z)
    if rapid <= 0:
        raise ValueError(f"[feed] rapid_feed_mm_per_min in {path.name} must be greater than 0.")
    if feed <= 0:
        raise ValueError(f"[feed] default_feed_mm_per_min in {path.name} must be greater than 0.")
    for key, home, (low, high) in zip(("x_mm", "y_mm", "z_mm"), (home_x, home_y, home_z), limits or ()):
        if not low <= home <= high:
            raise ValueError(f"[home] {key} in {path.name} must be within {low:g} to {high:g} mm.")
    orientation = parser.get("screen", "orientation", fallback=defaults.orientation).strip().lower()
    orientation = ORIENTATION_ALIASES.get(orientation, orientation)
    if orientation not in ORIENTATIONS:
        raise ValueError(f"[screen] orientation in {path.name} must be side or landscape.")
    offset = tuple(number("work_offset", key, 0.0) for key in WORK_OFFSET_KEYS)
    model = parser.get("machine", "model", fallback=default_model).strip()
    if not model.lower().endswith(".sc"):
        raise ValueError(f"[machine] model in {path.name} must be a SolidCraft .sc file.")
    return CncSettings(rapid, feed, home_x, home_y, home_z, orientation, *offset[:3], model,
                       *offset[3:])


def save_orientation(path: Path, orientation: str) -> None:
    """Write [screen] orientation into an INI file (cnc_control.ini), keeping its comments."""
    if orientation not in ORIENTATIONS:
        raise ValueError(f"unknown orientation {orientation!r}")
    set_ini_value(path, "screen", "orientation", orientation,
                  "Screen layout: side (panel next to SolidCraft) or landscape (1024 x 768).")


def save_machine(path: Path, machine: str, config: str) -> None:
    """Write [machine] name and config into cnc_control.ini (and type, which 1.6.1 and
    before read)."""
    if not (is_plain_name(machine) and is_plain_name(config)):
        raise ValueError(f"unknown machine {machine!r} / {config!r}")
    set_ini_value(path, "machine", "name", machine,
                  "Machine: folder in nc_machines of the work folder.")
    set_ini_value(path, "machine", "config", config,
                  "Its configuration: settings in nc_machines\\<name>\\cnc_settings_<config>.ini.")
    set_ini_value(path, "machine", "type", config, "Read by version 1.6.1 and before.")


def save_work_offset(path: Path, offset: tuple[float, ...]) -> None:
    """Write the G54 work offset (machine X, Y, Z of the work zero, and A, B if given)
    into the settings file."""
    for key, value in zip(WORK_OFFSET_KEYS, offset):
        set_ini_value(path, "work_offset", key, f"{value:.4f}",
                      "G54 work offset: machine position of the work zero in mm (Axis Zero).")
