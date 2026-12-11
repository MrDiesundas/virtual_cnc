"""Load the virtual CNC machine settings: nc_machines\\<machine>\\cnc_settings_<config>.ini
in the work folder (the machine and configuration chosen on F1 SETUP), and save the
app's own choices in cnc_control.ini (app_paths.APP_CONFIG)."""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path

from .app_paths import CONFIG, MACHINE, MACHINES_DIR, is_plain_name, settings_file
from .ini_file import set_ini_value
from .nc_interpreter import WORK_OFFSET_NAMES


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


# [work_offset] keys of X, Y, Z (mm) and A, B (degrees) of G54 .. G59 and the extended
# offsets G54.1 P1 .. P100 (MASSO G3), and the active one
AXIS_KEYS = ("x_mm", "y_mm", "z_mm", "a_deg", "b_deg")


def offset_prefix(index: int) -> str:
    """g54 .. g59, g54_1_p1 .. g54_1_p100"""
    return WORK_OFFSET_NAMES[index].lower().replace(".", "_").replace(" ", "_")


def work_offset_keys(index: int) -> tuple[str, ...]:
    """[work_offset] keys of G54 (index 0) .. G59 (index 5), G54.1 P1 (6) .. P100 (105)."""
    prefix = offset_prefix(index)
    return tuple(f"{prefix}_{key}" for key in AXIS_KEYS)


WORK_OFFSET_KEYS = work_offset_keys(0)
NO_OFFSET = (0.0, 0.0, 0.0, 0.0, 0.0)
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
class ToolSetter:
    """The tool setter ([tool_setter], MASSO F1 "Auto Tool Zero Settings"): machine
    coordinates in mm."""
    x: float  # Tool Setter X & Y Position: the centre of its top
    y: float
    z_safe: float  # Z Safe Distance to Tool Setter: Z the spindle rapids down to
    feed: float  # Tool Zero Feedrate: probing down onto the setter, mm/min
    # Machine Z where the spindle nose (the gauge line, where every tool file starts)
    # would sit on the setter's top: tool length = Z at the touch - gauge_z.
    gauge_z: float
    # Enable Auto Tool Zero: M06 measures the new tool (not the probe T1). Off: only F4
    # Auto Tool Zero measures (MASSO "Only Auto Tool Zero When Manually Requested").
    auto_tool_zero: bool = False
    # The tool length the work offsets' Z values are meant for (the reference tool, the
    # probe T1): a tool's Z offset is its measured length minus this.
    reference_length: float = 75.0

    def tool_offsets(self, lengths: dict[int, float]) -> dict[int, float]:
        """Z tool length offsets of the measured tools."""
        return {tool: round(length - self.reference_length, 4) + 0.0 for tool, length in lengths.items()}


