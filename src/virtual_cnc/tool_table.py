"""Read CNC tool files (an INI-style [Tool] section, as in nc_tools\T3 (...).tol)."""

from __future__ import annotations

import configparser
from dataclasses import dataclass
from pathlib import Path

from .app_paths import TOOLS_DIR
from .nc_interpreter import MAX_TOOL
TOOL_FILE_PATTERNS = ("*.tol", "*.txt")


@dataclass(frozen=True)
class ToolData:
    number: int
    name: str
    diameter: float  # FluteDiameter, mm
    total_length: float  # mm
    free_length: float  # stick-out from the holder, mm
    cutting_length: float  # mm
    teeth: int
    spindle_speed: float  # rpm
    feed_rate: float  # mm/min
    feed_rate_z: float  # mm/min
    path: Path


def read_tool_file(path: Path) -> ToolData:
    """Parse one tool file. Raises ValueError if it has no usable [Tool] section."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    try:
        parser.read_string(text, source=str(path))
        section = parser["Tool"]
        number = int(section.get("Number", "").strip())
    except (configparser.Error, KeyError, ValueError) as exc:
        raise ValueError(f"{path.name}: not a tool file ({exc})") from exc

    def number_of(key: str) -> float:
        try:
            return float(section.get(key, "0").strip().replace(",", "."))
        except ValueError:
            return 0.0

    return ToolData(
        number=number,
        name=section.get("Name", "").strip(),
        diameter=number_of("FluteDiameter"),
        total_length=number_of("TotalLength"),
        free_length=number_of("FreeLength"),
        cutting_length=number_of("CuttingLength"),
        teeth=int(number_of("Teeth")),
        spindle_speed=number_of("SpindleSpeed"),
        feed_rate=number_of("FeedRate"),
        feed_rate_z=number_of("FeedRateZ"),
        path=path,
    )


def load_tool_files(folder: Path = TOOLS_DIR) -> dict[int, ToolData]:
    """All readable tool files in folder (not its subfolders), by tool number; numbers
    outside T1 .. T100 (the MASSO range) are left out."""
    tools: dict[int, ToolData] = {}
    if not folder.is_dir():
        return tools
    for pattern in TOOL_FILE_PATTERNS:
        for path in sorted(folder.glob(pattern)):
            try:
                tool = read_tool_file(path)
            except (OSError, ValueError):
                continue
            if 1 <= tool.number <= MAX_TOOL:
                tools.setdefault(tool.number, tool)
    return tools
