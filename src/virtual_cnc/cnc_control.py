"""Virtual CNC machine front end for the SolidCraft X/Y/Z assembly.

A control screen laid out like a MASSO G3 controller (F1-F6 screens, DRO, toolpath
view, Cycle Start / Feedhold, MDI, feed override). Start SolidCraft in remote mode,
jog the axes, load an NC program and run it: each block drives the axis joints in
SolidCraft at the programmed feed; T.. M6 shows the tool's body and hides the others.
"""

from __future__ import annotations

import configparser
import json
import logging
import logging.handlers
import math
import os
import platform
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import zipfile
from dataclasses import dataclass, replace as replace_fields
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable

from .joint_control import (
    PORT_RANGE,
    ControlClient,
    find_available_port,
    read_control_token,
)
from .app_paths import (
    APP_CONFIG,
    DATA_DIR,
    DEFAULTS_DIR,
    HOME_DIR,
    CONFIG,
    MACHINE,
    MACHINES_DIR,
    PROGRAMS_DIR,
    SCREEN_ORIENTATION,
    DEV_SOURCE_DIR,
    machine_choices,
    settings_file,
)
from .cnc_settings import (
    MACHINE_LIMITS,
    ORIENTATIONS,
    SETTINGS_FILE,
    WORK_OFFSET_NAMES,
    CncSettings,
    ToolSetter,
    choice_text,
    default_model,
    load_settings,
    save_machine,
    save_active_offset,
    save_home,
    save_offset_name,
    save_orientation,
    save_parking,
    save_tool_length,
    save_work_offset,
)
from .nc_interpreter import (
    ALL_AXES,
    AXES,
    ROTARY_AXES,
    Arc,
    CenterProbe,
    Dwell,
    Jump,
    Message,
    ModalState,
    Move,
    NcAlarm,
    NcError,
    MAX_TOOL,
    Pause,
    Probe,
    ProgramEnd,
    SelectWorkOffset,
    SetTemporaryOffset,
    SetWorkOffset,
    Step,
    ToolChange,
    compile_program,
    expand_subprograms,
    is_rotary_only,
)
from .probing import (
    CORNER_KEYS,
    CORNERS,
    ProbeSettings,
    describe,
    load_probe_settings,
    offset_from_surface,
    outside_corner_order,
    run_cycle,
    save_probe_settings,
)
from .teach import append_line, new_program, substitute_coordinates, taught_line
from .tool_table import TOOLS_DIR, ToolData, load_tool_files
from .user_files import (
    SyncReport,
    default_sources,
    differing_defaults,
    copy_earlier_files,
    earlier_app_dir,
    earlier_files,
    lock_file,
    refresh_defaults,
    restore_defaults,
    sync_defaults,
)

from . import RELEASE_DATE, __version__

APP_TITLE = f"Virtual CNC Control {__version__}"


NC_FILETYPES = [("NC programs", "*.nc *.ngc *.tap *.gcode"), ("All files", "*.*")]
CONNECT_TIMEOUT_S = 180  # wait for SolidCraft's control channel after starting it (slow PCs)
MODEL_LOAD_TIMEOUT_S = 300  # then wait until the model has loaded (its joints answer)
REUSED_MODEL_WAIT_S = 15  # the same for a SolidCraft found running (the link check retries)
CLIENT_TIMEOUT_S = 10.0  # one control request: a busy SolidCraft on a slow PC takes seconds
LINK_CHECK_MS = 2000  # how often the link to SolidCraft is checked (top bar)
LINK_PING_AFTER_S = 2.0  # ask SolidCraft when nothing has answered for this long
LINK_SLOW_AFTER_S = 5.0  # then show NO ANSWER in the top bar
AUTO_CONNECT_RETRY_S = 10.0  # look again for a running SolidCraft after a failed attempt
AUTO_CONNECT_BACKOFF_S = 60.0  # ... and after the same failure twice in a row
LOG_FILE = DATA_DIR / "cnc_control.log"  # connection steps and errors, for diagnosis
log = logging.getLogger("virtual_cnc")
START_SCRIPT = DATA_DIR / "start_solidcraft.bat"
START_SCRIPT_TIMEOUT_S = 30
UPDATE_INTERVAL_S = 0.05  # how often the joint position is sent during a move
UI_POLL_MS = 20
# How often the joints are read back from SolidCraft while the machine is idle, so the
# DRO follows axes dragged with the mouse in the CAD window.
MODEL_POLL_MS = 200
EDITOR_FONT = ("Consolas", 10)
# SolidCraft joint driving each NC axis, in the order of nc_interpreter.ALL_AXES:
# slider joints for X, Y, Z (mm), revolute joints for the 4th and 5th axis A, B
# (degrees). A model without a-axis / b-axis joints is a 3-axis machine: A and B
# are then dimmed and A/B words in a program are an error.
AXIS_JOINTS = {"X": "x-axis", "Y": "y-axis", "Z": "z-axis", "A": "a-axis", "B": "b-axis"}
NO_LIMITS = (-math.inf, math.inf)  # a rotary joint without limits turns endlessly


def axis_unit(axis: int) -> str:
    return "mm" if axis < len(AXES) else "deg"
# Tools are bodies named T<number> in the assembly (T2 = tool 2; T1 .. T100 as on the
# MASSO), all fixed to the spindle; a tool change shows the new tool's body and hides
# the others.
TOOL_BODY_RE = re.compile(r"^T(\d+)$")
TOOL_CHANGE_TIME_S = 1.0  # pause that stands for the change itself
# F2 Overrides: feed override slider range in percent (G01/G02/G03 feeds; up to x50 so
# long programs can be watched quickly; rapids keep the G00 rate) and the quick buttons.
OVERRIDE_MIN_PCT = 10
OVERRIDE_MAX_PCT = 5000
OVERRIDE_STEP_PCT = 10
OVERRIDE_PRESETS_PCT = (1000, 5000)
# Probe: the body T1 (a 3D touch probe, tool 1 as on the MASSO) on the spindle. The
# design's contact set "probe" (T1 and the work piece) is switched on while T1 is in
# the spindle, so a joint drive stops where the ball touches the work piece: that is
# the probe signal.
PROBE_TOOL = 1
PROBE_BALL_DIAMETER_MM = 4.0  # used when nc_tools\ has no file for T1
PROBE_FAST_FEED = 300.0  # mm/min, first touch
PROBE_SLOW_FEED = 30.0  # mm/min, second (measuring) touch
PROBE_BACKOFF_MM = 1.0  # back off between the two touches
PROBE_RETRACT_MM = 3.0  # back off after the measuring touch
# Tool setter: a part whose file (component) is named tool_setter*.sc, fixed to the
# table. The control keeps a contact set "tool setter" in the design of the setter and
# the tool in the spindle (hidden tools take part in contact too, so only that tool may
# be in it), and turns the set "probe" off while T1 is not in the
# spindle. Touching the setter stops the drive: that is the tool setter input. Auto
# Tool Zero (F4) measures the tool length with it, as on the MASSO.
PROBE_CONTACT_SET = "probe"
TOOL_SETTER_CONTACT_SET = "tool setter"
TOOL_SETTER_COMPONENT = "tool_setter"
# Probing window: the 3 x 3 grid (canvas units at font scale 1) and the circle
PROBE_GRID_PX = 320
PROBE_GRID0 = 85
PROBE_CELL = 50
PROBE_CIRCLE_PX = 50


def format_position(position: tuple[float, ...]) -> str:
    """X, Y, Z, and A / B when they are not 0 (degrees)."""
    return "  ".join(f"{axis}{value:+.3f}" for index, (axis, value) in enumerate(zip(ALL_AXES, position))
                     if index < len(AXES) or abs(value) > 1e-9)


# A G38 touch of a program run: (axis index, direction +1/-1, work position at the touch).
ProbeTouch = tuple[int, int, tuple[float, ...]]


def probe_touch_axis(start: tuple[float, ...], end: tuple[float, ...]) -> tuple[int, int] | None:
    """The axis and direction of a straight probe move along one axis, else None."""
    moving = [i for i, (a, b) in enumerate(zip(start, end)) if abs(b - a) > 1e-9]
    if len(moving) != 1:
        return None
    axis = moving[0]
    return axis, 1 if end[axis] > start[axis] else -1


def probe_summary(touches: list[ProbeTouch], radius: float,
                  work_offset: tuple[float, ...]) -> str:
    """The G38 touches of a program run: top, and for X/Y the edges, centre and width.

    A touch moving + found the low edge (edge = touch + radius), a touch moving - the
    high edge (edge = touch - radius); with both, the centre lies midway."""
    parts: list[str] = []
    downs = [pos[2] for axis, direction, pos in touches if axis == 2 and direction < 0]
    if downs:
        parts.append(f"top Z{downs[-1]:+.3f}")
    for axis in (0, 1):
        name = AXES[axis]
        low = [pos[axis] for a, d, pos in touches if a == axis and d > 0]
        high = [pos[axis] for a, d, pos in touches if a == axis and d < 0]
        if low and high:
            centre = (low[-1] + high[-1]) / 2
            width = high[-1] - low[-1] - 2 * radius
            parts.append(f"{name} centre {name}{centre:+.3f} (machine {name}{centre + work_offset[axis]:+.3f}), "
                         f"width {width:.3f}")
        elif low:
            parts.append(f"{name} low edge {name}{low[-1] + radius:+.3f}")
        elif high:
            parts.append(f"{name} high edge {name}{high[-1] - radius:+.3f}")
    return "Probed (work): " + "; ".join(parts) + "." if parts else ""


def read_nc_program(path: Path) -> list[str]:
    """Return the NC program's lines (blank lines kept, so numbers match the file)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return [line.rstrip() for line in text.splitlines()]


def control_directory() -> Path | None:
    """Folder where SolidCraft writes <port>.token and current.port for remote mode."""
    control_dir = os.environ.get("SOLIDCRAFT_CONTROL_DIR")
    if control_dir:
        return Path(control_dir)
    local_app_data = os.environ.get("LOCALAPPDATA")
    return Path(local_app_data) / "SolidCraft" / "control" if local_app_data else None


def candidate_ports() -> list[int]:
    """Ports a running SolidCraft may listen on: the one in current.port first."""
    ports: list[int] = []
    directory = control_directory()
    if directory is not None:
        try:
            current = int((directory / "current.port").read_text(encoding="utf-8").strip())
            if current in PORT_RANGE:
                ports.append(current)
        except (OSError, ValueError):
            pass
    ports.extend(port for port in PORT_RANGE if port not in ports)
    return ports


def find_running_solidcraft(timeout: float = 1.0) -> ControlClient | None:
    """Connect to a SolidCraft already running in remote mode, if there is one."""
    for port in candidate_ports():
        try:
            token = read_control_token(port)
            if not token:
                continue
            client = ControlClient(port, token, timeout)
            client.call("ui.inspect")
            return client
        except (OSError, RuntimeError, json.JSONDecodeError):
            continue  # no token file, nothing listening, or a stale/wrong token
    return None


SOLIDCRAFT_PROCESS = "solidcraft.exe"
RUNNING_SOLIDCRAFT_WAIT_S = 15.0
OTHER_SOLIDCRAFT_LOOK_S = 3.0  # while waiting for the started one: look for any other


def process_names() -> list[str]:
    """Names of the running processes, read with the Windows API (no tasklist: its output
    is in the language of Windows, and it can hang on some PCs)."""
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                    ("process_id", wintypes.DWORD), ("heap_id", ctypes.c_size_t),
                    ("module_id", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent_id", wintypes.DWORD), ("priority", ctypes.c_long),
                    ("flags", wintypes.DWORD), ("exe_file", ctypes.c_wchar * 260)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    names = []
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(ProcessEntry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            names.append(entry.exe_file)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return names


def solidcraft_running() -> bool:
    """Whether a SolidCraft process runs (even if it does not answer)."""
    try:
        return any(name.lower() == SOLIDCRAFT_PROCESS for name in process_names())
    except (AttributeError, OSError, ValueError) as exc:
        log.warning("could not list the processes: %s", exc)
        return False


def restart_command() -> tuple[list[str], dict[str, str]]:
    """Command line and environment that start this control again (F1 Machine, Restore).

    The release exe is a PyInstaller onefile: it unpacks itself into a temporary
    _MEI folder. A copy started with the inherited environment would take the running
    one's folder, which is deleted when this one closes ("Failed to remove temporary
    directory", and the new one, missing files, did not find SolidCraft).
    PYINSTALLER_RESET_ENVIRONMENT makes the new one unpack its own (PyInstaller 6.9+)."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        return [sys.executable] + sys.argv[1:], env
    return [sys.executable, "-m", "virtual_cnc"] + sys.argv[1:], env


# Where SolidCraft's installer puts it (Windows does not record the folder).
SOLIDCRAFT_INSTALL_DIRS = (r"%ProgramFiles%\SolidCraft", r"%ProgramFiles(x86)%\SolidCraft",
                           r"%LOCALAPPDATA%\Programs\SolidCraft")


def exe_from_start_script(script: Path) -> str:
    """The SOLIDCRAFT_EXE path set in start_solidcraft.bat ("" if none), so a path the
    user adapted there still counts."""
    try:
        text = script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(r'^\s*set\s+"?SOLIDCRAFT_EXE=([^"\r\n]+)"?', text, re.IGNORECASE | re.MULTILINE)
    return os.path.expandvars(match.group(1).strip()) if match else ""


def find_solidcraft_exe(config: Path | None = None, script: Path | None = None,
                        ) -> tuple[Path | None, str]:
    """(solidcraft.exe, where the path came from), or (None, the places looked at).
    Order: [solidcraft] exe in cnc_control.ini, SOLIDCRAFT_EXE in start_solidcraft.bat,
    the usual install folders."""
    config = config or APP_CONFIG
    script = script or START_SCRIPT
    looked: list[str] = []
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        with config.open(encoding="utf-8-sig") as file:
            parser.read_file(file)
    except (OSError, configparser.Error):
        pass
    configured = os.path.expandvars(parser.get("solidcraft", "exe", fallback="").strip().strip('"'))
    candidates = []
    if configured:
        candidates.append((configured, f"[solidcraft] exe in {config.name}"))
    in_script = exe_from_start_script(script)
    if in_script:
        candidates.append((in_script, f"SOLIDCRAFT_EXE in {script.name}"))
    for folder in SOLIDCRAFT_INSTALL_DIRS:
        expanded = os.path.expandvars(folder)
        if "%" not in expanded:
            candidates.append((str(Path(expanded) / SOLIDCRAFT_PROCESS), "install folder"))
    for path, source in candidates:
        if Path(path).is_file():
            return Path(path), source
        looked.append(path)
    return None, ", ".join(dict.fromkeys(looked))


def start_solidcraft(exe: Path, port: int, model: Path) -> None:
    """Start SolidCraft in remote mode on port, directly (no batch file, no console), in
    the model's folder. It runs on its own: closing the control leaves it open.

    The model is not given on the command line: opened that way SolidCraft asks
    "Linked files in other folders ... Load them?" for the tools in the nc_tools folder. The
    control opens it through the control channel instead (doc.open), which loads the
    linked tools without asking."""
    # Not the release exe's own variables (Tcl/Tk paths, PyInstaller's temporary folder).
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("_PYI", "_MEI"))
           and key.upper() not in ("TCL_LIBRARY", "TK_LIBRARY", "PYINSTALLER_RESET_ENVIRONMENT")}
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        subprocess.Popen(
            [str(exe), "--control", str(port)], cwd=str(model.parent), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, creationflags=flags)
    except OSError as exc:
        raise RuntimeError(f"could not start {exe}: {exc}") from exc


def run_start_script(port: int, script: Path | None = None, model: Path | None = None) -> None:
    """Start SolidCraft in remote mode on port through start_solidcraft.bat,
    opening model (default: the one the script names).

    The batch file holds the SolidCraft path, so it can be adapted per PC.
    Raises RuntimeError with the script's message when it fails.
    """
    script = script or START_SCRIPT
    if not script.is_file():
        raise RuntimeError(f"{script.name} was not found in {script.parent}.")
    # The script's output goes to a temporary file, not a pipe: SolidCraft, started
    # by the script, inherits the script's handles, and an inherited pipe would
    # keep us waiting until SolidCraft exits. A file only needs the script to end.
    with tempfile.TemporaryFile() as output_file:
        try:
            result = subprocess.run(
                ["cmd.exe", "/c", str(script), str(port)] + ([str(model)] if model else []),
                cwd=script.parent,
                stdin=subprocess.DEVNULL,
                stdout=output_file,
                stderr=subprocess.STDOUT,
                timeout=START_SCRIPT_TIMEOUT_S,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"{script.name} did not finish within {START_SCRIPT_TIMEOUT_S} s."
            ) from exc
        output_file.seek(0)
        output = " ".join(output_file.read().decode("oem", errors="replace").split())
    if result.returncode != 0:
        raise RuntimeError(f"{script.name} failed: {output or f'exit code {result.returncode}'}")


DEFAULT_CUTTER_LENGTH_MM = 20.0  # stick-out when the tool file gives none


@dataclass(frozen=True)
class HolderGeometry:
    """The tool holder of an existing tool, in the tool component's coordinates
    (= world coordinates with the spindle at machine Z0, where the tools were built)."""
    x: float
    y: float
    bottom_z: float  # holder bottom = top of the cutter
    radius: str  # expression, e.g. "(32 mm) / 2"
    height: str  # expression, e.g. "45"


def read_holder_geometry(feature_inspection: Any) -> HolderGeometry:
    """The holder cylinder from a timeline.inspect result of a "T<n> holder" feature."""
    try:
        definition = feature_inspection["definition"]
        x, y, z = (float(v) for v in definition["base"])
        axis = [float(v) for v in definition.get("axis", (0, 0, 1))]
        if axis != [0.0, 0.0, 1.0]:
            raise ValueError(f"holder axis {axis} is not +Z")
        return HolderGeometry(x, y, z, str(definition["radius"]), str(definition["height"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"unexpected holder feature: {exc}") from exc


def cutter_length(data: ToolData) -> float:
    """How far the cutter sticks out of the holder: FreeLength, else CuttingLength."""
    for value in (data.free_length, data.cutting_length):
        if value > 0:
            return value
    return DEFAULT_CUTTER_LENGTH_MM


def tool_build_commands(number: int, data: ToolData, holder: HolderGeometry,
                        spindle_occurrence: str) -> list[dict[str, Any]]:
    """SolidCraft commands that build tool T<number> like the existing tools: a component
    T<number> with the holder and the cutter as one body T<number>, a rigid joint
    "tool-holder T<number>" to the spindle, hidden. Run them with the spindle at Z0."""
    if data.diameter <= 0:
        raise ValueError(f"T{number}: the tool file gives no FluteDiameter.")
    name = f"T{number}"
    length = cutter_length(data)
    return [
        {"command": "component.create",
         "params": {"name": name, "parent": 0, "activate": True, "grounded": False}},
        {"command": "solid.cylinder",
         "params": {"name": f"{name} holder", "body_name": name, "operation": "new_body",
                    "radius": holder.radius, "height": holder.height,
                    "base": [holder.x, holder.y, holder.bottom_z], "axis": "Z"}},
        {"command": "solid.cylinder",
         "params": {"name": f"{name} cutter", "operation": "join", "participants": [name],
                    "diameter": f"{data.diameter:g} mm", "height": f"{length:g}",
                    "base": [holder.x, holder.y, round(holder.bottom_z - length, 6)], "axis": "Z"}},
        {"command": "component.activate", "params": {"component": 0}},
        {"command": "joint.as_built",
         "params": {"type": "rigid", "a": spindle_occurrence, "b": f"{name}:1",
                    "name": f"tool-holder {name}", "quiet": True}},
        {"command": "browser.visibility", "params": {"visible": False, "items": [name]}},
    ]


# Tools as files of their own (since 1.6.2): nc_tools\T<n>.sc, linked into each machine's
# model, so every machine uses the same tools. Origin = gauge line (spindle nose) on
# the tool axis, Z up: the holder from Z-45 to Z0, the cutter below it.
TOOL_FILE_FORMAT = "solidcraft/76"  # used when no other tool file shows SolidCraft's format
TOOL_HOLDER_RADIUS = "16 mm"
TOOL_HOLDER_HEIGHT = "45"


def tool_design_document(number: int, data: ToolData, template: dict[str, Any] | None = None
                         ) -> dict[str, Any]:
    """The design (document.json) of the tool file T<number>.sc: the holder of template
    (another tool file's design: its "<T> holder" cylinder; default Ø32 x 45) and the
    cutter of the tool file (Ø FluteDiameter, FreeLength long), as one body T<number>."""
    if data.diameter <= 0:
        raise ValueError(f"T{number}: the tool file gives no FluteDiameter.")
    name = f"T{number}"
    radius, height = TOOL_HOLDER_RADIUS, TOOL_HOLDER_HEIGHT
    file_format = TOOL_FILE_FORMAT
    if template:
        file_format = str(template.get("format", file_format))
        holder = next((f for f in template.get("features", [])
                       if str(f.get("name", "")).endswith(" holder") and f.get("type") == "cylinder"), None)
        if holder:
            radius, height = str(holder["radius"]), str(holder["height"])
    holder_height = float(height)
    length = cutter_length(data)
    return {
        "features": [
            {"axis": [0.0, 0.0, 1.0], "base": [0.0, 0.0, -holder_height], "body_names": [name],
             "height": height, "id": 1, "name": f"{name} holder", "operation": "new_body",
             "param_names": ["d1", "d2"], "radius": radius, "requested_body_names": [name],
             "suppressed": False, "type": "cylinder"},
            {"axis": [0.0, 0.0, 1.0], "base": [0.0, 0.0, round(-holder_height - length, 6)],
             "height": f"{length:g}", "id": 2, "name": f"{name} cutter", "operation": "join",
             "param_names": ["d3", "d4"], "participants": [name],
             "radius": f"{data.diameter / 2:g} mm", "suppressed": False, "type": "cylinder"},
        ],
        "format": file_format,
        "name": name,
        "next_component_color_index": 0,
        "next_id": 3,
        "params": [],
        "units": "mm",
    }


def write_tool_design(path: Path, document: dict[str, Any]) -> None:
    """Write a SolidCraft design file (.sc: a zip with document.json); SolidCraft builds
    its bodies when it reads it. Via a temporary file, so no half file is left."""
    temporary = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("document.json", json.dumps(document, indent=1))
        archive.writestr("container.json", '{"format":"solidcraft-container/1"}')
    os.replace(temporary, path)


def read_design_document(path: Path) -> dict[str, Any] | None:
    """document.json of a .sc file, or None."""
    try:
        with zipfile.ZipFile(path) as archive:
            document = json.loads(archive.read("document.json"))
        return document if isinstance(document, dict) else None
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


def row_major(transform: Any) -> list[float]:
    """An occurrence transform as SolidCraft lists it (4 rows: the X, Y, Z axes and the
    position, each with a 4th number) as the row-major 4x4 matrix commands take."""
    rows = [[float(v) for v in row] for row in transform]
    if len(rows) != 4 or any(len(row) != 4 for row in rows):
        raise ValueError(f"not a 4x4 transform: {transform}")
    return [rows[column][row] for row in range(4) for column in range(4)]


def linked_tool_commands(number: int, path: Path, gauge: list[float],
                         spindle_occurrence: str) -> list[dict[str, Any]]:
    """SolidCraft commands that link the tool file path as tool T<number>: placed with
    its origin on the gauge pose (row-major 4x4, that of another tool), a rigid joint
    "tool-holder T<number>" to the spindle there, hidden."""
    name = f"T{number}"
    origin = [gauge[3], gauge[7], gauge[11]]
    x_axis, z_axis = [gauge[0], gauge[4], gauge[8]], [gauge[2], gauge[6], gauge[10]]
    return [
        {"command": "component.activate", "params": {"component": 0}},
        {"command": "component.insert_design",
         "params": {"path": str(path), "name": name, "to_matrix": gauge}},
        {"command": "joint.as_built",
         "params": {"type": "rigid", "a": spindle_occurrence, "b": f"{name}:1",
                    "at": {"frame": {"origin": origin, "x": x_axis, "z": z_axis}},
                    "name": f"tool-holder {name}", "quiet": True}},
        {"command": "browser.visibility", "params": {"visible": False, "items": [name]}},
        {"command": "browser.visibility", "params": {"visible": False, "joints": [f"tool-holder {name}"]}},
    ]


def home_moves(
    position: tuple[float, ...], home: tuple[float, ...], rapid_feed: float
) -> list[Move]:
    """Rapid moves to home: Z up before X/Y, or X/Y before Z down, so the tool
    never travels across the table low. Rotary axes (values after X, Y, Z) turn
    to home's values while Z is at its highest; a home without them keeps them.
    Line 0 marks moves outside the program."""
    x, y, z = position[:3]
    rotary = tuple(position[3:])
    hx, hy, hz = home[:3]
    home_rotary = tuple(home[3:]) if len(home) > 3 else rotary
    if hz >= z:
        waypoints = [(x, y, hz) + rotary, (x, y, hz) + home_rotary, (hx, hy, hz) + home_rotary]
    else:
        waypoints = [(x, y, z) + home_rotary, (hx, hy, z) + home_rotary, (hx, hy, hz) + home_rotary]
    moves = []
    position = tuple(position)
    for target in waypoints:
        if target != position:
            moves.append(Move(0, position, target, rapid_feed, True))
            position = target
    return moves


def find_tools(measure_result: Any) -> tuple[dict[int, str], list[int]]:
    """Tool bodies in a document.inspect result: {number: body name} and the
    numbers of those that are visible."""
    tools: dict[int, str] = {}
    visible: list[int] = []
    bodies = measure_result.get("bodies") if isinstance(measure_result, dict) else None
    for body in bodies if isinstance(bodies, list) else []:
        name = body.get("name") if isinstance(body, dict) else None
        match = TOOL_BODY_RE.match(name) if isinstance(name, str) else None
        if match and 1 <= int(match.group(1)) <= MAX_TOOL:
            number = int(match.group(1))
            tools[number] = name
            if body.get("visible", True):
                visible.append(number)
    return tools, sorted(visible)


def find_occurrences(joint_inspection: Any) -> dict[str, str]:
    """Component name -> occurrence name of every part a joint holds, from a joint.inspect
    result of all joints (e.g. "T2" -> "T2:1", "tool_setter" -> "tool_setter:1")."""
    occurrences: dict[str, str] = {}
    joints = joint_inspection.get("joints") if isinstance(joint_inspection, dict) else None
    for joint in joints if isinstance(joints, list) else []:
        for side in ("a", "b"):
            origin = joint.get(side) if isinstance(joint, dict) else None
            if not isinstance(origin, dict):
                continue
            component, occurrence = origin.get("component_name"), origin.get("occurrence_name")
            if isinstance(component, str) and isinstance(occurrence, str):
                occurrences.setdefault(component, occurrence)
    return occurrences


def find_tool_setter(occurrences: dict[str, str]) -> str | None:
    """The occurrence of the tool setter (a component named tool_setter*), if any."""
    for component in sorted(occurrences):
        if component.lower().startswith(TOOL_SETTER_COMPONENT):
            return occurrences[component]
    return None


def tool_length_from_touch(touch_z: float, gauge_z: float) -> float:
    """Tool length (spindle nose to tip, mm) from the machine Z where the tip touched
    the tool setter and the machine Z where the spindle nose would sit on it."""
    return round(touch_z - gauge_z, 4) + 0.0


def tool_label(tool: int | None) -> str:
    if tool is None:
        return "Tool: unknown"
    return "Tool: none" if tool == 0 else f"Tool: T{tool}"


def find_slider_index(joint_inspection: Any, joint_name: str, rotary: bool = False) -> int:
    """Index of the slider joint's distance coordinate (mm) in a joint.inspect result;
    with rotary, of the revolute joint's angle coordinate (degrees)."""
    kind, name, unit = ("revolute", "angle", "deg") if rotary else ("slider", "distance", "mm")
    joints = joint_inspection.get("joints") if isinstance(joint_inspection, dict) else None
    for joint in joints if isinstance(joints, list) else []:
        if not isinstance(joint, dict) or joint.get("name") != joint_name:
            continue
        if joint.get("type") != kind:
            continue
        for index, coordinate in enumerate(joint.get("values") or []):
            if (
                isinstance(coordinate, dict)
                and coordinate.get("name") == name
                and coordinate.get("unit") == unit
            ):
                return index
    raise RuntimeError(
        f'The "{joint_name}" {kind} joint was not found or has no {name} coordinate in {unit}.'
    )


def read_joint_position(
    joint_inspection: Any, joint_name: str, coordinate_index: int
) -> float | None:
    """A slider joint's current distance from a joint.inspect result, if SolidCraft reports it."""
    try:
        for joint in joint_inspection["joints"]:
            if joint.get("name") == joint_name:
                value = joint["values"][coordinate_index].get("value")
                return float(value) if value is not None else None
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return None


def read_axis_positions(
    joint_inspection: Any, coordinate_index: dict[str, int]
) -> tuple[float, ...] | None:
    """The X, Y, Z, A, B joint values from a joint.inspect result of all joints, if all
    are there. A and B are 0 when coordinate_index does not have them (3-axis model)."""
    values = [read_joint_position(joint_inspection, AXIS_JOINTS[axis], coordinate_index.get(axis, 0))
              if axis in AXES or axis in coordinate_index else 0.0
              for axis in ALL_AXES]
    if any(value is None for value in values):
        return None
    return tuple(values)  # type: ignore[arg-type]


def list_nc_programs(folder: Path, patterns: tuple[str, ...]) -> list[Path]:
    """NC programs in folder and its subfolders: the folder's own first, then by subfolder."""
    if not folder.is_dir():
        return []
    found = {p for pattern in patterns for p in folder.rglob(pattern) if p.is_file()}
    return sorted(found, key=lambda p: (len(p.relative_to(folder).parts) > 1,
                                        p.relative_to(folder).as_posix().lower()))


def read_joint_limits(
    joint_inspection: Any, joint_name: str, coordinate_index: int
) -> tuple[float, float] | None:
    """A slider joint's (min, max) limits from a joint.inspect result, if it has any."""
    try:
        for joint in joint_inspection["joints"]:
            if joint.get("name") == joint_name:
                low, high = joint["values"][coordinate_index]["limits"]
                low, high = float(low), float(high)
                return (low, high) if low < high else None
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return None


# --- Look -------------------------------------------------------------------
# Dark control-panel screen modelled on the MASSO G3 layout: status bar, F1-F6
# screen tabs, toolpath view with active G codes, DRO and machine buttons.

BG = "#0a1214"
PANEL = "#0d1a1c"
EDGE = "#2b5e63"
CYAN = "#19dcec"
ORANGE = "#ff8a1c"
WHITE = "#f2f5f5"
MUTED = "#8fa3a6"
BEIGE = "#d9cfc3"
BTN = "#15272a"
BTN_ACTIVE = "#1f3a3e"
TAB_ACTIVE = "#1d5559"
GREEN = "#1f9a2a"
RED = "#d93030"
YELLOW = "#d8cf2a"
CUT = "#ffd21f"
RAPID = "#e8e8e8"
TRAIL = "#19dcec"
VIEW_BG = "#060c0d"
FONT = "Segoe UI"
MONO = "Consolas"

PAGES = (
    ("F1", "SETUP"),
    ("F2", "PROGRAM & MDI"),
    ("F3", "JOG & PROBING"),
    ("F4", "TOOLS & OFFSETS"),
    ("F5", "CONVERSATIONAL"),
    ("F6", "LOAD FILE"),
)
JOG_STEPS_MM = (1.0, 0.5, 0.1, 0.01)  # step mode distances, as on the MASSO F3 screen
JOG_SPEED_DEFAULT_PCT = 20  # continuous / step jog speed, % of the G00 rapid feed
HOME_HOLD_MS = 3000  # Home is pressed and held for 3 s, like on the MASSO
LAMP_ON = "#3ddc54"
LAMP_OFF = "#26363a"
PREVIEW_DELAY_MS = 400
MDI_HISTORY = 20
# Fixed window sizes in Tk pixels. On a 1920 x 1080 screen at 125 % Tk works in
# 1536 x 864, so 1 Tk pixel is 1.25 screen pixels: the side panel is 750 x 980 on screen.
SIDE_PANEL_WIDTH = 600
SIDE_PANEL_HEIGHT = 784
LANDSCAPE_WIDTH = 1024
LANDSCAPE_HEIGHT = 768
SIDE_FONT_SCALE = 0.85  # fonts in the side panel, relative to the landscape screen
SHORT_PAGE_NAMES = {"F1": "SETUP", "F2": "PROGRAM", "F3": "JOG", "F4": "TOOLS",
                    "F5": "CONV.", "F6": "FILES"}


# Named fonts shared by all widgets: the side panel scales them all at once.
_named_fonts: dict[tuple[str, int, str], tkfont.Font] = {}
_fonts_root: Any = None
_font_scale = 1.0


def _scaled(size: int) -> int:
    return size if _font_scale == 1.0 else max(6, round(size * _font_scale))


def F(family: str, size: int, weight: str = "normal") -> tkfont.Font:
    """The named font for (family, size, weight) at the current scale."""
    global _fonts_root
    root = tk._default_root  # type: ignore[attr-defined]
    if root is not _fonts_root:  # a new Tk root: fonts of the old one are gone
        _named_fonts.clear()
        _fonts_root = root
    key = (family, size, weight)
    font = _named_fonts.get(key)
    if font is None:
        font = tkfont.Font(family=family, size=_scaled(size), weight=weight)
        _named_fonts[key] = font
    return font


def set_font_scale(scale: float) -> None:
    """Scale every named font (1.0 = the sizes written in the code)."""
    global _font_scale
    _font_scale = scale
    for (_family, size, _weight), font in _named_fonts.items():
        font.configure(size=_scaled(size))


def flat_button(parent: tk.Misc, text: str, command: Callable[[], Any] | None = None,
                bg: str = BTN, fg: str = WHITE, font: Any = None, **options: Any) -> tk.Button:
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg, font=font or F(FONT, 9),
        activebackground=BTN_ACTIVE, activeforeground=WHITE, disabledforeground="#4f6467",
        relief=tk.FLAT, bd=0, highlightthickness=1, highlightbackground=EDGE,
        highlightcolor=CYAN, cursor="hand2", **options,
    )


def panel(parent: tk.Misc, **options: Any) -> tk.Frame:
    return tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=EDGE, **options)