TOOL_LENGTH_KEY = re.compile(r"^t(\d+)_mm$")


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
    # G55 .. G59 and G54.1 P1 .. P100 like G54, and the active work offset (0 .. 105)
    other_offsets: tuple[tuple[float, ...], ...] = (NO_OFFSET,) * (len(WORK_OFFSET_NAMES) - 1)
    active_offset: int = 0
    offset_names: tuple[str, ...] = ("",) * len(WORK_OFFSET_NAMES)  # Work Offset Name (F4)
    # G30 parking position, machine X, Y, Z in mm (None: the home position)
    parking: tuple[float, float, float] | None = None
    tool_setter: ToolSetter | None = None  # None: the machine has no tool setter
    # Tool lengths measured on the tool setter: tool number -> gauge line to tip, mm
    tool_lengths: dict[int, float] = field(default_factory=dict)

    @property
    def work_offset(self) -> tuple[float, float, float, float, float]:
        """G54 of X, Y, Z (mm), A, B (degrees)."""
        return (self.g54_x, self.g54_y, self.g54_z, self.g54_a, self.g54_b)

    @property
    def work_offsets(self) -> list[tuple[float, ...]]:
        """G54 .. G59."""
        return [self.work_offset, *self.other_offsets]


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
    others = tuple(tuple(number("work_offset", key, 0.0) for key in work_offset_keys(index))
                   for index in range(1, len(WORK_OFFSET_NAMES)))
    names = tuple(parser.get("work_offset", f"{offset_prefix(index)}_name", fallback="").strip()
                  for index in range(len(WORK_OFFSET_NAMES)))
    active_name = " ".join(parser.get("work_offset", "active", fallback="G54").strip().upper().split())
    if active_name not in WORK_OFFSET_NAMES:
        raise ValueError(f"[work_offset] active in {path.name} must be one of G54 to G59 "
                         "or G54.1 P1 to P100.")
    model = parser.get("machine", "model", fallback=default_model).strip()
    if not model.lower().endswith(".sc"):
        raise ValueError(f"[machine] model in {path.name} must be a SolidCraft .sc file.")
    parking = None
    if parser.has_section("parking"):
        parking = (number("parking", "x_mm", home_x), number("parking", "y_mm", home_y),
                   number("parking", "z_mm", home_z))
    tool_setter = None
    if parser.has_section("tool_setter"):
        values = {}
        for key in ("x_mm", "y_mm", "z_safe_mm", "feed_mm_per_min", "gauge_z_mm"):
            if not parser.has_option("tool_setter", key):
                raise ValueError(f"[tool_setter] {key} is missing in {path.name}.")
            values[key] = number("tool_setter", key, 0.0)
        if values["feed_mm_per_min"] <= 0:
            raise ValueError(f"[tool_setter] feed_mm_per_min in {path.name} must be greater than 0.")
        try:
            auto = parser.getboolean("tool_setter", "auto_tool_zero", fallback=False)
        except ValueError as exc:
            raise ValueError(f"[tool_setter] auto_tool_zero in {path.name} must be yes or no.") from exc
        tool_setter = ToolSetter(values["x_mm"], values["y_mm"], values["z_safe_mm"],
                                 values["feed_mm_per_min"], values["gauge_z_mm"], auto,
                                 number("tool_setter", "reference_length_mm", 75.0))
    lengths: dict[int, float] = {}
    if parser.has_section("tool_lengths"):
        for key in parser.options("tool_lengths"):
            match = TOOL_LENGTH_KEY.match(key)
            if match:
                lengths[int(match.group(1))] = number("tool_lengths", key, 0.0)
    return CncSettings(rapid, feed, home_x, home_y, home_z, orientation, *offset[:3], model,
                       *offset[3:], others, WORK_OFFSET_NAMES.index(active_name), names, parking,
                       tool_setter, lengths)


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


def save_work_offset(path: Path, offset: tuple[float, ...], index: int = 0) -> None:
    """Write a work offset (G54 .. G59 for index 0 .. 5: machine X, Y, Z of the work
    zero, and A, B if given) into the settings file."""
    for key, value in zip(work_offset_keys(index), offset):
        set_ini_value(path, "work_offset", key, f"{value:.4f}",
                      "Work offsets G54 .. G59: machine position of the work zero in mm.")


def save_active_offset(path: Path, index: int) -> None:
    """Write the active work offset (G54 .. G59) into the settings file."""
    set_ini_value(path, "work_offset", "active", WORK_OFFSET_NAMES[index],
                  "Work offsets G54 .. G59: machine position of the work zero in mm.")


def save_offset_name(path: Path, index: int, name: str) -> None:
    """Write the Work Offset Name of G54 .. G59 (index 0 .. 5) into the settings file."""
    text = " ".join(name.split())  # one line
    if any(char in text for char in "#;"):
        raise ValueError("a work offset name cannot contain # or ;")
    set_ini_value(path, "work_offset", f"{offset_prefix(index)}_name", text,
                  "Work offsets G54 .. G59: machine position of the work zero in mm.")


def save_home(path: Path, home: tuple[float, float, float]) -> None:
    """Write the home position (machine X, Y, Z in mm) into the settings file."""
    for key, value in zip(("x_mm", "y_mm", "z_mm"), home):
        set_ini_value(path, "home", key, f"{value:.4f}", "Home position: machine coordinates in mm.")


def save_parking(path: Path, parking: tuple[float, float, float]) -> None:
    """Write the G30 parking position (machine X, Y, Z in mm) into the settings file."""
    for key, value in zip(("x_mm", "y_mm", "z_mm"), parking):
        set_ini_value(path, "parking", key, f"{value:.4f}",
                      "G30 parking position: machine coordinates in mm (F4 TOOLS & OFFSETS).")


def save_tool_length(path: Path, tool: int, length: float) -> None:
    """Write a tool length measured on the tool setter (gauge line to tip, mm)."""
    set_ini_value(path, "tool_lengths", f"t{tool}_mm", f"{length:.4f}",
                  "Tool lengths measured with Auto Tool Zero (F4): spindle nose to tip in mm.")
