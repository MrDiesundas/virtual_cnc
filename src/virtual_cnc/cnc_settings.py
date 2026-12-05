"""Load the virtual CNC machine settings from cnc_settings.ini."""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass
from pathlib import Path

from .app_paths import DATA_DIR


SETTINGS_FILE = DATA_DIR / "cnc_settings.ini"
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
    model: str = DEFAULT_MODEL  # SolidCraft design next to the program ([machine] model)

    @property
    def work_offset(self) -> tuple[float, float, float]:
        return (self.g54_x, self.g54_y, self.g54_z)


def load_settings(
    path: Path, limits: tuple[tuple[float, float], ...] | None = MACHINE_LIMITS
) -> CncSettings:
    """Read the settings file. Raises ValueError naming the bad setting.

    limits checks the home position against the travel; None leaves that to the
    caller (the GUI checks it against the model's joint limits)."""
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        with path.open(encoding="utf-8") as file:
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
    offset = tuple(number("work_offset", f"g54_{axis}_mm", 0.0) for axis in "xyz")
    model = parser.get("machine", "model", fallback=defaults.model).strip()
    if not model.lower().endswith(".sc"):
        raise ValueError(f"[machine] model in {path.name} must be a SolidCraft .sc file.")
    return CncSettings(rapid, feed, home_x, home_y, home_z, orientation, *offset, model)


def set_ini_value(path: Path, section: str, key: str, value: str, comment: str = "") -> None:
    """Set key = value in [section] of an INI file, keeping every other line and
    comment. A missing key goes at the end of its section, a missing section (with
    the optional comment line) at the end of the file."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    header = re.compile(r"^\s*\[(.+?)\]\s*$")
    entry = re.compile(rf"^\s*{re.escape(key)}\s*[=:]", re.IGNORECASE)
    in_section = False
    replaced = False
    section_end: int | None = None
    for index, line in enumerate(lines):
        match = header.match(line)
        if match:
            if in_section:
                break
            in_section = match.group(1).strip().lower() == section.lower()
            if in_section:
                section_end = index + 1
            continue
        if in_section:
            if entry.match(line):
                lines[index] = f"{key} = {value}"
                replaced = True
                break
            if line.strip():
                section_end = index + 1
    if not replaced:
        if section_end is not None:
            lines.insert(section_end, f"{key} = {value}")
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ([""] if lines else []) + [f"[{section}]"]
            lines += [f"# {comment}"] if comment else []
            lines.append(f"{key} = {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_orientation(path: Path, orientation: str) -> None:
    """Write [screen] orientation into the settings file, keeping its comments."""
    if orientation not in ORIENTATIONS:
        raise ValueError(f"unknown orientation {orientation!r}")
    set_ini_value(path, "screen", "orientation", orientation,
                  "Screen layout: side (panel next to SolidCraft) or landscape (1024 x 768).")


def save_work_offset(path: Path, offset: tuple[float, ...]) -> None:
    """Write the G54 work offset (machine X, Y, Z of the work zero) into the settings file."""
    for axis, value in zip("xyz", offset):
        set_ini_value(path, "work_offset", f"g54_{axis}_mm", f"{value:.4f}",
                      "G54 work offset: machine position of the work zero in mm (Axis Zero).")