def label(parent: tk.Misc, text: str = "", fg: str = WHITE, size: int = 10,
          weight: str = "normal", bg: str = PANEL, **options: Any) -> tk.Label:
    return tk.Label(parent, text=text, fg=fg, bg=bg, font=F(FONT, size, weight), **options)


def path_points(steps: list[Step], offset: tuple[float, ...] = (0.0, 0.0)
                ) -> list[tuple[list[tuple[float, float]], bool]]:
    """XY polylines of the program's moves: (points, rapid) per move or arc. The steps
    are machine coordinates; offset (the work offset) makes them work coordinates."""
    ox, oy = offset[:2]
    paths = []
    for step in steps:
        if isinstance(step, Move) and not isinstance(step, Jump):
            if step.start[:2] != step.end[:2]:
                paths.append(([(step.start[0] - ox, step.start[1] - oy),
                               (step.end[0] - ox, step.end[1] - oy)], step.rapid))
        elif isinstance(step, Arc):
            count = max(8, int(step.turns * 72))
            points = [step.at(i / count) for i in range(count + 1)]
            paths.append(([(x - ox, y - oy) for x, y, *_ in points], False))
    return paths


PROBE_DATA_FILE = "MASSO Probe data.txt"  # G38.6 writes its touch points here (programs folder)


class _ProbeDriver:
    """The machine of a probing cycle (probing.ProbeMachine): rapid moves, and touches
    whose slow (measuring) touch runs at the Probing Feedrate."""

    def __init__(self, app: "CncControlApp", feed: float) -> None:
        self.app = app
        self.feed = feed

    def position(self) -> tuple[float, ...]:
        return tuple(self.app.position)

    def move_axis(self, axis: int, value: float) -> None:
        self.app._move_axis(axis, value)

    def touch(self, axis: int, direction: int, distance: float) -> float:
        return self.app._touch(axis, direction, distance, self.feed)


class ProbeContact(RuntimeError):
    """A joint drive stopped because the probe touched the work piece."""

    def __init__(self, axis: str, position: tuple[float, ...], parts: str) -> None:
        super().__init__(f"probe touched ({parts}) while moving {axis} at machine "
                         f"{format_position(position)} mm")
        self.axis = axis
        self.position = position
        self.parts = parts


class CncControlApp:
    def __init__(self, root: tk.Tk, defaults_report: SyncReport | None = None) -> None:
        self.root = root
        self.defaults_report = defaults_report or SyncReport()
        self.root.title(f"{APP_TITLE} ({RELEASE_DATE})")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)  # fixed size, see apply_orientation

        settings_error: str | None = None
        try:
            self.settings = load_settings(SETTINGS_FILE, limits=None,
                                          default_model=default_model(MACHINE, CONFIG))
        except ValueError as exc:
            self.settings = CncSettings(model=default_model(MACHINE, CONFIG))
            settings_error = f"Settings not loaded ({exc}); using defaults."

        # [machine] model is relative to the settings file (its machine folder)
        self.design_file = SETTINGS_FILE.parent / self.settings.model
        # Machine travel; replaced by the model's joint limits when SolidCraft connects.
        # X, Y, Z, A, B; None for a rotary axis the model does not have.
        self.axis_limits: tuple[tuple[float, float] | None, ...] = MACHINE_LIMITS + (None, None)
        self.client: ControlClient | None = None
        self.coordinate_index: dict[str, int] = {}
        self.client_lock = threading.Lock()
        # _drive bumps drive_serial and holds drive_depth > 0 while it moves joints, so a
        # read-back of the model never overwrites a position the GUI is driving to.
        self.drive_serial = 0
        self.drive_depth = 0
        self.model_poll_busy = False
        self.model_poll_started = False
        self.connecting = False  # a connect attempt is under way (worker thread)
        self.link_state = ("offline", "")  # (state, detail) in the top bar, see _set_link
        self.link_check_busy = False
        self.auto_connect_next = 0.0  # monotonic time of the next look for a running SolidCraft
        self.auto_connect_error = ""  # last failure of an automatic connect
        self.position: tuple[float, ...] = (0.0,) * len(ALL_AXES)  # last position sent, mm / deg
        self.tools: dict[int, str] = {}  # tool number -> body name in SolidCraft
        self.tool_data: dict[int, ToolData] = load_tool_files()
        self.current_tool: int | None = None  # 0 = empty spindle, None = unknown
        self.nc_path: Path | None = None
        self.saved_text = ""
        self.running = False
        self.stop_event = threading.Event()
        self.hold_event = threading.Event()  # set = feed hold
        self.single_block = False
        self.override = 1.0  # feed override, read by the motion thread
        self.start_line: int | None = None  # Jump to Line
        self.current_line: int | None = None  # highlighted line (Jump to Line, run, click; Teach)
        self.block_paused = False  # single block: the run waits between two blocks
        # Teach in a single block pause: (program lines, taught line, its modal state);
        # the run goes on from the taught position with the lines after it
        self.taught_resume: tuple[list[str], int, ModalState | None] | None = None
        self.jobs = 0
        self.modal: ModalState | None = None
        self.run_modal: dict[int, ModalState] = {}
        self.preview_steps: list[Step] = []
        self.preview_job: str | None = None
        self.trail: list[tuple[float, float]] = []
        self.manual_spindle = "STOP"
        self.manual_coolant = False
        self.mdi_history: list[str] = []
        self.mdi_index = 0
        # G54 .. G59 (machine mm / degrees) and the active one (0 .. 5); work_offset is it
        self.work_offsets: list[tuple[float, ...]] = list(self.settings.work_offsets)
        self.active_offset = self.settings.active_offset
        self.offset_names: list[str] = list(self.settings.offset_names)  # Work Offset Name (F4)
        # G92 temporary offset, added to the active work offset; not saved (G92.1 clears it)
        self.temporary_offset: tuple[float, ...] = (0.0,) * len(ALL_AXES)
        self.parking = self.settings.parking  # G30 position (machine X Y Z); None: home
        self.optional_stop = False  # M01 stops only when Optional Stop is on (Ctrl+O)
        self.line_origin: list[int] = []  # running program line -> editor line (M98 sub-programs)
        self.message_window: tk.Toplevel | None = None  # MSG display
        self.run_mode = "program"  # F2 shows the program panel, F3 the jog panel
        self.jog_mode = "step"
        self.jog_step = JOG_STEPS_MM[2]
        self.jog_speed_pct = float(JOG_SPEED_DEFAULT_PCT)
        self.jogging = False
        self.jog_release = threading.Event()  # continuous jog: button released
        self.jog_abort = threading.Event()  # E-STOP or closing
        self.home_hold_job: str | None = None
        self.probe_triggered = False  # probe input lamp on F3
        self.probe_window: tk.Toplevel | None = None
        self.probe_result = tk.StringVar(value="No probe result yet.")
        self.probe_settings = ProbeSettings()  # the Probing window's values ([probing])
        self.probe_outside = False  # Inside/Outside of the Probing window
        self.probe_vars: dict[str, tk.StringVar] = {}
        self.probing = False  # a probing cycle runs
        self.probe_cell: tuple[int, int] | None = None  # its grid cell (None = the circle)
        self.run_program: tuple[list[str], dict[int, ModalState]] | None = None
        self.program_touches: list[ProbeTouch] = []  # G38 touches of the current run
        self.building_tool = False  # a tool is being created in the CAD model
        self.measuring_tool = False  # Auto Tool Zero runs
        self.tool_setter_occurrence: str | None = None  # the model's tool setter, if any
        self.tool_occurrences: dict[int, str] = {}  # tool number -> its occurrence
        self.last_contact_parts = ""  # the parts of the last touch ("tool_setter / T2")
        self.ui_queue: queue.Queue[tuple[Callable[..., Any], tuple[Any, ...]]] = queue.Queue()

        self.status = tk.StringVar(value="Press F1 SETUP > Start / Connect SolidCraft to begin.")
        self.nc_file_text = tk.StringVar(value="New program")
        self.jog_speed_value = tk.DoubleVar(value=self.jog_speed_pct)
        self.override_value = tk.DoubleVar(value=100.0)

        self._build_top_bar()
        self._build_tabs()
        self.pages: dict[str, tk.Frame] = {}
        container = tk.Frame(root, bg=BG)
        container.grid(row=2, column=0, sticky="nsew", padx=8, pady=(0, 8))
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        for key, _ in PAGES:
            page = tk.Frame(container, bg=BG)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = page
        self._build_setup_page(self.pages["F1"])
        self._build_run_page(self.pages["F2"])
        # F3 JOG & PROBING is the F2 screen with the jog panel in place of the program panel.
        self.pages["F3"].destroy()
        self.pages["F3"] = self.pages["F2"]
        self._build_tools_page(self.pages["F4"])
        self._build_conversational_page(self.pages["F5"])
        self._build_files_page(self.pages["F6"])
        # The screen layout is the app's (cnc_control.ini); older settings files had it.
        self.orientation = (SCREEN_ORIENTATION if SCREEN_ORIENTATION in ORIENTATIONS
                            else self.settings.orientation)

        for index, (key, _) in enumerate(PAGES, start=1):
            root.bind(f"<F{index}>", lambda _e, k=key: self.show_page(k))
        root.bind("<Control-s>", self._ctrl_s)
        root.bind("<Escape>", lambda _e: self.feed_hold())
        root.bind("<Control-r>", lambda _e: self.rewind())
        root.bind("<Control-m>", lambda _e: self.toggle_mdi())
        root.bind("<Control-o>", lambda _e: self.toggle_optional_stop())

        notes = [note for note in (settings_error, self.defaults_report.summary()) if note]
        if notes:
            self.status.set(" ".join(notes))
        self.apply_orientation(self.orientation, save=False)
        self.show_page("F1")
        self._show_position(self.position)
        self._show_machine_state()
        self._refresh_tool_table()
        self._update_controls()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._poll_ui_queue()
        self._tick_clock()
        self.root.after(LINK_CHECK_MS, self._check_link)

    # --- Layout --------------------------------------------------------------

    def _build_top_bar(self) -> None:
        bar = tk.Frame(self.root, bg="#071012", highlightthickness=1, highlightbackground=EDGE)
        bar.grid(row=0, column=0, sticky="ew")
        title = tk.Frame(bar, bg="#071012")
        title.pack(side=tk.LEFT, padx=8, pady=3)
        label(title, "VIRTUAL CNC", ORANGE, 10, "bold", bg="#071012").pack(side=tk.LEFT)
        self.top_subtitle = label(title, " - SolidCraft", WHITE, 10, bg="#071012")
        self.top_subtitle.pack(side=tk.LEFT)
        self.top_offset = label(bar, f"Work Offset: {WORK_OFFSET_NAMES[self.active_offset]}", CYAN, 10,
                                "bold", bg="#071012")
        self.top_link = label(bar, "SolidCraft: OFFLINE", CYAN, 10, "bold", bg="#071012")
        self.top_single = label(bar, "Single Block: Off", "#3ddc54", 10, "bold", bg="#071012")
        self.top_optional = label(bar, "Opt Stop: Off", "#3ddc54", 10, "bold", bg="#071012",
                                  cursor="hand2")
        self.top_optional.bind("<Button-1>", lambda _e: self.toggle_optional_stop())
        self.top_jobs = label(bar, "Jobs: 0", CYAN, 10, "bold", bg="#071012")
        self.top_clock = label(bar, "", WHITE, 10, bg="#071012")
        self.top_clock.pack(side=tk.RIGHT, padx=10)
        for widget in (self.top_jobs, self.top_optional, self.top_single, self.top_link, self.top_offset):
            widget.pack(side=tk.RIGHT, padx=10)
        self.top_labels = (self.top_clock, self.top_jobs, self.top_optional, self.top_single,
                           self.top_link, self.top_offset)

    def _build_tabs(self) -> None:
        bar = tk.Frame(self.root, bg=BG)
        bar.grid(row=1, column=0, sticky="ew", padx=8, pady=8)
        self.tab_buttons: dict[str, tk.Button] = {}
        for column, (key, name) in enumerate(PAGES):
            bar.columnconfigure(column, weight=1, uniform="tabs")
            button = flat_button(bar, f"{key}\n{name}", lambda k=key: self.show_page(k),
                                 font=F(FONT, 9, "bold"), height=2)
            button.grid(row=0, column=column, sticky="ew", padx=4)
            self.tab_buttons[key] = button

    def show_page(self, key: str) -> None:
        if key in ("F2", "F3"):
            mode = "jog" if key == "F3" else "program"
            if mode != self.run_mode or not self.run_blocks["note"].winfo_ismapped():
                self.run_mode = mode
                self._layout_run_page()
        if key == "F6":
            self._refresh_file_list()  # files added, renamed or deleted in Explorer meanwhile
        self.pages[key].tkraise()
        for name, button in self.tab_buttons.items():
            active = name == key
            button.configure(bg=TAB_ACTIVE if active else BTN,
                             highlightbackground=CYAN if active else EDGE)

    def _build_run_page(self, page: tk.Frame) -> None:
        # Every block is a child of the page; _layout_run_page places them for the
        # landscape or portrait screen.
        # Toolpath view and active G codes
        left = panel(page)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        # Small requested size: the view takes whatever room the layout leaves.
        self.view = tk.Canvas(left, bg=VIEW_BG, highlightthickness=0, width=200, height=110)
        self.view.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.view.bind("<Configure>", lambda _e: self._draw_view())
        self.chips = tk.Frame(left, bg=PANEL)
        self.chips.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 6))

        # Status buttons and DRO
        top = tk.Frame(page, bg=BG)
        status_col = tk.Frame(top, bg=BG)
        status_col.grid(row=0, column=0, sticky="ns", padx=(0, 6))
        self.state_button = tk.Label(status_col, bg=BEIGE, fg="#111", font=F(FONT, 9, "bold"),
                                     width=15, height=2, justify=tk.CENTER)
        self.state_button.pack(fill=tk.X, pady=(0, 4))
        self.link_button = tk.Label(status_col, bg=BEIGE, fg="#111", font=F(FONT, 9, "bold"),
                                    width=15, height=2, justify=tk.CENTER)
        self.link_button.pack(fill=tk.X, pady=(0, 4))
        self.estop_button = tk.Button(status_col, text="E-STOP", bg=BEIGE, fg="#111",
                                      activebackground=RED, font=F(FONT, 9, "bold"), relief=tk.FLAT,
                                      height=2, command=self.stop_program, cursor="hand2")
        self.estop_button.pack(fill=tk.X)
        dro = tk.Frame(top, bg=BG)
        dro.grid(row=0, column=1, sticky="ew")
        top.columnconfigure(1, weight=1)
        self.dro_values: list[tk.Label] = []
        self.zero_buttons: list[tk.Canvas] = []
        self.zero_items: list[tuple[tk.Canvas, int, int]] = []
        for index, axis in enumerate(AXES):
            row = panel(dro)
            row.pack(fill=tk.X, pady=(0, 4))
            # Axis letter with ZERO: sets the work zero (G54) of this axis here.
            # Drawn as on the MASSO: large axis letter, small "ZERO" in the corner.
            zero = tk.Canvas(row, width=50, height=40, bg="#102326", highlightthickness=1,
                             highlightbackground=EDGE, cursor="hand2")
            letter = zero.create_text(4, 21, text=axis, anchor="w", fill=CYAN, font=F(FONT, 20, "bold"))
            corner = zero.create_text(48, 37, text="ZERO", anchor="se", fill=WHITE, font=F(FONT, 6))
            self.zero_items.append((zero, letter, corner))
            zero.pack(side=tk.LEFT, padx=(4, 2), pady=3)
            zero.bind("<Button-1>", lambda _e, i=index: self.zero_axis(i))
            self.zero_buttons.append(zero)
            label(row, "mm", "#111", 8, "bold", bg=ORANGE, padx=3).pack(side=tk.RIGHT, padx=6)
            value = label(row, "0.000", WHITE, 19, "bold", anchor="e", width=9, cursor="hand2")
            value.pack(side=tk.RIGHT)
            value.bind("<Button-1>", lambda _e, i=index: self.set_axis_position(i))
            self.dro_values.append(value)

        # Feed and tool
        feed_box = panel(page)
        feed_box.columnconfigure(1, weight=1)
        # A and B (4th / 5th axis) above feed and tool, as on the MASSO; dimmed until
        # the model has these axes.
        rotary = tk.Frame(feed_box, bg=PANEL)
        rotary.grid(row=0, column=0, columnspan=3, sticky="ew", padx=4, pady=(4, 2))
        self.rotary_values: list[tk.Label] = []
        self.rotary_zero_items: list[tuple[tk.Canvas, int, int]] = []
        for index, axis in enumerate(ROTARY_AXES):
            rotary.columnconfigure(index, weight=1, uniform="rotary")
            cell = tk.Frame(rotary, bg=PANEL, highlightthickness=1, highlightbackground=EDGE)
            cell.grid(row=0, column=index, sticky="ew", padx=2)
            zero = tk.Canvas(cell, width=48, height=30, bg="#102326", highlightthickness=1,
                             highlightbackground=EDGE)
            zero.bind("<Button-1>", lambda _e, i=len(AXES) + index: self.zero_axis(i))
            letter = zero.create_text(3, 16, text=axis, anchor="w", fill=MUTED, font=F(FONT, 15, "bold"))
            corner = zero.create_text(46, 28, text="ZERO", anchor="se", fill=MUTED, font=F(FONT, 6))
            self.rotary_zero_items.append((zero, letter, corner))
            zero.pack(side=tk.LEFT, padx=(3, 2), pady=2)
            label(cell, "deg", ORANGE, 8, "bold").pack(side=tk.RIGHT, padx=(2, 4))
            value = label(cell, "0.000", MUTED, 14, "bold", anchor="e")
            value.pack(side=tk.RIGHT, fill=tk.X, expand=True)
            value.bind("<Button-1>", lambda _e, i=len(AXES) + index: self.set_axis_position(i))
            self.rotary_values.append(value)
        label(feed_box, "Feed:", CYAN, 13).grid(row=1, column=0, sticky="w", padx=(8, 4))
        self.feed_label = label(feed_box, "0, 100%", WHITE, 13)
        self.feed_label.grid(row=1, column=1, sticky="w")
        label(feed_box, "mm/min", ORANGE, 12).grid(row=1, column=2, sticky="e", padx=8)
        label(feed_box, "Tool:", WHITE, 13).grid(row=2, column=0, sticky="w", padx=(8, 4), pady=(0, 4))
        self.tool_label = label(feed_box, "?", WHITE, 13)
        self.tool_label.grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, 4))

        # Spindle and machine coordinates
        boxes = tk.Frame(page, bg=BG)
        boxes.columnconfigure((0, 1), weight=1, uniform="boxes")
        spindle_box = panel(boxes)
        spindle_box.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        label(spindle_box, "MAIN SPINDLE", WHITE, 9, "bold", bg="#14292c").pack(fill=tk.X)
        self.spindle_label = label(spindle_box, "", WHITE, 10, justify=tk.LEFT, anchor="w")
        self.spindle_label.pack(fill=tk.X, padx=8, pady=4)
        machine_box = panel(boxes)
        machine_box.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        label(machine_box, "MACHINE", WHITE, 9, "bold", bg="#14292c").pack(fill=tk.X)
        grid = tk.Frame(machine_box, bg=PANEL)
        grid.pack(fill=tk.X, padx=8, pady=4)
        grid.columnconfigure(1, weight=1)
        self.machine_values: list[tk.Label] = []
        for index, axis in enumerate(AXES):
            label(grid, axis, WHITE, 10).grid(row=index, column=0, sticky="w")
            value = label(grid, "0.000", WHITE, 10, anchor="e")
            value.grid(row=index, column=1, sticky="e")
            label(grid, "mm", ORANGE, 9).grid(row=index, column=2, sticky="e", padx=(6, 0))
            self.machine_values.append(value)
        self.rotary_machine_values: list[tk.Label] = []
        self.rotary_machine_letters: list[tk.Label] = []
        for index, axis in enumerate(ROTARY_AXES, start=len(AXES)):
            letter = label(grid, axis, MUTED, 10)
            letter.grid(row=index, column=0, sticky="w")
            self.rotary_machine_letters.append(letter)
            value = label(grid, "0.000", MUTED, 10, anchor="e")
            value.grid(row=index, column=1, sticky="e")
            label(grid, "deg", ORANGE, 9).grid(row=index, column=2, sticky="e", padx=(6, 0))
            self.rotary_machine_values.append(value)

        # Note line
        note = label(page, "", WHITE, 9, textvariable=self.status, anchor="nw", justify=tk.LEFT,
                     wraplength=370, bg="#0f1f21", padx=6, pady=3, height=3)
        note.bind("<Configure>", lambda e: note.configure(wraplength=max(100, e.width - 14)))

        # Gcode / Overrides tabs
        tabs = tk.Frame(page, bg=BG)
        self.gcode_tab = tk.Button(tabs, text="Gcode", bg=CYAN, fg="#0a2a2d", relief=tk.FLAT,
                                   font=F(FONT, 9), command=lambda: self._show_run_tab("gcode"))
        self.gcode_tab.pack(side=tk.LEFT, padx=(0, 2))
        self.override_tab = tk.Button(tabs, text="Overrides", bg=CYAN, fg="#0a2a2d", relief=tk.FLAT,
                                      font=F(FONT, 9), command=lambda: self._show_run_tab("overrides"))
        self.override_tab.pack(side=tk.LEFT)
        for button in (self.gcode_tab, self.override_tab):
            button.configure(width=14, activebackground="#7ff0f8")
        body = panel(page)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.gcode_view = tk.Text(body, height=10, width=30, bg="#050a0b", fg=WHITE, font=F(MONO, 9),
                                  relief=tk.FLAT, wrap=tk.NONE, insertbackground=WHITE,
                                  state=tk.DISABLED, cursor="arrow")
        self.gcode_view.grid(row=0, column=0, sticky="nsew")
        self.gcode_view.tag_configure("current", background="#5a5206")
        self.gcode_view.tag_configure("number", foreground="#5f7a7d")
        self.gcode_view.bind("<Button-1>", self._click_program_line)
        self.override_frame = tk.Frame(body, bg=PANEL)
        self.override_frame.grid(row=0, column=0, sticky="nsew")
        label(self.override_frame, "Feed Override", CYAN, 11).pack(anchor="w", padx=10, pady=(10, 0))
        tk.Scale(self.override_frame, from_=OVERRIDE_MIN_PCT, to=OVERRIDE_MAX_PCT,
                 resolution=OVERRIDE_STEP_PCT, orient=tk.HORIZONTAL,
                 variable=self.override_value, command=self._on_override, bg=PANEL, fg=WHITE,
                 troughcolor="#050a0b", highlightthickness=0, activebackground=CYAN,
                 font=F(FONT, 9), length=300).pack(fill=tk.X, padx=10)
        override_buttons = tk.Frame(self.override_frame, bg=PANEL)
        override_buttons.pack(anchor="w", padx=10, pady=6)
        flat_button(override_buttons, "Reset (100%)", self._reset_override,
                    width=14).pack(side=tk.LEFT)
        for percent in OVERRIDE_PRESETS_PCT:
            flat_button(override_buttons, f"x{percent // 100} ({percent}%)",
                        lambda p=percent: self._set_override(p), width=14).pack(side=tk.LEFT, padx=(6, 0))
        label(self.override_frame, "G01/G02/G03 feeds only; rapids run at the G00 rate.",
              MUTED, 9).pack(anchor="w", padx=10)
        self.mdi_frame = tk.Frame(body, bg=PANEL)
        self.mdi_entry = tk.Entry(self.mdi_frame, bg="#050a0b", fg=WHITE, insertbackground=WHITE,
                                  font=F(MONO, 11), relief=tk.FLAT)
        self.mdi_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4), pady=4)
        self.mdi_entry.bind("<Return>", lambda _e: self.run_mdi())
        self.mdi_entry.bind("<Up>", lambda _e: self._mdi_recall(-1))
        self.mdi_entry.bind("<Down>", lambda _e: self._mdi_recall(1))
        self.mdi_run = flat_button(self.mdi_frame, "Run", self.run_mdi, width=6)
        self.mdi_run.pack(side=tk.RIGHT, padx=4, pady=4)
        self._show_run_tab("gcode")

        # Machine buttons
        buttons = panel(page)
        for column in range(4):
            buttons.columnconfigure(column, weight=1, uniform="buttons")
        spec = [
            [("Spindle\nCCW", lambda: self.set_spindle("CCW")), ("Spindle\nSTOP", lambda: self.set_spindle("STOP")),
             ("Spindle\nCW", lambda: self.set_spindle("CW")), ("Teach\nPosition", self.teach_position)],
            [("Single Block", self.toggle_single_block), ("Coolant\nFlood", self.toggle_coolant),
             ("Go to\nWork Origin", self.go_to_work_origin), ("Jump to\nLine", self.jump_to_line)],
            [("Cycle Start\nCTRL+S", self.cycle_start), ("Feedhold\nEsc", self.feed_hold),
             ("Rewind\nCTRL+R", self.rewind), ("MDI\nCTRL+M", self.toggle_mdi)],
        ]
        self.machine_buttons: dict[str, tk.Button] = {}
        for row_index, row in enumerate(spec):
            for column, (text, command) in enumerate(row):
                button = flat_button(buttons, text, command, height=2)
                if not command:
                    button.configure(state=tk.DISABLED, cursor="arrow")
                button.grid(row=row_index, column=column, sticky="ew", padx=4, pady=4)
                self.machine_buttons[text.replace("\n", " ")] = button
        self.cycle_button = self.machine_buttons["Cycle Start CTRL+S"]
        self.hold_button = self.machine_buttons["Feedhold Esc"]
        self.cycle_button.configure(bg=GREEN, activebackground="#2bbd38")
        self.hold_button.configure(bg=RED, activebackground="#f04848")
        self.run_blocks = {"view": left, "top": top, "feed": feed_box, "boxes": boxes,
                           "note": note, "tabs": tabs, "body": body, "buttons": buttons,
                           "jog": self._build_jog_panel(page)}

    def _lamp_button(self, parent: tk.Misc, text: str, command: Callable[[], Any],
                     **options: Any) -> tuple[tk.Button, tk.Frame]:
        """A button with a small status lamp in its lower right corner."""
        button = flat_button(parent, text, command, **options)
        # A sibling stacked over the button, not a child: on Windows a button repaints
        # its whole area on hover and click and would paint over a child lamp.
        lamp = tk.Frame(parent, width=8, height=8, bg=LAMP_OFF)
        lamp.place(in_=button, relx=1, rely=1, x=-4, y=-4, anchor="se")
        lamp.lift(button)
        lamp.bind("<Button-1>", lambda _e: button.invoke())
        return button, lamp

    def _build_jog_panel(self, page: tk.Frame) -> tk.Frame:
        """F3 JOG & PROBING: step / continuous mode, step size, jog feed, jog buttons."""
        jog = panel(page)
        jog.columnconfigure(0, weight=1)
        modes = tk.Frame(jog, bg=PANEL)
        modes.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 5))
        modes.columnconfigure((0, 1), weight=1, uniform="modes")
        self.mode_buttons: dict[str, tuple[tk.Button, tk.Frame]] = {}
        for column, (mode, text) in enumerate((("step", "STEP MODE"), ("continuous", "CONTINUOUS MODE"))):
            button, lamp = self._lamp_button(modes, text, lambda m=mode: self._set_jog_mode(m),
                                             font=F(FONT, 8, "bold"), height=1)
            button.configure(pady=5, anchor="w", padx=8)
            button.grid(row=0, column=column, sticky="ew", padx=4)
            self.mode_buttons[mode] = (button, lamp)
        sizes = tk.Frame(jog, bg=PANEL)
        sizes.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 6))
        self.step_buttons: dict[float, tuple[tk.Button, tk.Frame]] = {}
        for column, step in enumerate(JOG_STEPS_MM):
            sizes.columnconfigure(column, weight=1, uniform="sizes")
            button, lamp = self._lamp_button(sizes, f"{step:.4f}", lambda v=step: self._set_jog_step(v),
                                             height=1)
            button.configure(pady=4)
            button.grid(row=0, column=column, sticky="ew", padx=4)
            self.step_buttons[step] = (button, lamp)
        speed = tk.Frame(jog, bg=PANEL)
        speed.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 4))
        speed.columnconfigure(1, weight=1)
        self.jog_speed_label = label(speed, "", WHITE, 10, width=12, anchor="w")
        self.jog_speed_label.grid(row=0, column=0, sticky="w")
        tk.Scale(speed, from_=1, to=100, orient=tk.HORIZONTAL, variable=self.jog_speed_value,
                 showvalue=False, command=self._on_jog_speed, bg=PANEL, troughcolor="#050a0b",
                 highlightthickness=0, activebackground=CYAN, sliderlength=22, width=16,
                 ).grid(row=0, column=1, sticky="ew")

        pad = tk.Frame(jog, bg=PANEL)
        pad.grid(row=3, column=0, pady=(0, 4))
        self.jog_buttons: list[tk.Button] = []
        layout = (  # (text, axis, direction, row, column)
            ("Y+", 1, 1, 0, 1), ("X-", 0, -1, 1, 0), ("X+", 0, 1, 1, 2), ("Y-", 1, -1, 2, 1),
            ("Z+", 2, 1, 0, 4), ("Z-", 2, -1, 2, 4),
        )
        for text, axis, direction, row, column in layout:
            button = flat_button(pad, text, None, font=F(FONT, 10), width=4, height=1)
            button.configure(pady=6)
            button.grid(row=row, column=column, padx=4, pady=3)
            button.bind("<ButtonPress-1>", lambda _e, a=axis, d=direction: self._jog_pressed(a, d))
            button.bind("<ButtonRelease-1>", lambda _e: self.jog_release.set())
            self.jog_buttons.append(button)
        pad.columnconfigure(3, minsize=24)
        # A and B jog buttons below X/Y and Z, as on the MASSO: greyed out when the
        # model has no 4th / 5th axis. Steps and speed are in degrees there.
        self.rotary_jog_buttons: list[tuple[tk.Button, int]] = []
        for text, axis, direction, column in (("A-", 3, -1, 0), ("A+", 3, 1, 2),
                                              ("B-", 4, -1, 4), ("B+", 4, 1, 5)):
            button = flat_button(pad, text, None, font=F(FONT, 10), width=4, height=1,
                                 state=tk.DISABLED)
            button.configure(pady=6)
            button.grid(row=3, column=column, padx=4, pady=(6, 3))
            button.bind("<ButtonPress-1>", lambda _e, a=axis, d=direction: self._jog_pressed(a, d))
            button.bind("<ButtonRelease-1>", lambda _e: self.jog_release.set())
            self.rotary_jog_buttons.append((button, axis))
        probe = tk.Canvas(pad, width=40, height=40, bg=BTN, highlightthickness=1,
                          highlightbackground=EDGE, cursor="hand2")
        probe.create_rectangle(16, 6, 22, 24, fill=WHITE, outline="")
        probe.create_rectangle(10, 6, 28, 10, fill=WHITE, outline="")
        probe.create_oval(14, 23, 22, 31, fill="#e8403a", outline="")
        probe.create_rectangle(24, 26, 36, 36, fill=WHITE, outline="")
        probe.grid(row=1, column=5, padx=(8, 0))
        probe.bind("<Button-1>", lambda _e: self.probe())
        self.probe_icon = probe
        # landscape: Teach under the probe icon (no room below HOME there); side: below
        # Go to Work Origin (see _layout_run_page)
        self.jog_teach_small = flat_button(pad, "Teach", self.teach_position, font=F(FONT, 10),
                                           width=5, height=1)
        self.jog_teach_small.configure(pady=6)

        actions = tk.Frame(jog, bg=PANEL)
        actions.grid(row=4, column=0, sticky="ew", padx=8, pady=(0, 8))
        actions.columnconfigure((0, 1), weight=1, uniform="actions")
        self.home_button = flat_button(actions, "HOME (hold 3 s)", None,
                                       font=F(FONT, 9, "bold"), height=1)
        self.home_button.configure(pady=5)
        self.home_button.grid(row=0, column=0, sticky="ew", padx=6)
        self.home_button.bind("<ButtonPress-1>", lambda _e: self._home_pressed())
        self.home_button.bind("<ButtonRelease-1>", lambda _e: self._home_released())
        self.origin_button = flat_button(actions, "Go to Work Origin", self.go_to_work_origin,
                                         font=F(FONT, 9, "bold"), height=1)
        self.origin_button.configure(pady=5)
        self.origin_button.grid(row=0, column=1, sticky="ew", padx=6)
        # Teach Position as on F2 (bottom right): jog, Teach, jog, Teach...
        self.jog_teach_button = flat_button(actions, "Teach Position", self.teach_position,
                                            font=F(FONT, 9, "bold"), height=1)
        self.jog_teach_button.configure(pady=5)
        self.jog_teach_button.grid(row=1, column=1, sticky="ew", padx=6, pady=(8, 0))
        self.jog_teach_small.grid(row=2, column=5, padx=(8, 0), pady=3)
        self._set_jog_mode(self.jog_mode)
        self._set_jog_step(self.jog_step)
        self._on_jog_speed(str(self.jog_speed_pct))
        return jog

    def _layout_run_page(self) -> None:
        """Place the F2/F3 blocks like the MASSO G3 screen: status and DRO at the top,
        the toolpath view left below, and on the right spindle / machine, the note and
        the program panel (F2: G code, buttons) or the jog panel (F3). Feed and tool
        (with A and B) sit right of the DRO. The side panel has the same arrangement
        in two equal columns, with a narrower DRO (see _apply_density)."""
        page = self.pages["F2"]
        blocks = self.run_blocks
        side = self.orientation == "side"
        (self.jog_teach_small if side else self.jog_teach_button).grid_remove()
        (self.jog_teach_button if side else self.jog_teach_small).grid()
        for block in blocks.values():
            block.grid_forget()
        for index in range(9):
            page.rowconfigure(index, weight=0)
        for index in range(2):
            page.columnconfigure(index, weight=0, uniform="")
        lower = ("tabs", "body", "buttons") if self.run_mode == "program" else ("jog",)
        stretch = "body" if self.run_mode == "program" else "jog"
        space = 4 if self.orientation == "side" else 6
        gutter = 4 if self.orientation == "side" else 8
        if self.orientation == "side":
            page.columnconfigure(0, weight=1, uniform="run")
            page.columnconfigure(1, weight=1, uniform="run")
        else:
            page.columnconfigure(0, weight=1)
        blocks["top"].grid(row=0, column=0, sticky="nsew", padx=(0, gutter), pady=(0, space))
        blocks["feed"].grid(row=0, column=1, sticky="nsew", pady=(0, space))
        rows = ("boxes", "note") + lower
        blocks["view"].grid(row=1, column=0, rowspan=len(rows), sticky="nsew", padx=(0, gutter))
        page.rowconfigure(1 + rows.index(stretch), weight=1)
        for row, name in enumerate(rows, start=1):
            gap = (space, 0) if name == "buttons" else ((0, 0) if name == "tabs" else (0, space))
            blocks[name].grid(row=row, column=1, sticky="nsew", pady=gap)

    def apply_orientation(self, orientation: str, save: bool = True) -> None:
        """Switch between the landscape screen (1024 x 768, like the MASSO G3) and the
        side panel: a narrow window over the full screen height, next to the
        SolidCraft window. Both open in the top left corner of the screen."""
        self.orientation = orientation
        self._apply_density(orientation == "side")
        self._layout_run_page()
        self._layout_files_page()
        self._layout_tools_page()
        if orientation == "side":
            self.root.geometry(f"{SIDE_PANEL_WIDTH}x{SIDE_PANEL_HEIGHT}+0+0")
        else:
            self.root.geometry(f"{LANDSCAPE_WIDTH}x{LANDSCAPE_HEIGHT}+0+0")
        if hasattr(self, "spindle_label"):
            self._show_machine_state()
        for name, button in self.orientation_buttons.items():
            active = name == orientation
            button.configure(bg=TAB_ACTIVE if active else BTN,
                             highlightbackground=CYAN if active else EDGE)
        if save:
            try:
                save_orientation(APP_CONFIG, orientation)
            except (OSError, ValueError) as exc:
                self.status.set(f"Screen switched; not saved in {APP_CONFIG.name}: {exc}")

    def _build_setup_page(self, page: tk.Frame) -> None:
        self.setup_cells: list[tk.Label] = []
        self.wrapping_labels: list[tk.Label] = []
        box = panel(page)
        box.pack(fill=tk.BOTH, expand=True)
        label(box, "Setup", WHITE, 16, "bold").pack(anchor="w", padx=16, pady=(16, 8))
        self.start_button = flat_button(box, "Start / Connect SolidCraft (Remote Mode)",
                                        self.start_solidcraft, font=F(FONT, 11, "bold"),
                                        width=40, height=2)
        self.start_button.pack(anchor="w", padx=16, pady=(0, 16))
        screen = tk.Frame(box, bg=PANEL)
        screen.pack(anchor="w", padx=16, pady=(0, 16))
        label(screen, "Screen", CYAN, 10).pack(side=tk.LEFT, padx=(0, 16))
        self.orientation_buttons: dict[str, tk.Button] = {}
        for name, text in (("side", "Side panel"), ("landscape", "Landscape 1024 x 768")):
            button = flat_button(screen, text, lambda n=name: self.apply_orientation(n), width=22, height=2)
            button.pack(side=tk.LEFT, padx=(0, 8))
            self.orientation_buttons[name] = button
        machine = tk.Frame(box, bg=PANEL)
        machine.pack(anchor="w", padx=16, pady=(0, 16))
        label(machine, "Machine", CYAN, 10).pack(side=tk.LEFT, padx=(0, 16))
        self.machine_choice_buttons: dict[tuple[str, str], tk.Button] = {}
        # every nc_machines\<machine>\cnc_settings_<config>.ini of the work folder
        choices = machine_choices(MACHINES_DIR)
        if (MACHINE, CONFIG) not in choices:
            choices.append((MACHINE, CONFIG))
        for name in choices:
            button = flat_button(machine, choice_text(*name), lambda n=name: self.choose_machine(*n),
                                 width=22, height=2)
            button.pack(side=tk.LEFT, padx=(0, 8))
            active = name == (MACHINE, CONFIG)
            button.configure(bg=TAB_ACTIVE if active else BTN,
                             highlightbackground=CYAN if active else EDGE)
            self.machine_choice_buttons[name] = button
        folder = tk.Frame(box, bg=PANEL)
        folder.pack(fill=tk.X, padx=16, pady=(0, 16))
        folder.columnconfigure(1, weight=1)
        label(folder, "Work folder", CYAN, 10).grid(row=0, column=0, sticky="w", padx=(0, 16))
        label(folder, str(DATA_DIR), WHITE, 10, anchor="w").grid(row=0, column=1, sticky="w")
        actions = tk.Frame(folder, bg=PANEL)
        actions.grid(row=1, column=1, sticky="w", pady=(6, 0))
        self.open_folder_button = flat_button(actions, "Open", self.open_work_folder, width=8)
        self.open_folder_button.pack(side=tk.LEFT, padx=(0, 8))
        self.restore_button = flat_button(actions, "Restore defaults...", self.open_restore_dialog,
                                          width=18)
        self.restore_button.pack(side=tk.LEFT, padx=(0, 8))
        self.reset_button = flat_button(actions, "Reset all to defaults...", self.reset_all_defaults,
                                        width=22)
        self.reset_button.pack(side=tk.LEFT)
        hint = label(folder, "Your settings, models, NC programs and tool files; every version uses "
                             "this folder. Open shows it in Explorer. Restore puts chosen files back "
                             "as shipped, Reset all every file; your versions go to backup\\ first, "
                             "your own extra files stay.", MUTED, 9, wraplength=900, justify=tk.LEFT)
        hint.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.wrapping_labels.append(hint)
        rows = [
            ("Version", f"{__version__}, released {RELEASE_DATE}"),
            ("Model", f"{self.design_file}  ([machine] model in the settings file)"),
            ("SolidCraft", self._solidcraft_text()),
            ("Settings file", str(SETTINGS_FILE)),
            ("G00 rapid", f"{self.settings.rapid_feed:g} mm/min"),
            ("G01 default feed", f"{self.settings.default_feed:g} mm/min (until the program sets F)"),
            ("Work offsets G54 .. G59", "set with the X/Y/Z ZERO buttons, probing or G10 L2; "
                                        "saved in the settings file"),
            ("Home / tool change", "  ".join(f"{a}{h:+g}" for a, h in zip(AXES, self._home())) + " mm"),
            ("Travel", ""),
            ("Tool files", f"{TOOLS_DIR}  ({len(self.tool_data)} tools)"),
            ("Defaults", self._defaults_text()),
            ("App folder", f"{HOME_DIR}  (program and defaults; may be replaced by updates)"),
        ]
        table = tk.Frame(box, bg=PANEL)
        table.pack(anchor="w", padx=16)
        for index, (name, value) in enumerate(rows):
            label(table, name, CYAN, 10).grid(row=index, column=0, sticky="nw", padx=(0, 16), pady=2)
            cell = label(table, value, WHITE, 10, anchor="w", justify=tk.LEFT)
            cell.grid(row=index, column=1, sticky="w")
            self.setup_cells.append(cell)
            if name == "Travel":
                self.travel_label = cell
        self._show_travel(from_model=False)
        keys = label(box, "The settings file is read at start. Keys: F1-F6 screens, Ctrl+S Cycle Start "
                          "(Save while typing in the editor), Esc Feedhold, Ctrl+R Rewind, Ctrl+M MDI.",
                     MUTED, 9, wraplength=900, justify=tk.LEFT)
        keys.pack(anchor="w", padx=16, pady=16)
        self.wrapping_labels.append(keys)

    # --- Machine and work folder (F1) -------------------------------------------

    def _can_restart(self) -> bool:
        if self.running or self.jogging or self.connecting or self.building_tool or self.measuring_tool:
            self.status.set("Wait until the machine has stopped.")
            return False
        return self._confirm_discard_changes()

    def _restart(self, why: str) -> None:
        """Start the control again (it reads the folders and settings at start) and close
        this one. The new one connects to the running SolidCraft by itself."""
        command, env = restart_command()
        log.info("restart: %s", why)
        try:
            subprocess.Popen(command, cwd=os.getcwd(), close_fds=True, env=env)
        except OSError as exc:
            self.status.set(f"Saved, but the control could not restart ({exc}): start it again.")
            return
        self.stop_event.set()
        self.jog_abort.set()
        self.root.destroy()

    def choose_machine(self, machine: str, config: str) -> None:
        """F1 Machine: a machine of nc_machines and its configuration (3 axis / 5 axis).
        Each has its own settings file there, which names its model."""
        if (machine, config) == (MACHINE, CONFIG) or not self._can_restart():
            return
        path = settings_file(MACHINES_DIR, machine, config)
        try:
            model = load_settings(path, limits=None, default_model=default_model(machine, config)).model
        except ValueError:
            model = default_model(machine, config)
        name = choice_text(machine, config).replace("\n", " ")
        if not messagebox.askokcancel(
                "Machine", f"Switch to {name}?\n\nThe control restarts with {path} and opens "
                f"its model {model} in SolidCraft.", parent=self.root):
            return
        try:
            save_machine(APP_CONFIG, machine, config)
        except (OSError, ValueError) as exc:
            self.status.set(f"Machine not switched: cannot write {APP_CONFIG}: {exc}")
            return
        self._restart(f"machine {machine} {config}")

    def open_work_folder(self) -> None:
        """F1 Open: show the work folder in Windows Explorer."""
        try:
            os.startfile(DATA_DIR)  # type: ignore[attr-defined]  # Windows only
        except (AttributeError, OSError) as exc:
            self.status.set(f"Cannot open {DATA_DIR}: {exc}")

    def _restore(self, sources: dict[str, Path], names: list[str], parent: tk.Misc) -> None:
        """Restore names after the user confirmed: back up, copy, restart."""
        if not self._can_restart():
            return
        stamp = time.strftime("%Y-%m-%d_%H%M%S")
        restored, backup, errors = restore_defaults(DATA_DIR, sources, names, stamp)
        log.info("restored defaults %s (backup %s); errors: %s", restored, backup, errors)
        if errors:
            messagebox.showerror("Restore defaults", f"Restored: {len(restored)} file(s).\n"
                                 "Not restored:\n" + "\n".join(errors), parent=parent)
        if not restored:
            return
        messagebox.showinfo("Restore defaults", f"Restored {len(restored)} file(s). Your versions "
                            f"are in\n{backup}\n\nThe control restarts now.", parent=parent)
        if isinstance(parent, tk.Toplevel):
            parent.destroy()
        self._restart(f"restored {len(restored)} default file(s)")

    def reset_all_defaults(self) -> None:
        """F1 Reset all: every default file back as shipped, after a warning."""
        if self.running or self.jogging:
            return
        sources = default_sources(DEFAULTS_DIR)
        try:
            differing = differing_defaults(DATA_DIR, sources)
        except OSError as exc:
            self.status.set(f"Cannot compare with the defaults: {exc}")
            return
        locked = [name for name, _ in differing
                  if name.lower().endswith(".sc") and lock_file(DATA_DIR / name).exists()]
        names = [name for name, _ in differing if name not in locked]
        if not names:
            text = "All files of the work folder are the same as the defaults."
            if locked:
                text = f"Only models open in SolidCraft differ: {', '.join(locked)}. Close them there first."
            messagebox.showinfo("Reset all to defaults", text, parent=self.root)
            return
        listing = "\n".join(f"  {name}" for name in names[:15])
        if len(names) > 15:
            listing += f"\n  ... and {len(names) - 15} more"
        skipped = (f"\n\nNot reset (open in SolidCraft, close them first): {', '.join(locked)}"
                   if locked else "")
        if not messagebox.askyesno(
                "Reset all to defaults - are you sure?",
                f"Put ALL {len(names)} changed or missing default file(s) back as shipped?\n\n"
                f"{listing}{skipped}\n\nYour G54, home and tool data in them are no longer used. "
                f"Your versions are moved to {DATA_DIR / 'backup'} first; your own extra files "
                "(e.g. your own NC programs) stay. The control restarts afterwards.",
                icon=messagebox.WARNING, default=messagebox.NO, parent=self.root):
            return
        self._restore(sources, names, self.root)

    def open_restore_dialog(self) -> None:
        """F1 Restore defaults: choose files of the work folder to put back as shipped.
        Nothing happens before the user has ticked files and confirmed a warning."""
        if self.running or self.jogging:
            return
        sources = default_sources(DEFAULTS_DIR)
        if not sources:
            self.status.set(f"No default files: {DEFAULTS_DIR} is missing.")
            return
        self.status.set("Comparing your files with the defaults...")
        self.root.update_idletasks()
        try:
            differing = differing_defaults(DATA_DIR, sources)
        except OSError as exc:
            self.status.set(f"Cannot compare with the defaults: {exc}")
            return
        self.status.set("")
        if not differing:
            messagebox.showinfo("Restore defaults", "All files of the work folder are the same as "
                                "the defaults. Nothing to restore.", parent=self.root)
            return
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Restore defaults")
        win.transient(self.root)
        win.resizable(False, False)
        win.grab_set()
        label(win, "RESTORE DEFAULT FILES", CYAN, 11, "bold").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 2))
        label(win, f"These files in {DATA_DIR} differ from the defaults of this version or are "
                   "missing. Tick the ones to put back as shipped. Your version of each is moved to "
                   "backup\\<date time>\\ in the work folder first, so nothing is lost.",
              MUTED, 9, justify=tk.LEFT, wraplength=520).grid(
            row=1, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 6))
        rows = tk.Frame(win, bg=PANEL)
        rows.grid(row=2, column=0, columnspan=3, sticky="w", padx=12)
        choices: dict[str, tk.BooleanVar] = {}
        notes = {"cnc_settings_3axis.ini": "your 3-axis G54, home, feeds",
                 "cnc_settings_5axis.ini": "your 5-axis G54, home, feeds"}
        notes = {name: notes[name.rsplit("/", 1)[-1]] for name, _ in differing
                 if name.rsplit("/", 1)[-1] in notes}
        for index, (name, state) in enumerate(differing):
            locked = name.lower().endswith(".sc") and lock_file(DATA_DIR / name).exists()
            note = notes.get(name, "")
            if locked:
                note = "open in SolidCraft: close it there first"
            text = f"{name}  ({state}{', ' + note if note else ''})"
            variable = tk.BooleanVar(value=False)
            box = tk.Checkbutton(rows, text=text, variable=variable, bg=PANEL, fg=WHITE,
                                 selectcolor="#050a0b", activebackground=PANEL,
                                 activeforeground=WHITE, font=F(FONT, 9), anchor="w",
                                 state=tk.DISABLED if locked else tk.NORMAL)
            box.grid(row=index, column=0, sticky="w")
            if not locked:
                choices[name] = variable

        def select_all() -> None:
            on = not all(v.get() for v in choices.values())
            for variable in choices.values():
                variable.set(on)

        def restore() -> None:
            names = [name for name, variable in choices.items() if variable.get()]
            if not names:
                messagebox.showinfo("Restore defaults", "Tick the files to restore first.", parent=win)
                return
            listing = "\n".join(f"  {name}" for name in names[:15])
            if len(names) > 15:
                listing += f"\n  ... and {len(names) - 15} more"
            if not messagebox.askyesno(
                    "Restore defaults - are you sure?",
                    f"Replace {len(names)} file(s) in the work folder with the defaults?\n\n{listing}\n\n"
                    "Your versions are moved to the backup folder. Changes you made in them "
                    "(e.g. G54 or tool data) are no longer used. The control restarts afterwards.",
                    icon=messagebox.WARNING, default=messagebox.NO, parent=win):
                return
            self._restore(sources, names, win)

        buttons = tk.Frame(win, bg=PANEL)
        buttons.grid(row=3, column=0, columnspan=3, sticky="ew", padx=12, pady=10)
        flat_button(buttons, "Select all / none", select_all, width=16).pack(side=tk.LEFT)
        flat_button(buttons, "Close", win.destroy, width=10).pack(side=tk.RIGHT)
        restore_button = flat_button(buttons, "Restore ticked files...", restore, width=20)
        restore_button.configure(bg="#5a1f1f", activebackground=RED)
        restore_button.pack(side=tk.RIGHT, padx=8)

    def _build_tools_page(self, page: tk.Frame) -> None:
        """F4 TOOLS & OFFSETS like the MASSO: the tool table above, the work offsets
        G54 .. G59 and Home below."""
        box = panel(page)
        box.pack(fill=tk.BOTH, expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=3)
        box.rowconfigure(4, weight=2)
        self.current_tool_label = label(box, "Current tool in use: none", WHITE, 10, "bold")
        self.current_tool_label.grid(row=0, column=0, sticky="w", padx=16, pady=(10, 4))
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Cnc.Treeview", background="#050a0b", fieldbackground="#050a0b",
                        foreground=WHITE, rowheight=24, font=F(FONT, 10), borderwidth=0)
        style.configure("Cnc.Treeview.Heading", background="#14292c", foreground=CYAN,
                        font=F(FONT, 9, "bold"), relief="flat")
        style.map("Cnc.Treeview", background=[("selected", TAB_ACTIVE)])
        style.configure("Vertical.TScrollbar", background=BTN, troughcolor=PANEL, arrowcolor=WHITE)

        def table(row: int, columns: tuple[str, ...], heads: tuple[str, ...], widths: tuple[int, ...],
                  stretch: tuple[str, ...], height: int, left: tuple[str, ...]) -> ttk.Treeview:
            frame = tk.Frame(box, bg=PANEL)
            frame.grid(row=row, column=0, sticky="nsew", padx=16)
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            tree = ttk.Treeview(frame, columns=columns, show="headings", style="Cnc.Treeview",
                                height=height, selectmode="browse")
            for column, head, width in zip(columns, heads, widths):
                tree.heading(column, text=head)
                tree.column(column, width=width, anchor="w" if column in left else "e",
                            stretch=column in stretch)
            tree.tag_configure("cad", foreground=CUT)
            tree.tag_configure("loaded", foreground="#111", background=CUT)
            tree.grid(row=0, column=0, sticky="nsew")
            scroll = ttk.Scrollbar(frame, command=tree.yview)
            scroll.grid(row=0, column=1, sticky="ns")
            tree.configure(yscrollcommand=scroll.set)
            return tree

        self.tool_tree = table(
            1, ("tool", "cad", "name", "dia", "measured", "length", "free", "teeth", "rpm", "feed",
                "feedz"),
            ("Tool", "In CAD", "Name", "Ø mm", "Measured", "Length", "Stick-out", "Teeth", "rpm", "Feed",
             "Feed Z"),
            (50, 55, 180, 50, 75, 60, 70, 50, 60, 55, 60), ("name",), 8, ("name",))
        self.tool_tree.bind("<Double-1>", lambda _e: self.load_selected_tool())
        actions = tk.Frame(box, bg=PANEL)
        actions.grid(row=2, column=0, sticky="w", padx=16, pady=(6, 2))
        self.load_tool_button = flat_button(actions, "Load selected tool (M6)", self.load_selected_tool,
                                            font=F(FONT, 9, "bold"), width=24)
        self.load_tool_button.pack(side=tk.LEFT, ipady=3)
        self.create_tool_button = flat_button(actions, "Create selected tool in CAD",
                                              self.create_selected_tool, font=F(FONT, 9, "bold"), width=24)
        self.create_tool_button.pack(side=tk.LEFT, padx=(8, 0), ipady=3)
        self.tool_zero_button = flat_button(actions, "Auto Tool Zero", self.auto_tool_zero,
                                            font=F(FONT, 9, "bold"), width=16)
        self.tool_zero_button.pack(side=tk.LEFT, padx=(8, 0), ipady=3)
        legend = label(box, "Yellow: tool exists in the CAD model. Highlighted: in the spindle. "
                            f"Sizes and cutting data come from the files in {TOOLS_DIR.name}\\. "
                            "Create: writes nc_tools\\T<n>.sc (holder and cutter from the tool file) unless it "
                            "exists, and links it into the model like the other tools. Auto Tool "
                            "Zero: loads the selected tool and measures its length on the tool "
                            "setter (Measured: spindle nose to tip, mm).",
                       MUTED, 8, justify=tk.LEFT, wraplength=900)
        legend.grid(row=3, column=0, sticky="w", padx=16, pady=(0, 8))
        self.wrapping_labels.append(legend)

        self.offset_tree = table(
            4, ("offset", "name", "x", "y", "z", "a", "b"),
            ("Work Offset", "Work Offset Name", "X", "Y", "Z", "A", "B"),
            (90, 160, 90, 90, 90, 80, 80), ("name", "x", "y", "z", "a", "b"), 7, ("offset", "name"))
        self.offset_tree.bind("<Double-1>", self._edit_offset_cell)
        offset_actions = tk.Frame(box, bg=PANEL)
        offset_actions.grid(row=5, column=0, sticky="w", padx=16, pady=(6, 2))
        self.activate_offset_button = flat_button(offset_actions, "Make selected active",
                                                  self.activate_selected_offset, font=F(FONT, 9, "bold"),
                                                  width=24)
        self.activate_offset_button.pack(side=tk.LEFT, ipady=3)
        self.offset_here_button = flat_button(offset_actions, "Set selected X Y Z to here",
                                              self.set_selected_offset_here, font=F(FONT, 9, "bold"),
                                              width=24)
        self.offset_here_button.pack(side=tk.LEFT, padx=(8, 0), ipady=3)
        offsets_legend = label(box, "Machine positions of the work zero (mm, A/B in degrees). Highlighted: "
                                    "the active work offset. Double-click a value or a name to change it "
                                    "(Enter saves, Esc cancels). Home: the machine position the Home "
                                    "button and G28 go to. Parking: where G30 goes. G10 in a program "
                                    "changes an offset until the next start only (as on the MASSO).", MUTED, 8, justify=tk.LEFT, wraplength=900)
        offsets_legend.grid(row=6, column=0, sticky="w", padx=16, pady=(0, 10))
        self.wrapping_labels.append(offsets_legend)

    def _refresh_offset_table(self) -> None:
        """The work offsets G54 .. G59 and Home on F4."""
        tree = self.offset_tree
        selected = tree.selection()
        tree.delete(*tree.get_children())
        for index, name in enumerate(WORK_OFFSET_NAMES):
            offset = tuple(self.work_offsets[index]) + (0.0,) * (5 - len(self.work_offsets[index]))
            tree.insert("", tk.END, iid=str(index), values=(name, self.offset_names[index],
                                                            *(f"{v:.4f}" for v in offset[:5])),
                        tags=("loaded",) if index == self.active_offset else ())
        home = (self.settings.home_x, self.settings.home_y, self.settings.home_z)
        tree.insert("", tk.END, iid="home", values=("Home", "", *(f"{v:.4f}" for v in home), "", ""))
        tree.insert("", tk.END, iid="parking", values=("Parking (G30)", "",
                                                       *(f"{v:.4f}" for v in self._parking()[:3]), "", ""))
        for item in selected:
            if tree.exists(item):
                tree.selection_add(item)
        columns = ["offset"] + ([] if self.orientation == "side" else ["name"]) + ["x", "y", "z"]
        columns += [key for axis, key in ((3, "a"), (4, "b")) if self._has_axis(axis)]
        tree.configure(displaycolumns=columns)

    def _edit_offset_cell(self, event: tk.Event) -> None:
        """Double-click on F4's work offset table: edit the value or name in place."""
        tree = self.offset_tree
        row, column = tree.identify_row(event.y), tree.identify_column(event.x)
        if not row or not column.startswith("#"):
            return
        shown = tree["displaycolumns"]
        if shown in ("#all", ("#all",)):
            shown = tree["columns"]
        key = shown[int(column[1:]) - 1]
        if key == "offset" or (row in ("home", "parking") and key not in ("x", "y", "z")):
            return
        if self.running or self.jogging:
            self.status.set("Wait until the machine has stopped.")
            return
        bbox = tree.bbox(row, column)
        if not bbox:
            return
        x, y, width, height = bbox
        entry = tk.Entry(tree, font=F(MONO, 10), bg="#050a0b", fg=WHITE, insertbackground=WHITE,
                         relief=tk.FLAT, highlightthickness=1, highlightcolor=CYAN,
                         justify=tk.LEFT if key == "name" else tk.RIGHT)
        entry.insert(0, tree.set(row, key))
        entry.select_range(0, tk.END)
        entry.place(x=x, y=y, width=width, height=height)
        entry.focus_set()
        done = []

        def finish(save: bool) -> None:
            if done:
                return
            done.append(True)
            text = entry.get()
            entry.destroy()
            if save:
                self._set_offset_cell(row, key, text)

        entry.bind("<Return>", lambda _e: finish(True))
        entry.bind("<KP_Enter>", lambda _e: finish(True))
        entry.bind("<Escape>", lambda _e: finish(False))
        entry.bind("<FocusOut>", lambda _e: finish(False))

    def _set_offset_cell(self, row: str, key: str, text: str) -> None:
        """Save an edited cell of the work offset table (Tk thread)."""
        if key == "name":
            index = int(row)
            try:
                save_offset_name(SETTINGS_FILE, index, text)
            except (OSError, ValueError) as exc:
                self.status.set(f"Name not saved: {exc}")
                return
            self.offset_names[index] = " ".join(text.split())
            self._refresh_offset_table()
            return
        try:
            value = float(text.replace(",", "."))
        except ValueError:
            self.status.set(f"{key.upper()} must be a number.")
            return
        axis = "xyzab".index(key)
        if row == "home":
            self._set_home(axis, value)
            return
        if row == "parking":
            self._set_parking(axis, value)
            return
        index = int(row)
        values = list(self.work_offsets[index]) + [0.0] * (5 - len(self.work_offsets[index]))
        values[axis] = round(value, 4)
        self._apply_work_offset(tuple(values), index)
        self.status.set(f"{WORK_OFFSET_NAMES[index]} {ALL_AXES[axis]} set to machine "
                        f"{value:+.4f} {axis_unit(axis)}.")

    def _set_home(self, axis: int, value: float) -> None:
        low, high = self.axis_limits[axis]
        if not low <= value <= high:
            self.status.set(f"Home {AXES[axis]} must be within the travel {low:g} to {high:g} mm.")
            return
        home = [self.settings.home_x, self.settings.home_y, self.settings.home_z]
        home[axis] = round(value, 4)
        try:
            save_home(SETTINGS_FILE, (home[0], home[1], home[2]))
        except OSError as exc:
            self.status.set(f"Home not saved in {SETTINGS_FILE.name}: {exc}")
            return
        self.settings = replace_fields(self.settings, home_x=home[0], home_y=home[1], home_z=home[2])
        self._refresh_offset_table()
        self.status.set(f"Home {AXES[axis]} set to machine {home[axis]:+.4f} mm.")

    def _parking(self) -> tuple[float, ...]:
        """G30 parking position (machine X Y Z, A B at 0); the home position until set on F4."""
        return (*(self.parking or self._home()[:3]), 0.0, 0.0)

    def _set_parking(self, axis: int, value: float) -> None:
        low, high = self.axis_limits[axis]
        if not low <= value <= high:
            self.status.set(f"Parking {AXES[axis]} must be within the travel {low:g} to {high:g} mm.")
            return
        parking = list(self._parking()[:3])
        parking[axis] = round(value, 4)
        try:
            save_parking(SETTINGS_FILE, (parking[0], parking[1], parking[2]))
        except OSError as exc:
            self.status.set(f"Parking position not saved in {SETTINGS_FILE.name}: {exc}")
            return
        self.parking = (parking[0], parking[1], parking[2])
        self._refresh_offset_table()
        self.status.set(f"Parking {AXES[axis]} set to machine {parking[axis]:+.4f} mm.")

    def _selected_offset_row(self) -> str | None:
        selection = self.offset_tree.selection()
        if not selection:
            self.status.set("Select a work offset in the table first.")
            return None
        return selection[0]

    def activate_selected_offset(self) -> None:
        row = self._selected_offset_row()
        if row is None:
            return
        if row in ("home", "parking"):
            self.status.set("Home and Parking are not work offsets: select G54 .. G59 or G54.1 P1 .. P100.")
            return
        self.select_work_offset(int(row))

    def set_selected_offset_here(self) -> None:
        """The selected work offset (or Home) gets the current machine X, Y, Z."""
        row = self._selected_offset_row()
        if row is None:
            return
        if self.client is None or self.running or self.jogging:
            self.status.set("Connect SolidCraft and wait until the machine has stopped.")
            return
        if row in ("home", "parking"):
            for axis in range(len(AXES)):
                (self._set_home if row == "home" else self._set_parking)(axis, self.position[axis])
            self.status.set(f"{row.capitalize()} set to machine {format_position(tuple(self.position[:3]))}.")
            return
        index = int(row)
        values = list(self.work_offsets[index])
        values[:3] = [round(v, 4) for v in self.position[:3]]
        self._apply_work_offset(tuple(values), index)
        self.status.set(f"{WORK_OFFSET_NAMES[index]} X Y Z set to here: machine "
                        f"{format_position(tuple(values[:3]))}.")

    def _build_conversational_page(self, page: tk.Frame) -> None:
        box = panel(page)
        box.pack(fill=tk.BOTH, expand=True)
        label(box, "Conversational", WHITE, 16, "bold").pack(anchor="w", padx=16, pady=(16, 4))
        label(box, "Not available in the simulator. Write the program on F6 LOAD FILE or "
                   "run single blocks with MDI on F2.", MUTED, 10).pack(anchor="w", padx=16)

    def _build_files_page(self, page: tk.Frame) -> None:
        left = panel(page)
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        label(left, "NC files", CYAN, 11, "bold").grid(row=0, column=0, sticky="w", padx=8, pady=(8, 4))
        self.file_list = tk.Listbox(left, width=34, bg="#050a0b", fg=WHITE, font=F(FONT, 10),
                                    selectbackground=TAB_ACTIVE, relief=tk.FLAT, highlightthickness=0,
                                    activestyle="none")
        self.file_list.grid(row=1, column=0, sticky="nsew", padx=8)
        self.file_list.bind("<Double-1>", lambda _e: self.load_selected_file())
        list_buttons = tk.Frame(left, bg=PANEL)
        list_buttons.grid(row=2, column=0, sticky="ew", padx=8, pady=8)
        self.load_button = flat_button(list_buttons, "Load", self.load_selected_file, width=8, height=2)
        self.load_button.pack(side=tk.LEFT, padx=(0, 4))
        self.browse_button = flat_button(list_buttons, "Browse...", self.open_nc_file, width=9, height=2)
        self.browse_button.pack(side=tk.LEFT, padx=4)
        self.refresh_button = flat_button(list_buttons, "Refresh", self._refresh_file_list, width=8, height=2)
        self.refresh_button.pack(side=tk.LEFT, padx=4)
        self.file_paths: list[Path] = []
        self._refresh_file_list()

        right = panel(page)
        self.files_blocks = (left, right)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(1, weight=1)
        bar = tk.Frame(right, bg=PANEL)
        bar.grid(row=0, column=0, columnspan=3, sticky="ew", padx=8, pady=8)
        self.new_button = flat_button(bar, "New", self.new_nc_file, width=8)
        self.new_button.pack(side=tk.LEFT, padx=(0, 4))
        self.save_button = flat_button(bar, "Save", self.save_nc_file, width=8)
        self.save_button.pack(side=tk.LEFT, padx=4)
        self.save_as_button = flat_button(bar, "Save As...", self.save_nc_file_as, width=10)
        self.save_as_button.pack(side=tk.LEFT, padx=4)
        self.clear_button = flat_button(bar, "Clear", self.clear_nc_file, width=8)
        self.clear_button.pack(side=tk.LEFT, padx=4)
        label(bar, textvariable=self.nc_file_text, fg=CYAN, size=10).pack(side=tk.LEFT, padx=12)
        self.line_numbers = tk.Text(right, width=4, font=F(*EDITOR_FONT), bg="#0b1618", fg="#5f7a7d",
                                    relief=tk.FLAT, padx=4, takefocus=False, state=tk.DISABLED)
        self.line_numbers.grid(row=1, column=0, sticky="ns", pady=(0, 8))
        self.editor = tk.Text(right, font=F(*EDITOR_FONT), wrap=tk.NONE, undo=True, bg="#050a0b",
                              fg=WHITE, insertbackground=WHITE, relief=tk.FLAT,
                              selectbackground=TAB_ACTIVE)
        self.editor.grid(row=1, column=1, sticky="nsew", pady=(0, 8))
        self.editor.tag_configure("current", background="#5a5206")
        y_scrollbar = ttk.Scrollbar(right, command=self._scroll_editor)
        y_scrollbar.grid(row=1, column=2, sticky="ns", pady=(0, 8), padx=(0, 8))
        self.y_scrollbar = y_scrollbar
        self.editor.configure(yscrollcommand=self._on_editor_scrolled)
        self.editor.bind("<<Modified>>", self._on_editor_modified)
        self._update_line_numbers()

    def _apply_density(self, compact: bool) -> None:
        """Side panel: smaller fonts, one-line tabs, smaller DRO zero fields."""
        set_font_scale(SIDE_FONT_SCALE if compact else 1.0)
        for key, name in PAGES:
            text = f"{key} {SHORT_PAGE_NAMES[key]}" if compact else f"{key}\n{name}"
            self.tab_buttons[key].configure(text=text, height=1 if compact else 2,
                                            pady=4 if compact else 1)
        width, height = (42, 30) if compact else (50, 40)
        for canvas, letter, corner in self.zero_items:
            canvas.configure(width=width, height=height)
            canvas.coords(letter, 4, height // 2 + 1)
            canvas.coords(corner, width - 2, height - 3)
        for value in self.dro_values:
            value.configure(width=0 if compact else 9)  # side panel: as wide as the digits
        for widget in (self.state_button, self.link_button):
            widget.configure(width=13 if compact else 15)
        width, height = (42, 24) if compact else (48, 30)
        for canvas, letter, corner in self.rotary_zero_items:
            canvas.configure(width=width, height=height)
            canvas.coords(letter, 3, height // 2 + 1)
            canvas.coords(corner, width - 2, height - 2)
        jog_pady = 3
        for button in self.jog_buttons + [b for b, _ in self.rotary_jog_buttons]:
            button.configure(pady=jog_pady)
        ttk.Style(self.root).configure("Cnc.Treeview", rowheight=20 if compact else 24)
        for widget in self.top_labels:
            widget.pack_configure(padx=5 if compact else 10)
        if compact:
            self.top_subtitle.pack_forget()
        elif not self.top_subtitle.winfo_ismapped():
            self.top_subtitle.pack(side=tk.LEFT)
        for button in self.machine_buttons.values():
            button.grid_configure(pady=2 if compact else 4)
        self.run_blocks["note"].configure(height=2)
        self.gcode_view.configure(height=5 if compact else 8)

    def _layout_files_page(self) -> None:
        """F6: file list left of the editor (landscape) or above it (side panel)."""
        page = self.pages["F6"]
        left, right = self.files_blocks
        for block in (left, right):
            block.grid_forget()
        for index in range(2):
            page.columnconfigure(index, weight=0)
            page.rowconfigure(index, weight=0)
        if self.orientation == "side":
            self.file_list.configure(height=7)
            page.columnconfigure(0, weight=1)
            page.rowconfigure(1, weight=1)
            left.grid(row=0, column=0, sticky="ew", pady=(0, 6))
            right.grid(row=1, column=0, sticky="nsew")
        else:
            self.file_list.configure(height=10)
            page.columnconfigure(1, weight=1)
            page.rowconfigure(0, weight=1)
            left.grid(row=0, column=0, sticky="ns", padx=(0, 8))
            right.grid(row=0, column=1, sticky="nsew")

    def _layout_tools_page(self) -> None:
        """F4: all columns (landscape) or the essential ones (side panel)."""
        if self.orientation == "side":
            self.tool_tree.configure(displaycolumns=("tool", "cad", "name", "dia", "measured", "free"))
        else:
            self.tool_tree.configure(displaycolumns="#all")
        self._refresh_offset_table()
        wrap = SIDE_PANEL_WIDTH - 60 if self.orientation == "side" else 900
        for widget in self.wrapping_labels:
            widget.configure(wraplength=wrap)
        cell_wrap = SIDE_PANEL_WIDTH - 200 if self.orientation == "side" else 0
        for cell in self.setup_cells:
            cell.configure(wraplength=cell_wrap)

    # --- Shared --------------------------------------------------------------

    def _ui(self, callback: Callable[..., Any], *args: Any) -> None:
        """Run callback on the Tk thread (worker threads must not touch Tk directly)."""
        self.ui_queue.put((callback, args))

    def _poll_ui_queue(self) -> None:
        while True:
            try:
                callback, args = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            callback(*args)
        self.root.after(UI_POLL_MS, self._poll_ui_queue)

    def _tick_clock(self) -> None:
        self.top_clock.configure(text=time.strftime("%H:%M"))
        self.root.after(5000, self._tick_clock)

    def _update_controls(self) -> None:
        connected = self.client is not None
        idle = not self.running and not self.jogging
        held = self.hold_event.is_set()
        has_program = bool(self._editor_text().strip())

        def enable(widget: tk.Widget, on: bool) -> None:
            widget.configure(state=tk.NORMAL if on else tk.DISABLED)

        for button in self.jog_buttons:  # stay enabled while held in continuous mode
            enable(button, connected and not self.running)
        for button, axis in self.rotary_jog_buttons:
            on = connected and not self.running and self._has_axis(axis)
            enable(button, on)
            button.configure(cursor="hand2" if on else "arrow")
        for index, (zero, letter, corner) in enumerate(self.rotary_zero_items):
            on = self._has_axis(len(AXES) + index)
            zero.configure(cursor="hand2" if on and connected and idle else "arrow")
            zero.itemconfigure(letter, fill=CYAN if on else MUTED)
            zero.itemconfigure(corner, fill=WHITE if on else MUTED)
            self.rotary_values[index].configure(fg=WHITE if on else MUTED,
                                                cursor="hand2" if on else "arrow")
            self.rotary_machine_values[index].configure(fg=WHITE if on else MUTED)
            self.rotary_machine_letters[index].configure(fg=WHITE if on else MUTED)
        for button in ([self.home_button, self.origin_button, self.load_tool_button,
                        self.create_tool_button] + self.zero_buttons):
            enable(button, connected and idle)
        enable(self.tool_zero_button, connected and idle and self.tool_setter_occurrence is not None
               and self.settings.tool_setter is not None)
        for button, _ in list(self.mode_buttons.values()) + list(self.step_buttons.values()):
            enable(button, not self.jogging)
        enable(self.cycle_button, connected and ((idle and has_program) or (self.running and held)))
        enable(self.hold_button, self.running and not held)
        for button in (self.machine_buttons["Teach Position"], self.jog_teach_button,
                       self.jog_teach_small):
            enable(button, connected and (idle or self.block_paused))
        for name in ("Go to Work Origin", "Jump to Line", "Rewind CTRL+R"):
            enable(self.machine_buttons[name], idle and (connected or name != "Go to Work Origin"))
        enable(self.mdi_run, connected and idle)
        for button in (list(self.machine_choice_buttons.values())
                       + [self.restore_button, self.reset_button]):
            enable(button, idle and not self.connecting)
        for button in (self.load_button, self.browse_button, self.new_button, self.save_button,
                       self.save_as_button, self.clear_button):
            enable(button, idle)
        self.editor.configure(state=tk.NORMAL if idle else tk.DISABLED)
        self.start_button.configure(state=tk.DISABLED if connected else tk.NORMAL,
                                    text="SolidCraft Connected" if connected else
                                    "Start / Connect SolidCraft (Remote Mode)")
        self.machine_buttons["Single Block"].configure(bg=YELLOW if self.single_block else BTN,
                                                       fg="#111" if self.single_block else WHITE)
        self.top_single.configure(text=f"Single Block: {'On' if self.single_block else 'Off'}")
        self.top_optional.configure(text=f"Opt Stop: {'On' if self.optional_stop else 'Off'}")
        if not connected:
            self.state_button.configure(text="OFFLINE\nNOT CONNECTED", bg=BEIGE)
        elif self.running and held:
            self.state_button.configure(text="HOLD\nCYCLE START", bg=YELLOW)
        elif self.running:
            self.state_button.configure(text="RUNNING\nIN CYCLE", bg="#7fd88a")
        elif self.jogging:
            self.state_button.configure(text="JOGGING\nMACHINE MOVING", bg="#7fd88a")
        else:
            self.state_button.configure(text="READY\nMACHINE READY", bg=BEIGE)
        self._show_link()
        self.top_jobs.configure(text=f"Jobs: {self.jobs}")

    def _show_run_tab(self, which: str) -> None:
        if which == "overrides":
            self.override_frame.tkraise()
        else:
            self.gcode_view.tkraise()
        self.gcode_tab.configure(relief=tk.SUNKEN if which == "gcode" else tk.FLAT)
        self.override_tab.configure(relief=tk.SUNKEN if which == "overrides" else tk.FLAT)

    def _drive(self, target: tuple[float, ...], force: bool = False) -> None:
        """Move the axis joints in SolidCraft to target (called from worker threads).

        Only axes whose value changes are sent, unless force is set.
        """
        if self.client is None or any(axis not in self.coordinate_index for axis in AXES):
            raise RuntimeError("SolidCraft is not connected.")
        with self.client_lock:
            self.drive_depth += 1
            self.drive_serial += 1
        try:
            self._drive_axes(target, force)
        finally:
            with self.client_lock:
                self.drive_depth -= 1
                self.drive_serial += 1

    def _drive_axes(self, target: tuple[float, ...], force: bool) -> None:
        position = list(self.position)
        axes = [index for index, axis in enumerate(ALL_AXES)
                if axis in self.coordinate_index and index < len(target)
                and (force or abs(target[index] - position[index]) >= 1e-9)]
        if not axes:
            self._ui(self._show_position, self.position)
            return
        commands = [{
            "command": "joint.drive",
            "params": {
                "joint": AXIS_JOINTS[ALL_AXES[index]],
                "index": self.coordinate_index[ALL_AXES[index]],
                "value": round(target[index], 4),
                "quiet": True,
            },
        } for index in axes]
        with self.client_lock:
            if len(commands) == 1:
                results = [self.client.execute("joint.drive", commands[0]["params"])]
            else:
                # All axes in one request: SolidCraft moves them in the same frame, so an
                # arc or diagonal stays smooth instead of stepping X first, then Y.
                reply = self.client.call("engine.batch", {"commands": commands})
                failed = reply.get("failed") if isinstance(reply, dict) else None
                if failed:
                    raise RuntimeError(str(failed.get("error", failed)) if isinstance(failed, dict)
                                       else str(failed))
                results = reply.get("results", []) if isinstance(reply, dict) else []
                if len(results) != len(commands):
                    raise RuntimeError("SolidCraft returned an unexpected batch result.")
        first_contact: tuple[str, Any] | None = None
        for index, result in zip(axes, results):
            axis = ALL_AXES[index]
            errors = result.get("errors", []) if isinstance(result, dict) else []
            if errors:
                raise RuntimeError(f"{axis}: " + "; ".join(str(error) for error in errors))
            contact = result.get("stopped_by_contact") if isinstance(result, dict) else None
            if contact:
                # The joint stopped short of the target where the probe touched.
                position[index] = self._driven_value(result, axis, target[index])
                if first_contact is None:
                    first_contact = (axis, contact)
            else:
                position[index] = target[index]
        self.position = tuple(position)
        if first_contact is not None:
            axis, contact = first_contact
            self.probe_triggered = True
            self._ui(self._show_probe)
            self._ui(self._show_position, self.position)
            parts = " / ".join(str(contact.get(k, "?")).split(":")[0] for k in ("a", "b")) \
                if isinstance(contact, dict) else "?"
            raise ProbeContact(axis, self.position, parts)
        if self.probe_triggered:
            self.probe_triggered = False
            self._ui(self._show_probe)
        self._ui(self._show_position, self.position)

    def _poll_model_position(self) -> None:
        """Read the joints back while idle or in Feedhold (Tk thread): the DRO follows
        mouse drags in CAD."""
        if (self.client is not None and (not self.running or self.hold_event.is_set())
                and not self.jogging
                and not self.model_poll_busy and self.drive_depth == 0):
            self.model_poll_busy = True
            threading.Thread(target=self._read_model_position, daemon=True).start()
        self.root.after(MODEL_POLL_MS, self._poll_model_position)

    def _read_model_position(self) -> None:
        position = None
        serial = -1
        lost = None
        client = self.client
        try:
            if client is not None and self.client_lock.acquire(timeout=0.05):
                try:
                    if self.drive_depth == 0:
                        serial = self.drive_serial
                        position = read_axis_positions(client.execute("joint.inspect", {}),
                                                       self.coordinate_index)
                finally:
                    self.client_lock.release()
        except ConnectionError as exc:  # refused or reset: SolidCraft was closed
            lost = f"{type(exc).__name__}: {exc}"
        except (OSError, RuntimeError, ValueError):
            position = None  # SolidCraft busy: try again at the next poll
        self._ui(self._apply_model_position, position, serial, client, lost)

    def _apply_model_position(self, position: tuple[float, ...] | None, serial: int,
                              client: ControlClient | None = None, lost: str | None = None) -> None:
        self.model_poll_busy = False
        if lost and client is not None and self.client is client and not self.running and not self.jogging:
            self._lost_connection(lost)
            return
        if (position is None or (self.running and not self.hold_event.is_set()) or self.jogging
                or self.drive_depth or serial != self.drive_serial):
            return  # the GUI moved the machine meanwhile: its own position is newer
        if all(abs(a - b) < 1e-4 for a, b in zip(position, self.position)):
            return
        self.position = position
        self._show_position(position)

    def _driven_value(self, result: dict[str, Any], axis: str, default: float) -> float:
        """The joint value SolidCraft reports after a drive (where it really stopped)."""
        try:
            return float(result["values"][self.coordinate_index[axis]]["value"])
        except (KeyError, IndexError, TypeError, ValueError):
            return default

    def _show_probe(self) -> None:
        on = self.probe_triggered
        self.probe_icon.configure(bg=LAMP_ON if on else BTN,
                                  highlightbackground=LAMP_ON if on else EDGE)

    def _has_axis(self, axis: int) -> bool:
        """The model has this axis (X, Y, Z always; A, B if it has their joints)."""
        return axis < len(AXES) or (self.axis_limits[axis] is not None
                                    and ALL_AXES[axis] in self.coordinate_index)

    def _show_travel(self, from_model: bool) -> None:
        text = "  ".join(f"{a} {lo:g}..{hi:g}" for a, (lo, hi) in zip(AXES, self.axis_limits)) + " mm"
        for axis, limits in zip(ROTARY_AXES, self.axis_limits[len(AXES):]):
            if limits is not None:
                text += f"  {axis} " + ("endless" if limits == NO_LIMITS
                                         else f"{limits[0]:g}..{limits[1]:g} deg")
        self.travel_label.configure(
            text=text + ("  (joint limits of the model)" if from_model else "  (until connected)"))

    def _set_contact(self, tool: int | None) -> None:
        """Contact sets for the tool in the spindle (caller holds the lock)."""
        if self.client is not None:
            self._apply_contact(self.client, tool)

    def _apply_contact(self, client: ControlClient, tool: int | None) -> None:
        """Without a tool setter the contact sets are on only while the probe T1 is in the
        spindle. With one they stay on: the set "probe" only with T1, the set "tool
        setter" holds the setter and the tool in the spindle (made when the model lacks it)."""
        setter = self.tool_setter_occurrence
        if setter is None:
            client.execute("contact.enable_sets", {"enabled": tool == PROBE_TOOL})
            return
        try:
            client.execute("contact.edit", {"set": PROBE_CONTACT_SET, "suppressed": tool != PROBE_TOOL})
        except RuntimeError:
            pass  # a model without the probe set
        occurrence = self.tool_occurrences.get(tool, f"T{tool}:1") if tool else None
        if occurrence:
            try:
                client.execute("contact.edit", {"set": TOOL_SETTER_CONTACT_SET,
                                                "occurrences": [setter, occurrence], "suppressed": False})
            except RuntimeError:
                client.execute("contact.create", {"occurrences": [setter, occurrence],
                                                  "name": TOOL_SETTER_CONTACT_SET})
        else:
            try:
                client.execute("contact.edit", {"set": TOOL_SETTER_CONTACT_SET, "suppressed": True})
            except RuntimeError:
                pass  # no set yet: nothing to turn off
        client.execute("contact.enable_sets", {"enabled": True})

    def _work(self, position: tuple[float, ...] | None = None) -> tuple[float, ...]:
        """Work coordinates (active work offset) of a machine position, default the current one."""
        position = self.position if position is None else position
        return tuple(round(p - o, 9) + 0.0 for p, o in zip(position, self.effective_offset))  # no -0.000

    def _work_limits(self) -> tuple[tuple[float, float], ...]:
        """The machine travel in work coordinates."""
        return tuple(None if lim is None else (lim[0] - o, lim[1] - o)
                     for lim, o in zip(self.axis_limits, self.effective_offset))

    def _show_position(self, position: tuple[float, ...]) -> None:
        work = self._work(position)
        for index, value in enumerate(position[:len(AXES)]):
            self.dro_values[index].configure(text=f"{work[index]:.3f}")
            self.machine_values[index].configure(text=f"{value:.3f}")
        for index, value in enumerate(position[len(AXES):]):
            self.rotary_values[index].configure(text=f"{work[len(AXES) + index]:.3f}")
            self.rotary_machine_values[index].configure(text=f"{value:.3f}")
        if self.running:
            point = (work[0], work[1])
            if not self.trail or math.dist(self.trail[-1], point) > 0.05:
                self.trail.append(point)
        self._draw_tool()

    def _show_machine_state(self) -> None:
        modal = self.modal
        if self.running and modal is not None:
            spindle, rpm, coolant = modal.spindle, modal.spindle_rpm, modal.coolant
        else:
            spindle, rpm, coolant = self.manual_spindle, (self.modal.spindle_rpm if self.modal else 0.0), self.manual_coolant
        shown_rpm = rpm if spindle != "STOP" else 0
        self.spindle_label.configure(
            text=f"RPM: {shown_rpm:g}\nReq: {rpm:g}, 100%\nDirection: {spindle}"
                 + ("\nCoolant: FLOOD" if coolant else ""))
        for name, direction in (("Spindle CCW", "CCW"), ("Spindle STOP", "STOP"), ("Spindle CW", "CW")):
            active = spindle == direction
            self.machine_buttons[name].configure(bg=YELLOW if active else BTN,
                                                 fg="#111" if active else WHITE)
        self.machine_buttons["Coolant Flood"].configure(bg=CYAN if coolant else BTN,
                                                        fg="#111" if coolant else WHITE)
        for chip in self.chips.winfo_children():
            chip.destroy()
        codes = modal.g_codes() if modal else ModalState(None, True, False, None, 0, "STOP", False, None,
                                                         self.active_offset).g_codes()
        per_row = 3 if self.orientation == "side" else len(codes)  # side panel: narrow view column
        for index, code in enumerate(codes):
            tk.Label(self.chips, text=code, bg=CYAN, fg="#0a2a2d", font=F(FONT, 8),
                     padx=8).grid(row=index // per_row, column=index % per_row,
                                  sticky="ew", padx=(0, 6), pady=(0, 3))
        tool = self.current_tool
        if tool is None:
            text = "unknown"
        elif tool == 0:
            text = "none"
        else:
            data = self.tool_data.get(tool)
            text = f"{tool}" + (f"  ({data.name})" if data else "")
        self.tool_label.configure(text=text)

    def _show_feed(self, feed: float) -> None:
        self.feed_label.configure(text=f"{feed:g}, {self.override * 100:.0f}%")

    # --- Toolpath view -------------------------------------------------------

    def _view_transform(self) -> tuple[float, float, float, float, float]:
        """(scale px/mm, centre x mm, centre y mm, canvas width, canvas height)."""
        width = max(self.view.winfo_width(), 50)
        height = max(self.view.winfo_height(), 50)
        points = [p for path, _ in path_points(self.preview_steps, self.effective_offset) for p in path]
        x, y = self._work()[:2]
        data = self.tool_data.get(self.current_tool or -1)
        radius = data.diameter / 2 if data else 3.0  # keep the whole tool in view
        points += self.trail + [(x - radius, y - radius), (x + radius, y + radius)]
        if len(points) > 1:
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        else:
            (x0, x1), (y0, y1) = self._work_limits()[:2]
        span_x = max(x1 - x0, 20.0)
        span_y = max(y1 - y0, 20.0)
        # a canvas not laid out yet (page hidden, window withdrawn) is tiny: keep the
        # scale positive, a negative one mirrors the view and loses the tool
        scale = min(max(width - 60, 10) / span_x, max(height - 60, 10) / span_y)
        return scale, (x0 + x1) / 2, (y0 + y1) / 2, width, height

    def _to_canvas(self, x: float, y: float) -> tuple[float, float]:
        scale, cx, cy, width, height = self.transform
        return width / 2 + (x - cx) * scale, height / 2 - (y - cy) * scale

    def _draw_view(self) -> None:
        view = self.view
        view.delete("all")
        self.transform = self._view_transform()
        (lx0, lx1), (ly0, ly1) = self._work_limits()[:2]
        ax, ay = self._to_canvas(lx0, ly0)
        bx, by = self._to_canvas(lx1, ly1)
        view.create_rectangle(ax, ay, bx, by, outline=EDGE, dash=(4, 4))
        ox, oy = self._to_canvas(0, 0)
        view.create_line(ox - 8, oy, ox + 8, oy, fill=MUTED)
        view.create_line(ox, oy - 8, ox, oy + 8, fill=MUTED)
        for path, rapid in path_points(self.preview_steps, self.effective_offset):
            coords = [c for p in path for c in self._to_canvas(*p)]
            if rapid:
                view.create_line(*coords, fill=RAPID, dash=(2, 4))
            else:
                view.create_line(*coords, fill=CUT, width=2)
        if len(self.trail) > 1:
            view.create_line(*[c for p in self.trail for c in self._to_canvas(*p)],
                             fill=TRAIL, width=2, tags="trail")
        height = self.transform[4]
        view.create_line(30, height - 30, 70, height - 30, fill="#e8403a", width=3, arrow=tk.LAST)
        view.create_line(30, height - 30, 30, height - 70, fill="#3ddc54", width=3, arrow=tk.LAST)
        view.create_text(78, height - 30, text="X", fill="#e8403a", font=F(FONT, 9, "bold"))
        view.create_text(30, height - 80, text="Y", fill="#3ddc54", font=F(FONT, 9, "bold"))
        view.create_text(12, 12, anchor="nw", fill=MUTED, font=F(FONT, 9), width=self.transform[3] - 24,
                         text="2D view  ·  yellow: feed  ·  white dotted: rapid  ·  cyan: travelled")
        self._draw_tool(redraw=False)

    def _draw_tool(self, redraw: bool = True) -> None:
        """Draw the tool; when it has left the view, redraw the view around it (once:
        _draw_view calls this with redraw=False)."""
        if not hasattr(self, "transform"):
            return
        view = self.view
        view.delete("tool")
        if len(self.trail) > 1 and self.running:
            view.delete("trail")
            view.create_line(*[c for p in self.trail for c in self._to_canvas(*p)],
                             fill=TRAIL, width=2, tags="trail")
        x, y = self._to_canvas(*self._work()[:2])
        data = self.tool_data.get(self.current_tool or -1)
        radius = max(4.0, (data.diameter / 2 if data else 3.0) * self.transform[0])
        view.create_oval(x - radius, y - radius, x + radius, y + radius, outline=CYAN, width=2, tags="tool")
        view.create_line(x - radius - 6, y, x + radius + 6, y, fill=CYAN, tags="tool")
        view.create_line(x, y - radius - 6, x, y + radius + 6, fill=CYAN, tags="tool")
        if redraw and not (0 <= x <= self.transform[3] and 0 <= y <= self.transform[4]):
            self._draw_view()

    def _schedule_preview(self) -> None:
        if self.preview_job is not None:
            self.root.after_cancel(self.preview_job)
        self.preview_job = self.root.after(PREVIEW_DELAY_MS, self._refresh_preview)

    def _refresh_preview(self) -> None:
        """Compile the program for the view and the G-code list (no motion)."""
        self.preview_job = None
        if self.running:
            return
        lines = self._editor_text().splitlines()
        self._show_gcode(lines)
        skipped: list[NcError] = []
        try:
            flat, origin = self._expand(lines)
            self.preview_steps = self._compile(flat, self.position, {}, skipped=skipped)
        except NcError as exc:  # NcAlarm: outside the travel, unknown tool
            self.preview_steps = []
            if lines:
                self.status.set(f"Program cannot start. {exc}")
        else:
            if skipped:
                self.status.set(self._skipped_text(skipped, origin) + ".")
        self.trail = []
        self._draw_view()

    def _show_gcode(self, lines: list[str]) -> None:
        """The program in the G-code view on F2, with the current line highlighted."""
        self.gcode_view.configure(state=tk.NORMAL)
        self.gcode_view.delete("1.0", tk.END)
        width = len(str(len(lines)))
        for number, text in enumerate(lines, start=1):
            self.gcode_view.insert(tk.END, f"{number:>{width}} ", "number")
            self.gcode_view.insert(tk.END, text + "\n")
        if self.current_line and self.current_line <= len(lines):
            self.gcode_view.tag_add("current", f"{self.current_line}.0", f"{self.current_line}.end+1c")
            self.gcode_view.see(f"{self.current_line}.0")
        self.gcode_view.configure(state=tk.DISABLED)

    # --- SolidCraft ----------------------------------------------------------

    def start_solidcraft(self) -> None:
        if self.client is not None or self.connecting:
            return
        if not self.design_file.is_file():
            self.status.set(f"Assembly file not found: {self.design_file}")
            return
        self._begin_connect()

    def _begin_connect(self, found: ControlClient | None = None) -> None:
        """Connect in a worker thread: to found (a SolidCraft the link check found
        running), else to any running SolidCraft, else start one."""
        self.connecting = True
        self.start_button.configure(state=tk.DISABLED)
        if found is None:
            self.status.set("Looking for a running SolidCraft...")
            log.info("connect: looking for a running SolidCraft")
        else:
            self.status.set(f"SolidCraft found on port {found.port}: connecting...")
            log.info("connect: SolidCraft found on port %s", found.port)
        threading.Thread(target=self._launch_and_connect, args=(found,), daemon=True).start()

    def _launch_and_connect(self, found: ControlClient | None = None) -> None:
        reused = False
        started = time.monotonic()
        try:
            client = found or find_running_solidcraft()
            running = client is None and solidcraft_running()
            if client is None:
                log.info("no SolidCraft answers; a SolidCraft process %s",
                         "runs" if running else "does not run")
            if running:
                # Busy (loading, a dialog open) or just starting: give it time rather
                # than start a second SolidCraft next to it.
                self._ui(self.status.set, "SolidCraft is running: waiting for its control channel...")
                end = time.monotonic() + RUNNING_SOLIDCRAFT_WAIT_S
                while client is None and time.monotonic() < end:
                    time.sleep(1.0)
                    client = find_running_solidcraft()
                if client is None:
                    raise RuntimeError(
                        "SolidCraft is running, but its control channel does not answer, so no "
                        "second one is started. Close SolidCraft (all windows) and click Start / "
                        "Connect SolidCraft again.")
            open_model = client is not None  # a running SolidCraft, or ours started empty
            if client is not None:
                reused = True
            else:
                port = find_available_port()
                exe, source = find_solidcraft_exe()
                if exe is not None:
                    self._ui(self.status.set, f"Starting SolidCraft ({exe})...")
                    log.info("starting %s (%s) on port %s with %s", exe, source, port,
                             self.design_file.name)
                    if not self.design_file.is_file():
                        raise RuntimeError(f"model not found: {self.design_file}")
                    start_solidcraft(exe, port, self.design_file)
                    open_model = True
                else:
                    log.info("solidcraft.exe not found (looked at %s); trying %s", source,
                             START_SCRIPT.name)
                    self._ui(self.status.set, f"Starting SolidCraft with {START_SCRIPT.name}...")
                    run_start_script(port, model=self.design_file)
                    log.info("%s returned after %.1f s", START_SCRIPT.name,
                             time.monotonic() - started)
                self._ui(self.status.set,
                         f"SolidCraft started; waiting for its control channel on port {port}...")
                client = self._wait_for_control_channel(port)
                reused = client.port != port  # one started another way answered first
                log.info("control channel on port %s answered after %.1f s", client.port,
                         time.monotonic() - started)
            client.timeout = CLIENT_TIMEOUT_S
            opened = (reused or open_model) and self._show_model(client, new_tab=reused)
            coordinate_index, positions, limits = self._wait_for_model(client, reused and not opened)
            log.info("model ready after %.1f s", time.monotonic() - started)
            design = client.execute(
                "document.inspect",
                {"measure": False, "sketches": False, "timeline": False, "joints": False},
            )
            tools, visible_tools = find_tools(design)
            current_tool = visible_tools[0] if len(visible_tools) == 1 else (
                0 if tools and not visible_tools else None)
            occurrences = find_occurrences(client.execute("joint.inspect", {}))
            self.tool_setter_occurrence = find_tool_setter(occurrences)
            self.tool_occurrences = {number: occurrences.get(name, f"{name}:1")
                                     for number, name in tools.items()}
            if self.tool_setter_occurrence:
                log.info("tool setter %s", self.tool_setter_occurrence)
            self._apply_contact(client, current_tool)
        except (OSError, RuntimeError, ValueError) as exc:
            log.warning("connect failed after %.1f s: %s: %s", time.monotonic() - started,
                        type(exc).__name__, exc)
            self._ui(self._connection_failed, str(exc) or type(exc).__name__, found is not None)
            return
        except Exception as exc:  # a bug: log it, and never leave the GUI stuck "connecting"
            log.exception("connect failed after %.1f s", time.monotonic() - started)
            self._ui(self._connection_failed, f"{type(exc).__name__}: {exc}", found is not None)
            return
        self._ui(self._connected, client, coordinate_index, positions, reused, tools, current_tool,
                 limits)

    def _show_model(self, client: ControlClient, new_tab: bool = True) -> bool:
        """Make the machine's model the active design (worker thread). Shows its tab when
        it is open, else opens it (True): in a new tab of a SolidCraft the user had open,
        in place of the empty design of one the control just started (new_tab False)."""
        target = os.path.normcase(str(self.design_file.resolve()))
        listing = client.execute("document.list", {})
        documents = listing.get("documents", []) if isinstance(listing, dict) else []
        for document in documents if isinstance(documents, list) else []:
            path = document.get("path") if isinstance(document, dict) else None
            if path and os.path.normcase(str(Path(path).resolve())) == target:
                if not document.get("active") or listing.get("start_page"):
                    log.info("showing the open model %s", path)
                    client.execute("document.activate", {"document_id": document["document_id"]})
                return False
        if not self.design_file.is_file():
            raise RuntimeError(f"model not found: {self.design_file}")
        self._ui(self.status.set, f"Opening {self.design_file.name} in SolidCraft...")
        log.info("opening %s in the running SolidCraft", self.design_file)
        client.timeout = MODEL_LOAD_TIMEOUT_S  # opening a large model takes long on a slow PC
        try:
            result = client.execute("doc.open", {"path": str(self.design_file), "new_tab": new_tab})
        finally:
            client.timeout = CLIENT_TIMEOUT_S
        elsewhere = result.get("open_elsewhere") if isinstance(result, dict) else None
        if elsewhere:
            log.warning("%s is also open in another SolidCraft: %s", self.design_file.name, elsewhere)
        return True

    def _inspect_axes(
        self, client: ControlClient, reused: bool,
    ) -> tuple[dict[str, int], list[float | None], list[tuple[float, float] | None]]:
        """Coordinate index, position and limits of the x-, y- and z-axis joints, and of
        the a-axis / b-axis joints if the model has them (else they are left out of
        coordinate_index, position 0 and limits None)."""
        coordinate_index: dict[str, int] = {}
        positions: list[float | None] = []
        limits: list[tuple[float, float] | None] = []
        for axis in ALL_AXES:
            joint = AXIS_JOINTS[axis]
            rotary = axis in ROTARY_AXES
            try:
                inspection = client.execute("joint.inspect", {"joint": joint})
                coordinate_index[axis] = find_slider_index(inspection, joint, rotary)
            except RuntimeError as exc:
                if rotary:  # a 3-axis model: no 4th / 5th axis
                    positions.append(0.0)
                    limits.append(None)
                    continue
                if not reused:
                    raise
                raise RuntimeError(
                    f"SolidCraft is running on port {client.port}, but its open design has "
                    f'no usable "{joint}" joint ({exc}). Open {self.design_file.name} there, or '
                    "close SolidCraft and click again."
                ) from exc
            positions.append(read_joint_position(inspection, joint, coordinate_index[axis]))
            joint_limits = read_joint_limits(inspection, joint, coordinate_index[axis])
            limits.append(joint_limits or NO_LIMITS if rotary else joint_limits)
        return coordinate_index, positions, limits

    def _wait_for_model(
        self, client: ControlClient, reused: bool,
    ) -> tuple[dict[str, int], list[float | None], list[tuple[float, float] | None]]:
        """SolidCraft answers on its control channel before the model has loaded, and a
        large model takes minutes on a slow PC: ask for the axis joints until they answer."""
        start = time.monotonic()
        deadline = start + (REUSED_MODEL_WAIT_S if reused else MODEL_LOAD_TIMEOUT_S)
        logged = False
        while True:
            try:
                return self._inspect_axes(client, reused)
            except (OSError, RuntimeError, ValueError) as exc:
                if time.monotonic() >= deadline:
                    raise
                if not logged:
                    log.info("waiting for the model: %s: %s", type(exc).__name__, exc)
                    logged = True
                elapsed = time.monotonic() - start
                self._ui(self._set_link, "loading", f"{elapsed:.0f} s")
                self._ui(self.status.set, f"SolidCraft runs on port {client.port}; waiting for "
                                          f"the model to load ({elapsed:.0f} s)...")
                time.sleep(1.0)

    def _wait_for_control_channel(self, port: int) -> ControlClient:
        start = time.monotonic()
        end_time = start + CONNECT_TIMEOUT_S
        last_error: Exception | None = None
        next_look = start + OTHER_SOLIDCRAFT_LOOK_S
        while time.monotonic() < end_time:
            self._ui(self._set_link, "starting", f"{time.monotonic() - start:.0f} s")
            if time.monotonic() >= next_look:
                # A SolidCraft started another way (e.g. start_solidcraft.bat by double-click)
                # is taken too, instead of waiting out the timeout for ours.
                next_look = time.monotonic() + OTHER_SOLIDCRAFT_LOOK_S
                other = find_running_solidcraft(timeout=0.5)
                if other is not None:
                    return other
            try:
                token = read_control_token(port)
                if not token:
                    raise RuntimeError("SolidCraft's control token file is empty.")
                client = ControlClient(port, token)
                client.call("ui.inspect")
                return client
            except (OSError, RuntimeError, json.JSONDecodeError) as exc:
                last_error = exc
                time.sleep(0.25)
        detail = f" Last error: {last_error}" if last_error else ""
        raise RuntimeError(f"Timed out after {CONNECT_TIMEOUT_S} s waiting for SolidCraft's "
                           f"control channel.{detail}")

    def _solidcraft_text(self) -> str:
        """F1: the solidcraft.exe the control starts, and where its path came from."""
        exe, source = find_solidcraft_exe()
        if exe is not None:
            return f"{exe}  (from the {source}; started directly)"
        return (f"solidcraft.exe not found (looked at {source}): set [solidcraft] exe = <path> "
                f"in {APP_CONFIG}; until then {START_SCRIPT.name} is used")

    def _defaults_text(self) -> str:
        """F1: the release's defaults\\ folder and which of the user's files differ from it."""
        if not DEFAULTS_DIR.is_dir():
            return "none (the files of this folder are used as they are)"
        report = self.defaults_report
        if report.errors:
            return f"{DEFAULTS_DIR}: could not copy {'; '.join(report.errors)}"
        if DEV_SOURCE_DIR is not None:
            where = f"{DEFAULTS_DIR} (refreshed from {DEV_SOURCE_DIR.name} at the start)"
        else:
            where = str(DEFAULTS_DIR)
        if not report.differs:
            return f"{where}: your files match the defaults or are your own"
        return (f"{where}: yours kept, they differ from the defaults: "
                f"{', '.join(report.differs)}")

    # --- Link check ---------------------------------------------------------------

    LINK_TEXT = {"offline": ("OFFLINE", "#e8403a"), "starting": ("STARTING", YELLOW),
                 "loading": ("LOADING", YELLOW), "online": ("ON", LAMP_ON),
                 "no_answer": ("NO ANSWER", ORANGE)}

    def _set_link(self, state: str, detail: str = "") -> None:
        """Show the link to SolidCraft in the top bar and on the status button."""
        if (state, detail) == self.link_state:
            return
        if state != self.link_state[0]:
            log.info("link: %s -> %s", self.link_state[0], state)
        self.link_state = (state, detail)
        self._show_link()

    def _show_link(self) -> None:
        state, detail = self.link_state
        text, colour = self.LINK_TEXT[state]
        if state == "online" and self.client is not None:
            text = f"ON :{self.client.port}"
        if detail:
            text += f" {detail}"
        self.top_link.configure(text=f"SolidCraft: {text}", fg=colour)
        self.link_button.configure(text=f"SOLIDCRAFT\n{text}")

    def _check_link(self) -> None:
        """Every LINK_CHECK_MS (Tk thread). Without a connection: look for a running
        SolidCraft and connect to it (also after a start that timed out on a slow PC).
        With one: show how long SolidCraft has not answered, and ask it when it has been
        quiet (while the GUI drives or reads the joints it answers all the time)."""
        now = time.monotonic()
        client = self.client
        if not self.connecting and not self.link_check_busy:
            if client is None:
                if now >= self.auto_connect_next and self.design_file.is_file():
                    self.link_check_busy = True
                    threading.Thread(target=self._look_for_solidcraft, daemon=True).start()
            elif now - client.last_ok > LINK_PING_AFTER_S:
                self.link_check_busy = True
                threading.Thread(target=self._ping_solidcraft, args=(client,), daemon=True).start()
        if client is not None and not self.connecting and not self.running and not self.jogging:
            try:
                token = read_control_token(client.port)
            except RuntimeError:
                token = ""  # SolidCraft removes its token file when it closes
            if token != client.token:
                self._lost_connection("SolidCraft was closed or restarted (its control token changed)")
                client = None
        if client is not None and not self.connecting:
            quiet = now - client.last_ok
            if quiet > LINK_SLOW_AFTER_S:
                self._set_link("no_answer", f"{quiet:.0f} s")
            else:
                self._set_link("online")
        self.root.after(LINK_CHECK_MS, self._check_link)

    def _look_for_solidcraft(self) -> None:
        try:
            client = find_running_solidcraft()
        except OSError:
            client = None
        self._ui(self._found_solidcraft, client)

    def _found_solidcraft(self, client: ControlClient | None) -> None:
        self.link_check_busy = False
        if client is None or self.client is not None or self.connecting:
            return
        self.auto_connect_next = time.monotonic() + AUTO_CONNECT_RETRY_S
        self._begin_connect(client)

    def _ping_solidcraft(self, client: ControlClient) -> None:
        lost = None
        if self.client_lock.acquire(timeout=0.1):  # else a move is under way: it answers
            try:
                client.call("ui.inspect")
            except ConnectionError as exc:  # refused or reset: SolidCraft was closed
                lost = f"{type(exc).__name__}: {exc}"
            except (OSError, RuntimeError, ValueError):
                pass  # busy (timeout) or an error reply: the top bar counts the seconds
            finally:
                self.client_lock.release()
        self._ui(self._ping_done, client, lost)

    def _ping_done(self, client: ControlClient, lost: str | None) -> None:
        self.link_check_busy = False
        if lost and self.client is client and not self.running and not self.jogging:
            self._lost_connection(lost)

    def _lost_connection(self, message: str) -> None:
        log.warning("lost the connection: %s", message)
        self.client = None
        self.auto_connect_next = 0.0
        self._set_link("offline")
        self.status.set(f"Lost the connection to SolidCraft ({message}). "
                        "The GUI connects again as soon as SolidCraft answers.")
        self._update_controls()

    def _connected(
        self,
        client: ControlClient,
        coordinate_index: dict[str, int],
        positions: list[float | None],
        reused: bool = False,
        tools: dict[int, str] | None = None,
        current_tool: int | None = None,
        limits: list[tuple[float, float] | None] | None = None,
    ) -> None:
        self.client = client
        self.connecting = False
        self.auto_connect_error = ""
        log.info("connected on port %s (%s)", client.port, "running SolidCraft" if reused else "started")
        self._set_link("online")
        self.coordinate_index = coordinate_index
        if limits and all(limits[:len(AXES)]):
            self.axis_limits = tuple(limits) + (None,) * (len(ALL_AXES) - len(limits))
            self._show_travel(from_model=True)
        else:
            self.axis_limits = tuple(self.axis_limits[:len(AXES)]) + tuple(
                (limits or [])[len(AXES):] or (None, None))
        self.tools = dict(tools or {})
        self.current_tool = current_tool
        how = "Connected to running SolidCraft" if reused else "Connected to SolidCraft"
        position = []
        reset_axes = []
        for index, value in enumerate(positions):
            low, high = self.axis_limits[index] or NO_LIMITS
            if value is not None and low <= value <= high:
                position.append(value)
            else:
                position.append(0.0)  # unknown: drive to 0 so the GUI and the model agree
                reset_axes.append(index)
        self.position = tuple(position)
        if reset_axes:
            threading.Thread(target=self._sync_model, daemon=True).start()
        note = f" {', '.join(ALL_AXES[i] for i in reset_axes)} set to 0." if reset_axes else ""
        rotary = [axis for index, axis in enumerate(ALL_AXES) if index >= len(AXES) and self._has_axis(index)]
        if rotary:
            note += f" Rotary axes: {', '.join(rotary)}."
        outside = [f"{a}{h:+g}" for a, h, (lo, hi) in zip(AXES, self._home(), self.axis_limits)
                   if not lo <= h <= hi]
        if outside:
            note += f" Home {' '.join(outside)} in the settings file is outside the travel!"
        tool_names = ", ".join(f"T{n}" for n in sorted(self.tools)) or "none"
        self.status.set(f"{how} on port {client.port}. Tools in the model: {tool_names}.{note}")
        self._show_position(self.position)
        self._show_machine_state()
        self._refresh_tool_table()
        self._refresh_preview()
        self._update_controls()
        self.show_page("F2")
        if not self.model_poll_started:
            self.model_poll_started = True
            self.root.after(MODEL_POLL_MS, self._poll_model_position)

    def _change_tool(self, tool: int) -> None:
        """Show the new tool's body and hide every other tool (worker thread)."""
        if self.client is None:
            raise RuntimeError("SolidCraft is not connected.")
        hide = [name for number, name in self.tools.items() if number != tool]
        with self.client_lock:
            if hide:
                self.client.execute("browser.visibility", {"visible": False, "items": hide})
            if tool:
                self.client.execute("browser.visibility", {"visible": True, "items": [self.tools[tool]]})
            self._set_contact(tool)
        self.current_tool = tool
        self._ui(self._show_machine_state)
        self._ui(self._refresh_tool_table)
        self._ui(self._show_position, self.position)  # the work Z follows the tool's length

    def _sync_model(self) -> None:
        try:
            self._drive(self.position, force=True)
        except (OSError, RuntimeError, ValueError) as exc:
            self._ui(self.status.set, f"Could not move: {exc}")

    def _connection_failed(self, message: str, auto: bool = False) -> None:
        self.connecting = False
        self.start_button.configure(state=tk.NORMAL)
        self._set_link("offline")
        repeated = auto and message == self.auto_connect_error
        self.auto_connect_next = time.monotonic() + (
            AUTO_CONNECT_BACKOFF_S if repeated else AUTO_CONNECT_RETRY_S)
        if repeated:
            return  # the same failure as last time: keep the status line for the user
        self.auto_connect_error = message if auto else ""
        self.status.set(f"Could not connect to SolidCraft: {message} "
                        "The GUI keeps looking and connects when SolidCraft answers.")

    # --- Tools ---------------------------------------------------------------

    def _refresh_tool_table(self) -> None:
        tree = self.tool_tree
        selected = tree.selection()
        tree.delete(*tree.get_children())
        numbers = sorted(set(self.tool_data) | set(self.tools))
        for number in numbers:
            data = self.tool_data.get(number)
            in_cad = number in self.tools
            values = (
                f"T{number}", "yes" if in_cad else "",
                data.name if data else "(no tool file)",
                f"{data.diameter:g}" if data else "",
                f"{self.settings.tool_lengths[number]:.3f}" if number in self.settings.tool_lengths else "",
                f"{data.total_length:g}" if data else "",
                f"{data.free_length:g}" if data else "", f"{data.teeth}" if data else "",
                f"{data.spindle_speed:g}" if data else "", f"{data.feed_rate:g}" if data else "",
                f"{data.feed_rate_z:g}" if data else "",
            )
            tags = ("loaded",) if number == self.current_tool else (("cad",) if in_cad else ())
            tree.insert("", tk.END, iid=str(number), values=values, tags=tags)
        for item in selected:
            if tree.exists(item):
                tree.selection_add(item)
        tool = self.current_tool
        data = self.tool_data.get(tool or -1)
        text = "none" if not tool else f"T{tool}" + (f"  {data.name}" if data else "")
        self.current_tool_label.configure(text=f"Current tool in use: {text}")
        self._refresh_offset_table()

    def load_selected_tool(self) -> None:
        if self.client is None or self.running:
            return
        selection = self.tool_tree.selection()
        if not selection:
            self.status.set("Select a tool in the table first.")
            return
        number = int(selection[0])
        if number not in self.tools:
            self.status.set(f"T{number} has no body in the CAD model; add a body named T{number} first.")
            return
        self._run_lines([f"T{number} M6"], f"Tool change T{number}")

    def create_selected_tool(self) -> None:
        """Build the selected tool's body in the CAD model from its tool file."""
        if self.client is None or self.running or self.jogging:
            return
        selection = self.tool_tree.selection()
        if not selection:
            self.status.set("Select a tool in the table first.")
            return
        number = int(selection[0])
        if number in self.tools:
            self.status.set(f"T{number} already exists in the CAD model.")
            return
        data = self.tool_data.get(number)
        if data is None:
            self.status.set(f"T{number} has no tool file in {TOOLS_DIR.name}\\.")
            return
        if data.diameter <= 0:
            self.status.set(f"T{number}: the tool file gives no diameter (FluteDiameter).")
            return
        if not self.tools:
            self.status.set("The CAD model has no tool to copy the holder and spindle position from.")
            return
        self.running = True
        self.building_tool = True
        self.stop_event.clear()
        self.hold_event.clear()
        self._update_controls()
        self.status.set(f"Creating T{number} in the CAD model...")
        threading.Thread(target=self._create_tool, args=(number, data), daemon=True).start()

    def _create_tool(self, number: int, data: ToolData) -> None:
        """Worker: add T<number> to the model like its other tools. Linked tools (tool
        files in nc_tools): write nc_tools\\T<number>.sc unless it exists, link it at the
        gauge line of another tool. Tools built in the model (older models): Z to 0 (where
        they were built), then build it there."""
        try:
            assert self.client is not None
            reference_name = self.tools[sorted(self.tools)[0]]
            with self.client_lock:
                joint = self.client.execute("joint.inspect", {"joint": f"tool-holder {reference_name}"})
                try:
                    spindle = str(joint["joints"][0]["a"]["occurrence_name"])
                except (KeyError, IndexError, TypeError):
                    spindle = "spindle:1"
                try:
                    holder: HolderGeometry | None = read_holder_geometry(
                        self.client.execute("timeline.inspect", {"feature": f"{reference_name} holder"}))
                except RuntimeError:
                    holder = None  # no holder feature in the model: its tools are linked files
            if holder is None:
                how = self._link_tool(number, data, reference_name, spindle)
            else:
                x, y, _ = self.position
                for move in home_moves(self.position, (x, y, 0.0), self.settings.rapid_feed):
                    self._execute_move(move, (0.0, 0.0, 0.0))
                if self.stop_event.is_set():
                    raise RuntimeError("stopped.")
                self._run_batch(tool_build_commands(number, data, holder, spindle))
                how = (f"created in the CAD model: holder and Ø{data.diameter:g} x "
                       f"{cutter_length(data):g} mm cutter")
        except (OSError, RuntimeError, ValueError) as exc:
            self._ui(self._tool_created, number, f"Could not create T{number}: {exc}", False)
            return
        self._ui(self._tool_created, number,
                 f"T{number} {how} (hidden; load it with M6). Save the model in SolidCraft to keep it.",
                 True)

    def _run_batch(self, commands: list[dict[str, Any]]) -> None:
        """Run commands in SolidCraft as one step: all or nothing."""
        assert self.client is not None
        with self.client_lock:
            reply = self.client.call("engine.batch", {"commands": commands})
        failed = reply.get("failed") if isinstance(reply, dict) else None
        if failed:
            detail = failed.get("error", failed) if isinstance(failed, dict) else failed
            raise RuntimeError(f"SolidCraft refused it (nothing was changed): {detail}")

    def _link_tool(self, number: int, data: ToolData, reference_name: str, spindle: str) -> str:
        """Link nc_tools\\T<number>.sc into the model where reference_name sits (its origin
        is the gauge line); write the file first unless it exists. Returns what was done."""
        assert self.client is not None
        path = TOOLS_DIR / f"T{number}.sc"
        written = not path.exists()
        if written:
            template = read_design_document(TOOLS_DIR / f"{reference_name}.sc")
            write_tool_design(path, tool_design_document(number, data, template))
            log.info("tool file %s written", path)
        with self.client_lock:
            listing = self.client.execute("component.list", {"compact": True})
        try:
            transform = next(o["transform"] for c in listing["components"] for o in c["occurrences"]
                             if o.get("name") == f"{reference_name}:1")
        except (KeyError, TypeError, StopIteration) as exc:
            raise RuntimeError(f"cannot find where {reference_name} sits in the model") from exc
        self._run_batch(linked_tool_commands(number, path, row_major(transform), spindle))
        return (f"linked from {path.name}" + (f" (written: holder and Ø{data.diameter:g} x "
                                              f"{cutter_length(data):g} mm cutter)" if written else ""))

    def auto_tool_zero(self) -> None:
        """F4 Auto Tool Zero: load the selected tool and measure its length on the tool setter."""
        if self.client is None or self.running or self.jogging:
            return
        setter = self.settings.tool_setter
        if self.tool_setter_occurrence is None:
            self.status.set("The CAD model has no tool setter (a part named tool_setter).")
            return
        if setter is None:
            self.status.set(f"Set up the tool setter first: [tool_setter] in {SETTINGS_FILE.name}.")
            return
        selection = self.tool_tree.selection()
        number = int(selection[0]) if selection else self.current_tool
        if not number:
            self.status.set("Select a tool in the table first.")
            return
        if number not in self.tools:
            self.status.set(f"T{number} has no body in the CAD model; add a body named T{number} first.")
            return
        self.running = True
        self.measuring_tool = True
        self.stop_event.clear()
        self.hold_event.clear()
        self._update_controls()
        self.status.set(f"Auto Tool Zero T{number}...")
        threading.Thread(target=self._measure_tool, args=(number, setter), daemon=True).start()

    def _measure_tool(self, number: int, setter: ToolSetter) -> None:
        """Worker for F4 Auto Tool Zero."""
        try:
            length, touch_z = self._tool_zero_cycle(number, setter)
            message = (f"Auto Tool Zero: T{number} length {length:.3f} mm (spindle nose to tip; "
                       f"touched at machine Z{touch_z:+.3f}).")
            self._ui(self._tool_measured, number, length, message)
        except ProbeContact as contact:
            self._ui(self._tool_measured, number, None, f"Auto Tool Zero stopped: collision, {contact}.")
        except (OSError, RuntimeError, ValueError) as exc:
            self._ui(self._tool_measured, number, None, f"Auto Tool Zero T{number} stopped: {exc}")

    def _tool_zero_cycle(self, number: int, setter: ToolSetter) -> tuple[float, float]:
        """MASSO Auto Tool Zero (worker thread): Z up to home Z, tool change if needed,
        X Y over the tool setter, rapid down to its safe Z, probe down at the Tool Zero
        Feedrate (back off and touch again slowly), Z back up. Saves the length (spindle
        nose to tip) and returns it with the machine Z of the touch."""
        home_z = self.settings.home_z
        try:
            self._move_axis(2, home_z)
            if self.current_tool != number:
                self._change_tool(number)
                self.stop_event.wait(TOOL_CHANGE_TIME_S)
            target = list(self.position)
            target[0], target[1] = setter.x, setter.y
            self._move_machine(tuple(target), self.settings.rapid_feed)
            self._move_axis(2, setter.z_safe)
            low = self.axis_limits[2][0]
            self.last_contact_parts = ""
            try:
                touch_z = self._touch(2, -1, setter.z_safe - low, fast_feed=setter.feed)
            except RuntimeError as exc:
                if "no contact" in str(exc):
                    raise RuntimeError(f"the tool setter was not triggered down to machine Z{low:+g}.") from exc
                raise
            if TOOL_SETTER_COMPONENT not in self.last_contact_parts.lower():
                raise RuntimeError(f"T{number} touched {self.last_contact_parts or 'something'}, "
                                   "not the tool setter.")
            length = tool_length_from_touch(touch_z, setter.gauge_z)
            self._move_axis(2, home_z)
        except (OSError, RuntimeError, ValueError):
            try:
                if not self.stop_event.is_set():
                    self._move_axis(2, home_z)
            except (OSError, RuntimeError, ValueError):
                pass
            raise
        save_tool_length(SETTINGS_FILE, number, length)
        lengths = dict(self.settings.tool_lengths)
        lengths[number] = length
        self.settings = replace_fields(self.settings, tool_lengths=lengths)
        return length, touch_z

    def _tool_length_changed(self, message: str) -> None:
        """A tool was measured during a program (Tk thread)."""
        self._refresh_tool_table()
        self._show_position(self.position)
        self.status.set(message)

    def _tool_measured(self, number: int, length: float | None, message: str) -> None:
        self.measuring_tool = False
        self._refresh_tool_table()
        self._show_position(self.position)
        self._program_done(message)

    def _tool_created(self, number: int, message: str, ok: bool) -> None:
        if ok:
            self.tools[number] = f"T{number}"
        self.running = False
        self.building_tool = False
        self._refresh_tool_table()
        self._show_machine_state()
        self._update_controls()
        self.status.set(message)

    # --- Jog & probing (F3) ---------------------------------------------------

    def _set_jog_mode(self, mode: str) -> None:
        self.jog_mode = mode
        for name, (button, lamp) in self.mode_buttons.items():
            lamp.configure(bg=LAMP_ON if name == mode else LAMP_OFF)
        for _, (button, _lamp) in self.step_buttons.items():
            button.configure(fg=WHITE if mode == "step" else MUTED)

    def _set_jog_step(self, step: float) -> None:
        self.jog_step = step
        for value, (button, lamp) in self.step_buttons.items():
            lamp.configure(bg=LAMP_ON if value == step else LAMP_OFF)

    def _on_jog_speed(self, value: str) -> None:
        self.jog_speed_pct = float(value)
        speed = self.settings.rapid_feed * self.jog_speed_pct / 100
        self.jog_speed_label.configure(text=f"Feed: {self.jog_speed_pct:.0f}%  ({speed:.0f} mm/min)")
        self.jog_speed_label.configure(width=0)

    def _jog_pressed(self, axis: int, direction: int) -> None:
        if self.client is None or self.running or self.jogging:
            return
        distance = self.jog_step if self.jog_mode == "step" else None
        self.jogging = True
        self.jog_release.clear()
        self.jog_abort.clear()
        self._update_controls()
        threading.Thread(target=self._jog, args=(axis, direction, distance), daemon=True).start()

    def _jog(self, axis: int, direction: int, distance: float | None) -> None:
        """Move one axis at the jog feed: a fixed step, or until the button is
        released (continuous) or the travel ends (worker thread)."""
        message = ""
        try:
            low, high = self.axis_limits[axis] or NO_LIMITS
            position = self.position[axis]
            end = high if direction > 0 else low
            if distance is not None:
                end = min(high, max(low, round(position + direction * distance, 6)))
            last = time.monotonic()
            while not self.jog_abort.is_set():
                if distance is None and self.jog_release.is_set():
                    break
                now = time.monotonic()
                speed = self.settings.rapid_feed * self.jog_speed_pct / 100  # mm (deg) / min
                position += direction * speed * (now - last) / 60.0
                last = now
                done = (position - end) * direction >= 0
                if done:
                    position = end
                target = list(self.position)
                target[axis] = position
                self._drive(tuple(target))
                if done:
                    if distance is None:
                        message = (f"{ALL_AXES[axis]} reached the end of its travel "
                                   f"({end:+g} {axis_unit(axis)} machine).")
                    break
                self.jog_abort.wait(UPDATE_INTERVAL_S)
        except ProbeContact as contact:
            work = self._work(contact.position)
            message = (f"PROBE TRIGGERED: jog {ALL_AXES[axis]} stopped at work {format_position(work)} "
                       f"(machine {format_position(contact.position)}) mm. Jog back to clear it.")
        except (OSError, RuntimeError, ValueError) as exc:
            message = f"Jog stopped: {exc}"
        self._ui(self._jog_done, message)

    def _jog_done(self, message: str) -> None:
        self.jogging = False
        self._update_controls()
        if message:
            self.status.set(message)

    def zero_axis(self, axis: int) -> None:
        """Axis Zero: the current position becomes 0 of this axis (active work offset)."""
        if self.client is None or self.running or self.jogging or not self._has_axis(axis):
            return
        self._set_work_axis(axis, self.position[axis])
        name = ALL_AXES[axis]
        self.status.set(f"{name} zeroed: work zero at machine {name}{self.position[axis]:+.3f} {axis_unit(axis)}.")

    def set_axis_position(self, axis: int) -> None:
        """Click on a DRO value: type the work position the tool is at now."""
        if self.client is None or self.running or self.jogging or not self._has_axis(axis):
            return
        name, unit = ALL_AXES[axis], axis_unit(axis)
        value = simpledialog.askfloat(
            "Set axis position", f"Work position of {name} here ({unit}):",
            initialvalue=round(self._work()[axis], 3), parent=self.root)
        if value is None:
            return
        self._set_work_axis(axis, self.position[axis] - value)
        self.status.set(f"{name} set to {value:+.3f} {unit} (work offset {self.work_offset[axis]:+.3f} {unit}).")

    def _set_work_axis(self, axis: int, offset: float) -> None:
        """offset: where the work zero of this axis is (machine); with G92 active the
        work offset is that minus the G92 offset."""
        values = list(self.work_offset)
        length = self._tool_offset() if axis == 2 else 0.0  # Z: where a reference tool's tip is
        values[axis] = round(offset - self.temporary_offset[axis] - length, 4)
        self._apply_work_offset(tuple(values))

    @property
    def work_offset(self) -> tuple[float, ...]:
        """The active work offset (G54 .. G59, G54.1 P1 .. P100): machine position of
        the work zero."""
        return self.work_offsets[self.active_offset]

    @property
    def effective_offset(self) -> tuple[float, ...]:
        """The active work offset plus the G92 temporary offset, and in Z the tool length
        offset of the tool in the spindle: work = machine - this."""
        offset = [o + t for o, t in zip(self.work_offset, self.temporary_offset)]
        offset[2] += self._tool_offset()
        return tuple(offset)

    @property
    def tool_offsets(self) -> dict[int, float]:
        """Z tool length offsets of the measured tools (Auto Tool Zero; none without a
        tool setter)."""
        setter = self.settings.tool_setter
        return setter.tool_offsets(self.settings.tool_lengths) if setter is not None else {}

    def _tool_offset(self, tool: int | None = None) -> float:
        """The Z tool length offset of a tool (default: the one in the spindle)."""
        tool = self.current_tool if tool is None else tool
        return self.tool_offsets.get(tool or 0, 0.0)

    def _apply_work_offset(self, offset: tuple[float, ...], index: int | None = None,
                           save: bool = True) -> None:
        """New work offset (Axis Zero, probing, F4, G10; default the active one): show it
        and save it (Tk thread). G10 does not save (save=False): as on the MASSO, it does
        not overwrite the offsets kept from F4, so they come back at the next start."""
        index = self.active_offset if index is None else index
        self.work_offsets[index] = tuple(offset)
        if save:
            try:
                save_work_offset(SETTINGS_FILE, self.work_offsets[index], index)
            except OSError as exc:
                self.status.set(f"Work offset not saved in {SETTINGS_FILE.name}: {exc}")
        if index == self.active_offset:
            self._work_offset_changed()
        self._refresh_offset_table()

    def select_work_offset(self, index: int) -> None:
        """Make G54 .. G59 the active work offset (probing window; Tk thread)."""
        if self.running or self.jogging:
            self.status.set("Wait until the machine has stopped.")
            return
        self.active_offset = index
        self._save_active_offset()
        self.status.set(f"Work offset {WORK_OFFSET_NAMES[index]} active: machine "
                        f"{format_position(self.work_offset)}.")

    def _save_active_offset(self) -> None:
        """The active offset changed (here or by G54 .. G59 in a program): save and show it."""
        try:
            save_active_offset(SETTINGS_FILE, self.active_offset)
        except OSError as exc:
            self.status.set(f"Work offset not saved in {SETTINGS_FILE.name}: {exc}")
        self._work_offset_changed()

    def _work_offset_changed(self) -> None:
        g92 = " + G92" if any(abs(v) > 1e-9 for v in self.temporary_offset) else ""
        self.top_offset.configure(text=f"Work Offset: {WORK_OFFSET_NAMES[self.active_offset]}{g92}")
        self._refresh_offset_table()
        self.trail = []
        self._show_position(self.position)
        self._refresh_preview()
        if self.probe_window is not None and self.probe_window.winfo_exists():
            self._show_probe_offsets()

    def _home_pressed(self) -> None:
        if self.client is None or self.running or self.jogging:
            return
        self.home_button.configure(bg=YELLOW, fg="#111")
        self.status.set("Keep Home pressed for 3 seconds...")
        self.home_hold_job = self.root.after(HOME_HOLD_MS, self._home_held)

    def _home_released(self) -> None:
        self.home_button.configure(bg=BTN, fg=WHITE)
        if self.home_hold_job is not None:
            self.root.after_cancel(self.home_hold_job)
            self.home_hold_job = None
            self.status.set("Home not started: press and hold Home for 3 seconds.")

    def _home_held(self) -> None:
        self.home_hold_job = None
        self.home_button.configure(bg=BTN, fg=WHITE)
        self.move_home()

    def _probe_radius(self) -> float:
        data = self.tool_data.get(PROBE_TOOL)
        diameter = data.diameter if data and data.diameter > 0 else PROBE_BALL_DIAMETER_MM
        return diameter / 2

    def probe(self) -> None:
        """Probe icon on F3: the Probing window, laid out like the MASSO probing screen."""
        if self.probe_window is not None and self.probe_window.winfo_exists():
            self.probe_window.deiconify()
            self.probe_window.lift()
            return
        self.probe_settings = load_probe_settings(SETTINGS_FILE, self._probe_radius() * 2)
        self.probe_outside = self.probe_settings.outside
        settings = self.probe_settings
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Probing")
        win.transient(self.root)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        self.probe_window = win
        self.probe_vars = {}

        def entry(parent: tk.Misc, key: str, value: float, digits: int = 5, width: int = 11) -> tk.Entry:
            var = tk.StringVar(value=f"{value:.{digits}f}")
            self.probe_vars[key] = var
            return tk.Entry(parent, textvariable=var, width=width, bg="#050a0b", fg=WHITE,
                            insertbackground=WHITE, relief=tk.FLAT, font=F(MONO, 10),
                            highlightthickness=1, highlightbackground=EDGE, highlightcolor=CYAN)

        top = tk.Frame(win, bg=PANEL)
        top.pack(fill="x", padx=12, pady=(10, 0))
        for column in range(4):
            top.grid_columnconfigure(column, weight=1, uniform="probe")
        flat_button(top, "Inside/Outside", self._toggle_probe_mode, font=F(FONT, 9)
                    ).grid(row=1, column=0, sticky="ew", padx=(0, 8), ipady=2)
        for column, (text, key, value) in enumerate((("Probe Diameter", "diameter", settings.diameter),
                                                     ("Probing Feedrate", "feed", settings.feed)), start=1):
            label(top, text, WHITE, 9).grid(row=0, column=column, sticky="w")
            entry(top, key, value).grid(row=1, column=column, sticky="w", padx=(0, 8))
        for column, axis in enumerate(AXES):
            label(top, f"{axis} Offset", WHITE, 9).grid(row=2, column=column, sticky="w", pady=(8, 0))
            entry(top, f"offset_{axis}", settings.offset[column]).grid(row=3, column=column, sticky="w",
                                                                       padx=(0, 8))
        flat_button(top, "Save Settings", self._save_probe_settings, font=F(FONT, 9)
                    ).grid(row=3, column=3, sticky="ew", ipady=2)
        tk.Frame(top, bg=EDGE, height=1).grid(row=4, column=0, columnspan=4, sticky="ew", pady=10)
        offsets = tk.Frame(top, bg=PANEL)
        offsets.grid(row=5, column=0, columnspan=4, sticky="ew")
        # the work offset the probing results go to (it becomes the active one)
        self.probe_offset_buttons = []
        for column, name in enumerate(WORK_OFFSET_NAMES[:6]):
            offsets.grid_columnconfigure(column, weight=1, uniform="g5x")
            button = flat_button(offsets, name, lambda i=column: self.select_work_offset(i), font=F(FONT, 9))
            button.grid(row=0, column=column, sticky="ew", padx=3, ipady=1)
            self.probe_offset_buttons.append(button)
        self._show_probe_offsets()
        for column, axis in enumerate(AXES):
            label(top, f"{axis} Position", WHITE, 9).grid(row=6, column=column, sticky="w", pady=(10, 0))
            entry(top, f"position_{axis}", settings.position[column], 2
                  ).grid(row=7, column=column, sticky="w", padx=(0, 8))

        middle = tk.Frame(win, bg=PANEL)
        middle.pack(fill="x", padx=12, pady=(6, 0))
        left = tk.Frame(middle, bg=PANEL)
        left.pack(side="left", fill="y")
        size = round(PROBE_CIRCLE_PX * _font_scale)
        circle = tk.Canvas(left, width=size, height=size, bg=PANEL, highlightthickness=0, cursor="hand2")
        circle.pack(side="top", pady=(round(135 * _font_scale), 4))
        circle.bind("<Button-1>", lambda _e: self.start_probe_cycle(None))
        circle.bind("<Enter>", lambda _e: self.probe_hint.set(describe(None, self.probe_outside)))
        circle.bind("<Leave>", lambda _e: self.probe_hint.set(""))
        self.probe_circle = circle
        self.probe_circle_text = label(left, "", MUTED, 9)
        self.probe_circle_text.pack(side="top")
        boss = tk.Frame(left, bg=PANEL)  # outside only: the boss cycle needs a size and a depth
        for row, (text, key, value) in enumerate((("Boss Size", "boss_size", settings.boss_size),
                                                  ("Probe Depth", "depth", settings.depth))):
            label(boss, text, WHITE, 9).grid(row=row * 2, column=0, sticky="w", pady=(4, 0))
            entry(boss, key, value, 3, 8).grid(row=row * 2 + 1, column=0, sticky="w")
        self.probe_boss_fields = boss

        grid_size = round(PROBE_GRID_PX * _font_scale)
        canvas = tk.Canvas(middle, width=grid_size, height=grid_size, bg=PANEL, highlightthickness=0,
                           cursor="hand2")
        canvas.pack(side="right")
        canvas.bind("<Button-1>", self._probe_grid_click)
        canvas.bind("<Motion>", self._probe_grid_hover)
        canvas.bind("<Leave>", lambda _e: self.probe_hint.set(""))
        self.probe_canvas = canvas
        # outside corner distances: the field on a top/bottom side is the corner's X
        # distance, the one on a left/right side its Y distance
        self.probe_distance_items = []
        for corner, name in CORNER_KEYS.items():
            sx, sy = corner
            dx, dy = settings.corner_distances[corner]
            for key, value, (x, y) in ((f"{name}_x", dx, (160 + sx * 48, 160 - sy * 118)),
                                       (f"{name}_y", dy, (160 + sx * 120, 160 - sy * 45))):
                field = entry(canvas, key, value, 3, 7)
                self.probe_distance_items.append(
                    canvas.create_window(round(x * _font_scale), round(y * _font_scale), window=field))

        bottom = tk.Frame(win, bg=PANEL)
        bottom.pack(fill="x", padx=12, pady=(4, 0))
        label(bottom, "All values in millimeters", CYAN, 9).pack(side="left")
        flat_button(bottom, "Exit Probing", win.withdraw, font=F(FONT, 9), width=12
                    ).pack(side="right", ipady=2)
        self.probe_hint = tk.StringVar(value="")
        label(win, "", MUTED, 9, textvariable=self.probe_hint, justify="left",
              wraplength=round(380 * _font_scale)).pack(fill="x", padx=12, pady=(6, 0))
        label(win, "", WHITE, 10, textvariable=self.probe_result, justify="left",
              wraplength=round(380 * _font_scale)).pack(fill="x", padx=12, pady=(4, 10))
        self._draw_probe_window()

    def _show_probe_offsets(self) -> None:
        for index, button in enumerate(self.probe_offset_buttons):
            button.configure(bg=TAB_ACTIVE if index == self.active_offset else BTN)

    def _toggle_probe_mode(self) -> None:
        if self.probing:
            return
        self.probe_outside = not self.probe_outside
        self._draw_probe_window()

    def _draw_probe_window(self) -> None:
        """Draw the circle and the 3 x 3 grid of the mode (inside: a pocket, outside: a
        part) with the red start dots and the probing paths."""
        k = _font_scale
        outside = self.probe_outside
        circle = self.probe_circle
        circle.delete("all")
        size = PROBE_CIRCLE_PX

        def c(*points: float) -> list[int]:
            return [round(p * k) for p in points]

        active = self.probe_cell if self.probing else "none"
        circle.create_rectangle(*c(1, 1, size - 1, size - 1), fill="#1c2b2d", outline="#050a0b", width=2)
        circle.create_oval(*c(12, 12, size - 12, size - 12), outline=CUT, width=2)
        dot = GREEN if active is None else RED
        if outside:
            for x, y in ((5, size / 2), (size - 5, size / 2), (size / 2, 5), (size / 2, size - 5)):
                circle.create_oval(*c(x - 3, y - 3, x + 3, y + 3), fill=dot, outline="")
        circle.create_oval(*c(size / 2 - 4, size / 2 - 4, size / 2 + 4, size / 2 + 4), fill=dot, outline="")
        self.probe_circle_text.configure(text="Boss centre" if outside else "Bore centre")
        if outside:
            self.probe_boss_fields.pack(side="top", anchor="w")
        else:
            self.probe_boss_fields.pack_forget()

        canvas = self.probe_canvas
        canvas.delete("drawing")
        tag = ("drawing",)
        for row in range(3):
            for column in range(3):
                x0, y0 = PROBE_GRID0 + column * PROBE_CELL, PROBE_GRID0 + row * PROBE_CELL
                canvas.create_rectangle(*c(x0, y0, x0 + PROBE_CELL, y0 + PROBE_CELL), fill="#1c2b2d",
                                        outline="#050a0b", width=2, tags=tag)
        wall = 53 if outside else 65  # half the yellow outline: part or pocket
        canvas.create_rectangle(*c(160 - wall, 160 - wall, 160 + wall, 160 + wall), outline=CUT,
                                width=2, tags=tag)

        def path(*points: float) -> None:
            canvas.create_line(*c(*points), fill=WHITE, dash=(2, 2), arrow=tk.LAST,
                               arrowshape=(5, 6, 3), tags=tag)

        dots: dict[tuple[int, int], tuple[float, float]] = {(0, 0): (160, 160)}
        for sx, sy in ((-1, 0), (1, 0), (0, 1), (0, -1)):
            if outside:  # beside the part, touching towards it
                x, y = 160 + sx * 65, 160 - sy * 65
            else:  # in the pocket, touching the wall
                x, y = 160 + sx * 42, 160 - sy * 42
                path(x + sx * 5, y - sy * 5, 160 + sx * 62, 160 - sy * 62)
            dots[(sx, sy)] = (x, y)
        for corner in CORNERS:
            sx, sy = corner
            if outside:  # beside the first side, then round the corner (clockwise)
                ox, oy = 160 + sx * 65, 160 - sy * 65
                if outside_corner_order(corner)[0] == 0:
                    x, y = ox, 160 - sy * 40
                    path(x, y - sy * 5, ox, oy, 160 + sx * 40, oy)
                else:
                    x, y = 160 + sx * 40, oy
                    path(x + sx * 5, y, ox, oy, ox, 160 - sy * 40)
            else:  # in the pocket corner: X wall, then Y wall
                x, y = 160 + sx * 42, 160 - sy * 42
                path(x + sx * 5, y, 160 + sx * 62, y)
                path(x, y - sy * 5, x, 160 - sy * 62)
            dots[corner] = (x, y)
        for cell, (x, y) in dots.items():
            canvas.create_oval(*c(x - 4, y - 4, x + 4, y + 4), fill=GREEN if cell == active else RED,
                               outline="", tags=tag)
        for item in self.probe_distance_items:
            canvas.itemconfigure(item, state=tk.NORMAL if outside else tk.HIDDEN)

    def _probe_cell_at(self, event: tk.Event) -> tuple[int, int] | None:
        """The grid cell under the mouse: (sx, sy), sx -1 left .. +1 right, sy +1 top."""
        x, y = event.x / _font_scale, event.y / _font_scale
        end = PROBE_GRID0 + 3 * PROBE_CELL
        if not (PROBE_GRID0 - 6 <= x <= end + 6 and PROBE_GRID0 - 6 <= y <= end + 6):
            return None
        column = min(2, max(0, int((x - PROBE_GRID0) // PROBE_CELL)))
        row = min(2, max(0, int((y - PROBE_GRID0) // PROBE_CELL)))
        return column - 1, 1 - row

    def _probe_grid_click(self, event: tk.Event) -> None:
        cell = self._probe_cell_at(event)
        if cell is not None:
            self.start_probe_cycle(cell)

    def _probe_grid_hover(self, event: tk.Event) -> None:
        cell = self._probe_cell_at(event)
        self.probe_hint.set("" if cell is None else describe(cell, self.probe_outside))

    def _probe_settings_from_window(self) -> ProbeSettings:
        """The values in the window. Raises ValueError naming a field that is not a number."""
        names = {"diameter": "Probe Diameter", "feed": "Probing Feedrate", "boss_size": "Boss Size",
                 "depth": "Probe Depth"}

        def value(key: str) -> float:
            try:
                return float(self.probe_vars[key].get().replace(",", "."))
            except ValueError:
                name = names.get(key) or key.replace("_", " ").replace("offset", "Offset").replace(
                    "position", "Position")
                raise ValueError(f"{name} must be a number.") from None

        settings = ProbeSettings(
            diameter=value("diameter"), feed=value("feed"),
            offset=tuple(value(f"offset_{a}") for a in AXES),  # type: ignore[arg-type]
            position=tuple(value(f"position_{a}") for a in AXES),  # type: ignore[arg-type]
            outside=self.probe_outside,
            corner_distances={corner: (value(f"{name}_x"), value(f"{name}_y"))
                              for corner, name in CORNER_KEYS.items()},
            boss_size=value("boss_size"), depth=value("depth"))
        settings.check()
        return settings

    def _save_probe_settings(self) -> None:
        try:
            settings = self._probe_settings_from_window()
            save_probe_settings(SETTINGS_FILE, settings)
        except (OSError, ValueError) as exc:
            self.probe_result.set(f"Not saved: {exc}")
            return
        self.probe_settings = settings
        self.probe_result.set(f"Probing settings saved in {SETTINGS_FILE.name}.")

    def start_probe_cycle(self, cell: tuple[int, int] | None) -> None:
        """Start the cycle of a grid cell (None = the circle). While a cycle runs, a
        click on any cycle stops it (like MASSO)."""
        if self.probing:
            self.stop_event.set()
            self.probe_result.set("Probing stopped.")
            return
        if self.client is None:
            self.probe_result.set("Connect SolidCraft first (F1 SETUP).")
            return
        if self.running or self.jogging:
            self.probe_result.set("Wait until the machine has stopped.")
            return
        if self.current_tool != PROBE_TOOL:
            self.probe_result.set(f"Load the probe first: T{PROBE_TOOL} M6 (MDI) or F4 TOOLS.")
            return
        try:
            settings = self._probe_settings_from_window()
        except ValueError as exc:
            self.probe_result.set(str(exc))
            return
        self.probe_settings = settings
        self.running = True
        self.probing = True
        self.probe_cell = cell
        self.stop_event.clear()
        self.hold_event.clear()
        self._update_controls()
        self._draw_probe_window()
        self.probe_result.set("Probing... (click a cycle again to stop)")
        self.status.set("Probing cycle started...")
        threading.Thread(target=self._probe_cycle, args=(cell, settings), daemon=True).start()

    def _probe_cycle(self, cell: tuple[int, int] | None, settings: ProbeSettings) -> None:
        """Run a probing cycle in machine coordinates (worker thread)."""
        try:
            result = run_cycle(_ProbeDriver(self, settings.feed), cell, settings)
            for axis, surface in result.surfaces.items():
                self._ui(self._set_work_axis, axis, offset_from_surface(surface, axis, settings))
            names = ", ".join(f"{AXES[a]}{settings.position[a]:g}" for a in sorted(result.surfaces))
            message = (f"Probing done. {result.text}. {WORK_OFFSET_NAMES[self.active_offset]} set: "
                       f"it is now {names}.")
        except ProbeContact as contact:
            message = f"Probing stopped: unexpected contact, {contact}."
        except (OSError, RuntimeError, ValueError) as exc:
            message = f"Probing stopped: {exc}"
        self._ui(self._probe_done, message)

    def _probe_done(self, message: str) -> None:
        self.probing = False
        self.probe_result.set(message)
        if self.probe_window is not None and self.probe_window.winfo_exists():
            self._draw_probe_window()
        self._program_done(message)

    def _move_machine(self, target: tuple[float, ...], feed: float, probing: bool = False) -> bool:
        """Move straight to a machine position. With probing, a touch ends the move and
        True is returned; otherwise a touch raises ProbeContact (a collision)."""
        for index, (low, high) in enumerate(self.axis_limits[:len(AXES)]):
            if not low - 1e-6 <= target[index] <= high + 1e-6:
                raise RuntimeError(f"{AXES[index]}{target[index]:+.3f} mm is outside the travel "
                                   f"{low:g} to {high:g} mm.")
        try:
            self._execute_move(Move(0, self.position, tuple(target), feed, False),
                               (0.0,) * len(self.position))
        except ProbeContact as contact:
            self.last_contact_parts = contact.parts
            if probing:
                return True
            raise
        if self.stop_event.is_set():
            raise RuntimeError("stopped (E-STOP).")
        return False

    def _move_axis(self, axis: int, value: float, feed: float | None = None) -> None:
        target = list(self.position)
        target[axis] = value
        self._move_machine(tuple(target), feed or self.settings.rapid_feed)

    def _touch(self, axis: int, direction: int, search: float,
               slow_feed: float = PROBE_SLOW_FEED, fast_feed: float = PROBE_FAST_FEED) -> float:
        """Touch a surface along one axis: fast, back off, slow. Returns the machine
        position of the probe centre at the touch and backs off again."""
        low, high = self.axis_limits[axis]
        start = self.position[axis]
        end = min(high, max(low, start + direction * search))
        target = list(self.position)
        target[axis] = end
        if not self._move_machine(tuple(target), fast_feed, probing=True):
            raise RuntimeError(f"no contact within {abs(end - start):.1f} mm moving "
                               f"{AXES[axis]}{'+' if direction > 0 else '-'}.")
        self._move_axis(axis, self.position[axis] - direction * PROBE_BACKOFF_MM, fast_feed)
        target = list(self.position)
        target[axis] = min(high, max(low, self.position[axis] + direction * 2 * PROBE_BACKOFF_MM))
        if not self._move_machine(tuple(target), slow_feed, probing=True):
            raise RuntimeError("the second (slow) touch found no surface.")
        found = self.position[axis]
        self._ui(self.probe_result.set, f"Touched at machine {AXES[axis]}{found:+.3f}")
        self._move_axis(axis, min(high, max(low, found - direction * PROBE_RETRACT_MM)))
        return found

    # --- NC program files ----------------------------------------------------

    def _editor_text(self) -> str:
        return self.editor.get("1.0", "end-1c")

    def _is_dirty(self) -> bool:
        return self._editor_text() != self.saved_text

    def _on_editor_modified(self, _event: tk.Event | None = None) -> None:
        if not self.editor.edit_modified():
            return
        self.editor.edit_modified(False)  # re-arm the <<Modified>> event
        self.editor.tag_remove("current", "1.0", tk.END)
        self.start_line = None
        self.current_line = None
        self._update_line_numbers()
        self._update_title()
        self._update_controls()
        self._schedule_preview()

    def _update_title(self) -> None:
        name = self.nc_path.name if self.nc_path else "New program"
        self.nc_file_text.set(f"{name} *" if self._is_dirty() else name)

    def _update_line_numbers(self) -> None:
        count = int(self.editor.index("end-1c").split(".")[0])
        self.line_numbers.configure(state=tk.NORMAL, width=max(3, len(str(count))) + 1)
        self.line_numbers.delete("1.0", tk.END)
        self.line_numbers.insert("1.0", "\n".join(f"{n:>3}" for n in range(1, count + 1)))
        self.line_numbers.configure(state=tk.DISABLED)
        self.line_numbers.yview_moveto(self.editor.yview()[0])

    def _on_editor_scrolled(self, first: str, last: str) -> None:
        self.y_scrollbar.set(first, last)
        self.line_numbers.yview_moveto(float(first))

    def _scroll_editor(self, *args: Any) -> None:
        self.editor.yview(*args)

    def _refresh_file_list(self) -> None:
        """Read nc_programms\\ again (at start, after Save and whenever F6 is shown),
        keeping the selected file selected and the list's scroll position."""
        selection = self.file_list.curselection()
        selected = self.file_paths[selection[0]] if selection and getattr(self, "file_paths", None) else None
        top = self.file_list.yview()[0]
        patterns = ("*.nc", "*.ngc", "*.tap", "*.gcode")
        self.file_paths = list_nc_programs(PROGRAMS_DIR, patterns)
        self.file_list.delete(0, tk.END)
        for path in self.file_paths:
            self.file_list.insert(tk.END, path.relative_to(PROGRAMS_DIR).as_posix())
        self.file_list.yview_moveto(top)
        if selected in self.file_paths:
            index = self.file_paths.index(selected)
            self.file_list.selection_set(index)
            self.file_list.activate(index)

    def load_selected_file(self) -> None:
        selection = self.file_list.curselection()
        if not selection:
            self.status.set("Select a file in the list first.")
            return
        self._load_file(self.file_paths[selection[0]])

    def _confirm_discard_changes(self) -> bool:
        if not self._is_dirty():
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved NC program",
            f"Save changes to {self.nc_path.name if self.nc_path else 'the new program'}?",
            parent=self.root,
        )
        if answer is None:
            return False
        return self.save_nc_file() if answer else True

    def open_nc_file(self) -> None:
        if self.running:
            return
        selected = filedialog.askopenfilename(parent=self.root, title="Open NC program",
                                              initialdir=PROGRAMS_DIR, filetypes=NC_FILETYPES)
        if selected:
            self._load_file(Path(selected))

    def _load_file(self, path: Path) -> None:
        if self.running or not self._confirm_discard_changes():
            return
        try:
            text = "\n".join(read_nc_program(path))
        except OSError as exc:
            self.status.set(f"Could not read {path.name}: {exc}")
            return
        self._set_program(path, text)
        self.status.set(f"Loaded {path.name}: {text.count(chr(10)) + 1} lines. Press Cycle Start.")
        self.show_page("F2")

    def new_nc_file(self) -> None:
        if self.running or not self._confirm_discard_changes():
            return
        self._set_program(None, "")
        self.status.set("New program.")

    def clear_nc_file(self) -> None:
        """Clear on F6: unload the program without saving it (no question; the file on
        disk stays as it was)."""
        if self.running:
            return
        name = self.nc_path.name if self.nc_path else "the new program"
        changed = self._is_dirty()
        self._set_program(None, "")
        self._highlight_line(None)
        self.trail = []
        self._draw_view()
        self.status.set(f"Cleared {name}" + (": changes not saved." if changed else "."))

    def _set_program(self, path: Path | None, text: str) -> None:
        self.nc_path = path
        self.saved_text = text
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", text)
        self.editor.edit_reset()
        self._on_editor_modified()
        self._refresh_preview()

    def save_nc_file(self) -> bool:
        if self.nc_path is None:
            return self.save_nc_file_as()
        return self._write_nc_file(self.nc_path)

    def save_nc_file_as(self) -> bool:
        selected = filedialog.asksaveasfilename(
            parent=self.root, title="Save NC program as",
            initialdir=self.nc_path.parent if self.nc_path else PROGRAMS_DIR,
            initialfile=self.nc_path.name if self.nc_path else "program.nc",
            defaultextension=".nc", filetypes=NC_FILETYPES,
        )
        if not selected:
            return False
        return self._write_nc_file(Path(selected))

    def _write_nc_file(self, path: Path) -> bool:
        text = self._editor_text()
        try:
            path.write_text(text + "\n" if text and not text.endswith("\n") else text, encoding="utf-8")
        except OSError as exc:
            self.status.set(f"Could not save {path.name}: {exc}")
            return False
        self.nc_path = path
        self.saved_text = text
        self._update_title()
        self._refresh_file_list()
        self.status.set(f"Saved {path.name}.")
        return True

    def _ctrl_s(self, _event: tk.Event) -> str:
        if self.root.focus_get() is self.editor:
            if not self.running:
                self.save_nc_file()
        else:
            self.cycle_start()
        return "break"

    def _highlight_line(self, line: int | None) -> None:
        self.current_line = line
        for text in (self.editor, self.gcode_view):
            text.tag_remove("current", "1.0", tk.END)
            if line:
                text.tag_add("current", f"{line}.0", f"{line}.end+1c")
                text.see(f"{line}.0")

    # --- Machine buttons -----------------------------------------------------

    def _compile(self, lines: list[str], start: tuple[float, ...],
                 modal_log: dict[int, ModalState], **resume: Any) -> list[Step]:
        """Compile from start (machine position) with the machine's offsets, travel,
        home, parking and tools. Lines the MASSO would skip go into resume["skipped"]."""
        return compile_program(
            lines, start, self.axis_limits[:len(start)],
            rapid_feed=self.settings.rapid_feed,
            default_feed=self.settings.default_feed,
            available_tools=set(self.tools) if self.client else None,
            start_tool=self.current_tool,
            modal_log=modal_log,
            work_offsets=self.work_offsets,
            active_offset=self.active_offset,
            temporary_offset=self.temporary_offset,
            home=self._home(),
            parking=self._parking(),
            tool_diameters={number: data.diameter for number, data in self.tool_data.items()},
            tool_offsets=self.tool_offsets,
            **resume,
        )

    def _expand(self, lines: list[str]) -> tuple[list[str], list[int]]:
        """The program with its M98 sub-programs (from the program's folder) inserted,
        and per line the editor line it belongs to."""
        folder = self.nc_path.parent if self.nc_path is not None else PROGRAMS_DIR
        return expand_subprograms(lines, folder)

    def _editor_line(self, line: int | None) -> int | None:
        """The editor line of a line of the running (expanded) program."""
        if line and self.line_origin and line <= len(self.line_origin):
            return self.line_origin[line - 1]
        return line

    @staticmethod
    def _skipped_text(skipped: list[NcError], origin: list[int]) -> str:
        """'Line 3 skipped (...)' or 'Lines 3, 7 skipped (first: ...)', in editor lines."""
        if not skipped:
            return ""
        numbers = sorted({origin[e.line - 1] if e.line <= len(origin) else e.line for e in skipped})
        shown = ", ".join(str(n) for n in numbers[:8]) + (" ..." if len(numbers) > 8 else "")
        first = skipped[0]
        return (f"{'Line' if len(numbers) == 1 else 'Lines'} {shown} skipped as on the MASSO "
                f"(line {numbers[0]}: {first.reason})")

    def cycle_start(self) -> None:
        if self.client is None or self.jogging:
            return
        if self.running:
            if self.hold_event.is_set():
                self.hold_event.clear()
                self.status.set("Cycle resumed.")
                self._update_controls()
            return
        lines = self._editor_text().splitlines()
        if not any(line.strip() for line in lines):
            self.status.set("No program loaded: use F6 LOAD FILE.")
            return
        modal_log: dict[int, ModalState] = {}
        skipped: list[NcError] = []
        flat, origin = self._expand(lines)
        try:
            steps = self._compile(flat, self.position, modal_log, skipped=skipped)
        except NcError as exc:  # NcAlarm
            self._highlight_line(origin[exc.line - 1] if exc.line <= len(origin) else exc.line)
            self.status.set(f"Program not started. {exc}")
            return
        for error in skipped:
            log.info("skipped %s", error)
        self.line_origin = origin
        what = "Program"
        if self.start_line:
            first = next((i for i, o in enumerate(origin, start=1) if o == self.start_line), self.start_line)
            steps = self._steps_from_line(steps, modal_log, first)
            what = f"Program from line {self.start_line}"
            self.start_line = None
        self.run_modal = modal_log
        self.run_program = (flat, modal_log)
        self.program_touches = []
        self.trail = [self._work()[:2]]
        self._draw_view()
        self._start_motion(steps, what, count_job=True)
        note = self._skipped_text(skipped, origin)
        if note:
            self.status.set(f"{what} started. {note}.")

    def _steps_from_line(self, steps: list[Step], modal_log: dict[int, ModalState],
                         line: int) -> list[Step]:
        """Steps from the first block at or after line, with an approach from here:
        Z up to the tool change height, the right tool, X/Y over the start, Z down."""
        rest = [s for s in steps if s.line >= line]
        before = [n for n in modal_log if n < line]
        tool = modal_log[max(before)].tool if before else self.current_tool
        start = next((s.start for s in rest if isinstance(s, (Move, Arc))), None)
        approach: list[Step] = []
        # G10, G92 and G54 .. G59 before the start line still apply (the steps are
        # machine positions, so they only change what the DRO shows).
        for step in steps:
            if step.line >= line:
                break
            if isinstance(step, (SetWorkOffset, SelectWorkOffset, SetTemporaryOffset)):
                approach.append(step)
        safe_z = self.settings.home_z
        here = tuple(self.position)
        if start is not None and start != here:
            approach += home_moves(here, (here[0], here[1], safe_z), self.settings.rapid_feed)
            here = (here[0], here[1], safe_z, *here[3:])
        if tool is not None and tool != self.current_tool:
            approach.append(ToolChange(0, tool))
        if start is not None and start != here:
            # A/B turn at the safe height, then X/Y over the start, then Z down.
            turned = (here[0], here[1], safe_z, *start[3:])
            above = (start[0], start[1], safe_z, *start[3:])
            approach += [Move(0, here, turned, self.settings.rapid_feed, True),
                         Move(0, turned, above, self.settings.rapid_feed, True),
                         Move(0, above, start, self.settings.rapid_feed, True)]
            approach = [m for m in approach if not isinstance(m, Move) or m.start != m.end]
        return approach + rest

    def feed_hold(self) -> None:
        if self.running and not self.hold_event.is_set():
            self.hold_event.set()
            self.status.set("Feedhold: motion paused. Press Cycle Start to continue.")
            self._update_controls()

    def stop_program(self) -> None:
        if self.jogging:
            self.jog_abort.set()
            self.status.set("E-STOP: jog stopped.")
        if self.running:
            self.stop_event.set()
            self.hold_event.clear()
            self.status.set("E-STOP: stopping...")

    def rewind(self) -> None:
        if self.running:
            return
        self.start_line = None
        self._highlight_line(None)
        self.gcode_view.see("1.0")
        self.editor.see("1.0")
        self.trail = []
        self._draw_view()
        self.status.set("Rewound to the start of the program.")

    def _click_program_line(self, event: tk.Event) -> str:
        """A click in the program view on F2 makes that line the current line (Teach)."""
        if not self.running:
            line = int(self.gcode_view.index(f"@{event.x},{event.y}").split(".")[0])
            if line <= len(self._editor_text().splitlines()):
                self._highlight_line(line)
                self.status.set(f"Line {line} selected: Teach Position puts the current position into it.")
        return "break"

    def teach_position(self) -> None:
        """Teach Position on F2: the current work position into the program. A program
        loaded from a file: into the current line (its X Y Z (A B) are replaced). A new
        program: a G01 line after the current line (the first Teach creates the program)."""
        if self.client is None or self.jogging or (self.running and not self.block_paused):
            return
        work = self._work()
        values = {axis: work[index] for index, axis in enumerate(ALL_AXES) if self._has_axis(index)}
        lines = self._editor_text().splitlines()
        if self.running:
            self._teach_in_block_pause(lines, values)
            return
        if not any(line.strip() for line in lines):
            lines = new_program(values, WORK_OFFSET_NAMES[self.active_offset], self.current_tool,
                                self.settings.default_feed)
            line = next(i for i, text in enumerate(lines, start=1) if text.startswith("G01"))
            message = f"New program taught: line {line}. Move the machine and Teach again to add lines."
        elif self.nc_path is None:
            line = append_line(lines, self.current_line)
            lines.insert(line - 1, taught_line(values))
            message = f"Line {line} taught."
        else:
            line = self.current_line
            if not line or line > len(lines):
                self.status.set("Select the line to teach first: click it in the program view "
                                "(or Jump to Line).")
                return
            new = substitute_coordinates(lines[line - 1], values)
            if new is None:  # no coordinates to replace: a new line after it
                line += 1
                lines.insert(line - 1, taught_line(values))
                message = f"Line {line - 1} has no coordinates: line {line} taught after it."
            else:
                lines[line - 1] = new
                message = f"Line {line} taught: {new.strip()}"
        self._set_editor_lines(lines)
        self.start_line = None
        self.current_line = line
        self._update_controls()
        self._refresh_preview()
        self._highlight_line(line)
        self.status.set(message + " Save it on F6.")

    def _set_editor_lines(self, lines: list[str]) -> None:
        state = self.editor.cget("state")
        self.editor.configure(state=tk.NORMAL)  # disabled while a program runs
        self.editor.delete("1.0", tk.END)
        self.editor.insert("1.0", "\n".join(lines))
        self.editor.edit_modified(False)
        self.editor.configure(state=state)
        self._update_line_numbers()
        self._update_title()

    def _teach_in_block_pause(self, lines: list[str], values: dict[str, float]) -> None:
        """Single block pause: the highlighted line (the one just run) gets the current
        position. Cycle Start goes on from here with the lines after it."""
        line = self.current_line
        if not line or line > len(lines):
            self.status.set("No line to teach: the highlighted line is the one just run.")
            return
        if self.line_origin and self.line_origin != list(range(1, len(self.line_origin) + 1)):
            self.status.set("Teach in a pause is not possible in a program with sub-programs (M98).")
            return
        state = self.run_modal.get(line)
        new = substitute_coordinates(lines[line - 1], values)
        if new is None:  # no coordinates: a G01 line after it, which counts as run
            line += 1
            lines.insert(line - 1, taught_line(values))
            if state is not None:
                state = replace_fields(state, motion=1)
            message = f"Line {line} taught after line {line - 1}."
        else:
            lines[line - 1] = new
            message = f"Line {line} taught: {new.strip()}"
        self._set_editor_lines(lines)
        self.taught_resume = (lines, line, state)
        self._highlight_line(line)
        self._show_gcode(lines)
        self.status.set(f"{message} Cycle Start goes on from here. Save the program on F6.")

    def jump_to_line(self) -> None:
        if self.running:
            return
        count = len(self._editor_text().splitlines())
        line = simpledialog.askinteger("Jump to Line", f"Start the program at line (1-{count}):",
                                       parent=self.root, minvalue=1, maxvalue=max(1, count))
        if line:
            self.start_line = line
            self._highlight_line(line)
            self.status.set(f"Next Cycle Start runs from line {line} (Z up, tool, X/Y, then down).")

    def toggle_single_block(self) -> None:
        self.single_block = not self.single_block
        self._update_controls()

    def toggle_optional_stop(self) -> None:
        """Optional Stop (Ctrl+O, as on the MASSO): M01 stops the program only when on."""
        self.optional_stop = not self.optional_stop
        self._update_controls()
        self.status.set(f"Optional Stop {'on: M01 stops' if self.optional_stop else 'off: M01 is passed'}.")

    def toggle_coolant(self) -> None:
        if self.running:
            return
        self.manual_coolant = not self.manual_coolant
        self._show_machine_state()

    def set_spindle(self, direction: str) -> None:
        if self.running:
            return
        self.manual_spindle = direction
        self._show_machine_state()

    def go_to_work_origin(self) -> None:
        if self.client is None or self.running:
            return
        target = (self.effective_offset[0], self.effective_offset[1], self.settings.home_z,
                  *self.position[len(AXES):])  # machine; A/B stay
        if all(abs(a - b) < 1e-9 for a, b in zip(target, self.position)):
            self.status.set("Already at the work origin.")
            return
        self._start_motion(home_moves(self.position, target, self.settings.rapid_feed), "Go to work origin")

    def move_home(self) -> None:
        if self.client is None or self.running:
            return
        home = self._home()
        if all(abs(h - p) < 1e-9 for h, p in zip(home, self.position)):
            self.status.set(f"Already at home {format_position(home)} mm.")
            return
        self._start_motion(home_moves(self.position, home, self.settings.rapid_feed), "Homing")

    def _home(self) -> tuple[float, ...]:
        # A and B home at machine 0
        return (self.settings.home_x, self.settings.home_y, self.settings.home_z, 0.0, 0.0)

    def toggle_mdi(self) -> None:
        if self.mdi_frame.winfo_ismapped():
            self.mdi_frame.grid_remove()
        else:
            self.mdi_frame.grid(row=1, column=0, sticky="ew")
            self.show_page("F2")
            self.mdi_entry.focus_set()

    def _mdi_recall(self, direction: int) -> str:
        if self.mdi_history:
            self.mdi_index = min(len(self.mdi_history), max(0, self.mdi_index + direction))
            self.mdi_entry.delete(0, tk.END)
            if self.mdi_index < len(self.mdi_history):
                self.mdi_entry.insert(0, self.mdi_history[self.mdi_index])
        return "break"

    def run_mdi(self) -> None:
        command = self.mdi_entry.get().strip()
        if not command or self.client is None or self.running:
            return
        self.mdi_history = (self.mdi_history + [command])[-MDI_HISTORY:]
        self.mdi_index = len(self.mdi_history)
        if self._run_lines([command], "MDI"):
            self.mdi_entry.delete(0, tk.END)

    def _run_lines(self, lines: list[str], what: str) -> bool:
        modal_log: dict[int, ModalState] = {}
        skipped: list[NcError] = []
        flat, _origin = expand_subprograms(lines, PROGRAMS_DIR)
        try:
            steps = self._compile(flat, self.position, modal_log, skipped=skipped)
        except NcError as exc:
            self.status.set(f"{what}: {exc.reason}")
            return False
        if skipped and not steps:
            self.status.set(f"{what}: skipped as on the MASSO ({skipped[0].reason})")
            return True
        self.run_modal = {}
        self.line_origin = []
        self.run_program = (flat, modal_log)
        self.program_touches = []
        if modal_log:
            self.modal = modal_log[max(modal_log)]
        self._start_motion(steps, what)
        return True

    def _on_override(self, value: str) -> None:
        self.override = float(value) / 100.0
        self._show_feed(self._current_feed)

    def _set_override(self, percent: int) -> None:
        self.override_value.set(percent)
        self._on_override(str(percent))

    def _reset_override(self) -> None:
        self._set_override(100)

    # --- Running -------------------------------------------------------------

    _current_feed = 0.0

    def _start_motion(self, steps: list[Step], what: str, count_job: bool = False,
                      offset: tuple[float, ...] = (0.0,) * len(ALL_AXES)) -> None:
        """Run steps on a worker thread. Their coordinates plus offset are machine
        positions (offset = the G54 work offset for programs, 0 for Home)."""
        if self.jogging:
            self.status.set("Wait until the jog move has finished.")
            return
        self.running = True
        self.stop_event.clear()
        self.hold_event.clear()
        self._update_controls()
        self.status.set(f"{what} started...")
        threading.Thread(target=self._execute, args=(steps, what, count_job, offset),
                         daemon=True).start()

    def _on_step(self, step: Step, where: str, text: str) -> None:
        if step.line:
            self._highlight_line(self._editor_line(step.line))
            modal = self.run_modal.get(step.line)
            if modal is not None:
                self.modal = modal
        if isinstance(step, (Move, Arc)):
            self._current_feed = step.feed
            self._show_feed(step.feed)
        self._show_machine_state()
        self.status.set(f"{where}: {text}")

    def _wait_while_held(self) -> None:
        """Wait in Feedhold (worker thread). The machine may be dragged in CAD meanwhile
        (the DRO follows it): Cycle Start then first goes back to where it was held."""
        held_at = tuple(self.position)
        while self.hold_event.is_set() and not self.stop_event.is_set():
            self.stop_event.wait(0.05)
        if not self.stop_event.is_set() and self.taught_resume is None:
            self._return_to_hold_position(held_at)

    def _rest_after_teach(self) -> list[Step]:
        """After Teach in a single block pause (worker thread): the program after the
        taught line, compiled from where the machine is now."""
        lines, line, state = self.taught_resume
        self.taught_resume = None
        self.position = self._model_position_now()
        log: dict[int, ModalState] = {}
        try:
            rest = self._compile(lines, self.position, log, first_line=line + 1, initial_state=state)
        except NcError as exc:
            raise RuntimeError(f"after Teach: {exc}") from exc
        self.run_modal = {n: m for n, m in self.run_modal.items() if n <= line} | log
        if state is not None:
            self.run_modal[line] = state
        self.run_program = (lines, self.run_modal)
        self.line_origin = list(range(1, len(lines) + 1))
        return rest

    def _model_position_now(self) -> tuple[float, ...]:
        """The joints as SolidCraft has them now (worker thread); the GUI's position if
        they cannot be read."""
        client = self.client
        if client is None:
            return tuple(self.position)
        try:
            with self.client_lock:
                return read_axis_positions(client.execute("joint.inspect", {}), self.coordinate_index)
        except (OSError, RuntimeError, ValueError):
            return tuple(self.position)

    def _return_to_hold_position(self, held_at: tuple[float, ...]) -> None:
        """After Feedhold: if the machine was moved (dragged in CAD), rapid back to where
        the program stopped, Z up first (as Home), before the program goes on."""
        now = self._model_position_now()
        if all(abs(a - b) < 1e-3 for a, b in zip(now, held_at)):
            return
        self.position = now
        self._ui(self._show_position, now)
        self._ui(self.status.set, f"Back to where Feedhold stopped: machine {format_position(held_at)}.")
        log.info("resume after feedhold: from %s back to %s", format_position(now), format_position(held_at))
        zero = (0.0,) * len(held_at)
        for move in home_moves(now, held_at, self.settings.rapid_feed):
            self._execute_move(move, zero)
            if self.stop_event.is_set():
                return

    def _execute(self, steps: list[Step], what: str, count_job: bool,
                 offset: tuple[float, ...] = ()) -> None:
        """Run the steps (worker thread). Their positions are machine coordinates."""
        zero = (0.0,) * len(self.position)
        runs = 1  # M30 L: how often the program has run
        try:
            last_line: int | None = None
            index = 0
            while index < len(steps):
                step = steps[index]
                index += 1
                if self.stop_event.is_set():
                    break
                if self.single_block and last_line is not None and step.line and step.line != last_line:
                    self.hold_event.set()
                    self.block_paused = True
                    self._ui(self._update_controls)
                    self._ui(self.status.set, f"Single block: press Cycle Start for line "
                                              f"{self._editor_line(step.line)} "
                                              "(or Teach Position for the highlighted line).")
                    self._wait_while_held()
                    self.block_paused = False
                    self._ui(self._update_controls)
                    if self.stop_event.is_set():
                        break
                    if self.taught_resume is not None:
                        rest = self._rest_after_teach()
                        steps = steps[:index - 1] + rest
                        if not rest:
                            break
                        step = steps[index - 1]
                if step.line:
                    last_line = step.line
                where = f"Line {self._editor_line(step.line)}" if step.line else what
                if isinstance(step, Dwell):
                    self._ui(self._on_step, step, where, f"dwell {step.seconds:g} s")
                    self.stop_event.wait(step.seconds)
                elif isinstance(step, SetWorkOffset):
                    # G10: shown, used until the next start, not saved (as on the MASSO)
                    self.work_offsets[step.index] = tuple(step.offset)
                    self._ui(self._on_step, step, where, f"{WORK_OFFSET_NAMES[step.index]} set to "
                                                         f"machine {format_position(step.offset)}")
                    self._ui(self._apply_work_offset, step.offset, step.index, False)
                elif isinstance(step, SelectWorkOffset):
                    self.active_offset = step.index
                    self._ui(self._on_step, step, where, f"work offset {WORK_OFFSET_NAMES[step.index]}")
                    self._ui(self._save_active_offset)
                elif isinstance(step, SetTemporaryOffset):
                    self.temporary_offset = tuple(step.offset) + (0.0,) * (len(ALL_AXES) - len(step.offset))
                    cleared = not any(abs(v) > 1e-9 for v in step.offset)
                    self._ui(self._on_step, step, where, "G92.1: temporary offset cleared" if cleared
                             else f"G92 temporary offset {format_position(step.offset)}")
                    self._ui(self._work_offset_changed)
                elif isinstance(step, ToolChange):
                    new = "no tool" if step.tool == 0 else f"T{step.tool}"
                    old = "?" if self.current_tool is None else (
                        "no tool" if self.current_tool == 0 else f"T{self.current_tool}")
                    self._ui(self._on_step, step, where, f"tool change {old} -> {new}")
                    back = self.position
                    self._change_tool(step.tool)
                    self.stop_event.wait(TOOL_CHANGE_TIME_S)
                    setter = self.settings.tool_setter
                    if (setter is not None and setter.auto_tool_zero and self.tool_setter_occurrence
                            and step.tool not in (0, PROBE_TOOL) and not self.stop_event.is_set()):
                        # MASSO Auto Tool Zero: measure the new tool, apply its length, go
                        # back to the machining position (Z stays up) and continue
                        self._ui(self._on_step, step, where, f"Auto Tool Zero T{step.tool}")
                        try:
                            length, touch_z = self._tool_zero_cycle(step.tool, setter)
                        except ProbeContact as contact:
                            raise RuntimeError(f"Auto Tool Zero: collision, {contact}") from contact
                        except RuntimeError as exc:
                            raise RuntimeError(f"Auto Tool Zero T{step.tool}: {exc}") from exc
                        self._ui(self._tool_length_changed, f"{where}: T{step.tool} measured: "
                                 f"length {length:.3f} mm (touch at machine Z{touch_z:+.3f}).")
                        target = list(self.position)
                        target[0], target[1] = back[0], back[1]
                        self._move_machine(tuple(target), self.settings.rapid_feed)
                        steps = steps[:index] + self._continue_from_here(step.line)
                elif isinstance(step, Message):
                    log.info("%s: MSG %s", where, step.text or "(clear)")
                    if step.screen:
                        self._ui(self._show_message, step.text)
                    self._ui(self._on_step, step, where, f"MSG {step.text}" if step.text else "MSG cleared")
                elif isinstance(step, Pause):
                    if step.optional and not self.optional_stop:
                        continue
                    name = "M01 optional stop" if step.optional else "M00 program stop"
                    self._ui(self._on_step, step, where, f"{name}: press Cycle Start to continue")
                    self.hold_event.set()
                    self._ui(self._update_controls)
                    self._wait_while_held()
                elif isinstance(step, ProgramEnd):
                    if step.repeat != 1 and (step.repeat == 0 or runs < step.repeat) \
                            and self.run_program is not None:
                        runs += 1
                        lines, _log = self.run_program
                        log_new: dict[int, ModalState] = {}
                        steps = self._compile(lines, self.position, log_new)
                        self.run_modal = log_new
                        self.run_program = (lines, log_new)
                        index = 0
                        total = "until stopped" if step.repeat == 0 else f"of {step.repeat}"
                        self._ui(self.status.set, f"M30: run {runs} {total}.")
                        continue
                    self._ui(self._on_step, step, where, "program end")
                    break
                elif isinstance(step, CenterProbe):
                    self._ui(self._on_step, step, where, f"G38.7 centre probing at F{step.feed:g}")
                    rest = self._run_center_probe(step)
                    steps = steps[:index] + rest
                elif isinstance(step, Jump):
                    # G28: the endless axis stands at a whole turn; its counter goes back
                    self._drive(step.end)
                    self.position = tuple(step.end)
                    self._ui(self._show_position, self.position)
                elif isinstance(step, (Move, Arc)):
                    if isinstance(step, Arc):
                        turn = "CCW" if step.sweep > 0 else "CW"
                        shape = "helix" if step.end[step.plane[2]] != step.start[step.plane[2]] else "arc"
                        turns = f" x{step.turns:g}" if step.turns > 1 + 1e-9 else ""
                        kind = f"{shape} {turn}{turns} R{step.radius:g}"
                    else:
                        kind = "rapid" if step.rapid else "linear"
                    if isinstance(step, Probe):
                        kind = "G38.6 digitize" if step.digitize else "G38.2 probe"
                    unit = "deg" if is_rotary_only(step.start, step.end) else "mm"
                    text = (f"{kind} to {format_position(self._work(step.end))} "
                            f"({step.length:.2f} {unit})")
                    self._ui(self._on_step, step, where, text)
                    if isinstance(step, Probe):
                        rest = self._run_probe_step(step)
                        if rest is not None:
                            steps = steps[:index] + rest
                        continue
                    try:
                        self._execute_move(step, zero)
                    except ProbeContact as contact:
                        raise RuntimeError(f"collision, {contact}") from contact
            if self.stop_event.is_set():
                message = f"{what} stopped at {format_position(self._work())} mm."
                count_job = False
            else:
                message = f"{what} finished at {format_position(self._work())} mm."
        except (OSError, RuntimeError, ValueError) as exc:
            message = f"{what} aborted: {exc}"
            count_job = False
        self._ui(self._program_done, message, count_job)

    def _continue_from_here(self, line: int) -> list[Step]:
        """The program after line, compiled again from where the machine is now (after a
        probe touch, G38.7 or Auto Tool Zero at M06; worker thread)."""
        if self.run_program is None:
            return []
        lines, modal_log = self.run_program
        try:
            return self._compile(lines, self.position, modal_log, first_line=line + 1,
                                 initial_state=modal_log.get(line))
        except NcError as exc:
            raise RuntimeError(f"after line {self._editor_line(line)}: {exc}") from exc

    def _run_probe_step(self, step: Probe) -> list[Step] | None:
        """G38.2 / G38.6. After a touch the rest of the program is compiled again from
        where the probe stopped (returned). No touch: alarm."""
        if self.current_tool != PROBE_TOOL:
            raise RuntimeError(f"G38 needs the probe T{PROBE_TOOL} in the spindle (T{PROBE_TOOL} M6).")
        try:
            self._execute_move(step, (0.0,) * len(self.position))
        except ProbeContact as contact:
            work = self._work(contact.position)
            direction = probe_touch_axis(step.start, step.end)
            if direction is not None:
                self.program_touches.append((*direction, work))
            self._ui(self.probe_result.set, f"G38 touch at work {format_position(work)} mm "
                     f"(machine {format_position(contact.position)}).")
            if step.digitize:
                self._write_probe_data(", ".join(f"{v:.5f}" for v in work[:3]))
            return self._continue_from_here(step.line)
        if self.stop_event.is_set():
            return None
        if step.digitize:
            work = self._work()
            self._write_probe_data(f"Probing error at: {work[0]:.5f}, {work[1]:.5f}")
        name = "G38.6" if step.digitize else "G38.2"
        raise RuntimeError(f"line {self._editor_line(step.line)}: probing alarm, {name} reached "
                           "its target without touching.")

    def _run_center_probe(self, step: CenterProbe) -> list[Step]:
        """G38.7: touch +X, -X, +Y, -Y (each up to the soft limit) from the start, then
        move to the centre; the rest of the program goes on from there."""
        if self.current_tool != PROBE_TOOL:
            raise RuntimeError(f"G38.7 needs the probe T{PROBE_TOOL} in the spindle (T{PROBE_TOOL} M6).")
        centre = list(self.position)
        for axis in (0, 1):
            start = self.position[axis]
            low, high = self.axis_limits[axis]
            try:
                plus = self._touch(axis, 1, high - start, step.feed)
                self._move_axis(axis, start)
                minus = self._touch(axis, -1, start - low, step.feed)
            except RuntimeError as exc:
                raise RuntimeError(f"line {self._editor_line(step.line)}: probing alarm, G38.7 {exc}") from exc
            centre[axis] = (plus + minus) / 2
            self._move_axis(axis, centre[axis])
        self._ui(self.probe_result.set, f"G38.7 centre at work {format_position(self._work())} mm "
                 f"(machine {format_position(tuple(self.position))}).")
        return self._continue_from_here(step.line)

    def _write_probe_data(self, text: str) -> None:
        """G38.6: one line into the probe data file (created when missing, else appended)."""
        path = PROGRAMS_DIR / PROBE_DATA_FILE
        try:
            with path.open("a", encoding="utf-8") as file:
                file.write(text + "\n")
        except OSError as exc:
            log.warning("probe data not written to %s: %s", path, exc)

    def _show_message(self, text: str) -> None:
        """MSG: a message box like the MASSO's, until OK or an empty MSG (Tk thread)."""
        window = self.message_window
        if not text:
            if window is not None and window.winfo_exists():
                window.destroy()
            self.message_window = None
            return
        if window is None or not window.winfo_exists():
            window = tk.Toplevel(self.root, bg=PANEL)
            window.title("Message")
            window.transient(self.root)
            window.resizable(False, False)
            window.message_label = label(window, "", YELLOW, 12, "bold", wraplength=360)
            window.message_label.pack(padx=20, pady=(16, 8))
            flat_button(window, "OK", window.destroy, width=10).pack(pady=(0, 14))
            x = self.root.winfo_rootx() + 60
            y = self.root.winfo_rooty() + 120
            window.geometry(f"+{x}+{y}")
            self.message_window = window
        window.message_label.configure(text=text)

    def _execute_move(self, move: Move | Arc, offset: tuple[float, ...]) -> None:
        """Interpolate the move in real time at its feed (times the feed override)."""

        def machine(point: tuple[float, ...]) -> tuple[float, ...]:
            return tuple(a + b for a, b in zip(point, offset))

        length = move.length
        if length <= 1e-9:
            self._drive(machine(move.end))
            return
        travelled = 0.0
        last = time.monotonic()
        while not self.stop_event.is_set():
            if self.hold_event.is_set():
                self._wait_while_held()
                last = time.monotonic()
                continue
            now = time.monotonic()
            speed = move.feed if move.rapid else move.feed * self.override  # mm/min
            travelled = min(length, travelled + (now - last) * speed / 60.0)
            last = now
            self._drive(machine(move.at(travelled / length)))
            if travelled >= length:
                return
            remaining = (length - travelled) / speed * 60.0
            self.stop_event.wait(min(UPDATE_INTERVAL_S, remaining))

    def _program_done(self, message: str, count_job: bool = False) -> None:
        self.running = False
        self.hold_event.clear()
        self.block_paused = False
        self.taught_resume = None
        if count_job:
            self.jobs += 1
        self._current_feed = 0.0
        self._show_feed(0.0)
        if self.modal is not None:
            self.manual_spindle = self.modal.spindle
            self.manual_coolant = self.modal.coolant
        self._show_machine_state()
        self._update_controls()
        if not self.stop_event.is_set():
            self._highlight_line(None)
        summary = probe_summary(self.program_touches, self._probe_radius(), self.effective_offset)
        self.program_touches = []
        if summary:
            self.probe_result.set(summary)
            message = f"{message} {summary}"
        self.status.set(message)

    def close(self) -> None:
        if not self._confirm_discard_changes():
            return
        self.stop_event.set()
        self.jog_abort.set()
        self.root.destroy()


def setup_log(path: Path = LOG_FILE) -> None:
    """Log connection steps and errors to cnc_control.log in the work folder (500 kB,
    one older file kept): the window has no console, so this is what to send when
    the GUI does not work on another PC."""
    try:
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=500_000, backupCount=1,
                                                       encoding="utf-8")
    except OSError:
        return  # read-only folder: run without a log
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    # The window has no console: errors nobody catches would vanish without a trace.
    def thread_error(args: threading.ExceptHookArgs) -> None:
        log.error("error in thread %s", args.thread.name if args.thread else "?",
                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    threading.excepthook = thread_error


def system_description() -> str:
    """Windows version (11 from build 22000; Python names it 10), and the RAM, for the log."""
    text = platform.platform()
    release, version = platform.win32_ver()[:2]
    if release:
        try:
            build = int(version.split(".")[2])
        except (IndexError, ValueError):
            build = 0
        name = "11" if release == "10" and build >= 22000 else release
        text = f"Windows {name} {platform.win32_edition() or ''} build {version}".replace("  ", " ")
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                            ("page_total", ctypes.c_ulonglong), ("page_free", ctypes.c_ulonglong),
                            ("virtual_total", ctypes.c_ulonglong), ("virtual_free", ctypes.c_ulonglong),
                            ("extended", ctypes.c_ulonglong)]

            status = MemoryStatus()
            status.length = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                text += f", RAM {status.total / 2**30:.1f} GB ({status.free / 2**30:.1f} GB free)"
        except (AttributeError, OSError):
            pass
    return text


def main() -> None:
    first_start = not DATA_DIR.exists()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    setup_log()
    log.info("start %s (%s) on %s, Python %s", __version__, RELEASE_DATE, system_description(),
             platform.python_version())
    log.info("app folder %s, work folder %s, machine %s %s", HOME_DIR, DATA_DIR, MACHINE, CONFIG)
    taken_over: list[str] = []
    if first_start:
        # A new work folder: take over the files an earlier version (1.5.0 and before)
        # kept next to the exe, before the defaults fill the rest. Copied, not moved.
        log.info("first start: work folder %s created", DATA_DIR)
        earlier = earlier_app_dir(HOME_DIR) if HOME_DIR.resolve() != DATA_DIR.resolve() else None
        if earlier is not None:
            taken_over, errors = copy_earlier_files(earlier, DATA_DIR, earlier_files(earlier))
            if taken_over or errors:
                log.info("earlier files taken over from %s: %s; errors: %s", earlier,
                         ", ".join(taken_over), errors)
    if DEV_SOURCE_DIR is not None:
        # Development: as if the project's app_virtual_cnc had been released and unzipped
        # over dev_install\\: its defaults\\ follows app_virtual_cnc.
        try:
            refreshed = refresh_defaults(DEV_SOURCE_DIR, DEFAULTS_DIR)
            if refreshed:
                log.info("defaults refreshed from %s: %s", DEV_SOURCE_DIR, ", ".join(refreshed))
        except OSError as exc:
            log.warning("defaults not refreshed from %s: %s", DEV_SOURCE_DIR, exc)
    report = sync_defaults(DATA_DIR, sources=default_sources(DEFAULTS_DIR))  # before anything reads the user's files
    if first_start:
        report.notes.insert(0, f"work folder {DATA_DIR} created"
                            + (f", {len(taken_over)} file(s) of the earlier version taken over"
                               if taken_over else ""))
    for kind in ("notes", "copied", "updated", "newer_default", "differs", "errors"):
        if getattr(report, kind):
            log.info("defaults %s: %s", kind, ", ".join(getattr(report, kind)))
    root = tk.Tk()
    root.report_callback_exception = lambda kind, value, trace: log.error(
        "unhandled error", exc_info=(kind, value, trace))
    log.info("screen %d x %d (Tk units), %.0f dpi", root.winfo_screenwidth(),
             root.winfo_screenheight(), root.winfo_fpixels("1i"))
    CncControlApp(root, report)
    root.mainloop()
    log.info("closed")


if __name__ == "__main__":
    main()
