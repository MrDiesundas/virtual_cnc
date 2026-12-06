"""Interpreter for NC programs (X, Y, Z and the rotary axes A, B), following RS-274/NGC
(ISO 6983) G-code.

The program is compiled into a list of motion and dwell steps before anything moves,
so syntax errors and soft-limit violations are reported before the machine starts.

Supported:
    G0  rapid move (rapid_feed) G1  linear move at feed rate F (default_feed until F is set)
        X, Y and Z in one block move the axes together in a straight line; the feed
        rate is the speed along that line (path feed).
    G2 / G3  clockwise / counter-clockwise arc in the XY plane (G17) at feed rate F.
        X/Y give the end point, I/J the centre as an offset from the start point
        (always incremental, as in the standard). End point = start point gives a
        full circle. A Z word makes a helix: Z changes evenly with the angle, and the
        feed rate is the speed along the helix. P = number of turns (whole number,
        default 1; P4 with end point = start point gives 4 full turns). The R form
        is not supported.
    G38.2 / G38.3  straight probe towards X/Y/Z at feed F (needs F): the move stops
        where the probe touches. G38.2 is an error if it does not touch, G38.3 is not.
        Applies to its own block only (the motion mode stays). Where the touch happens
        is only known while running: the caller compiles the rest of the program
        again from there (first_line, initial_state).
    A / B  rotary axes in degrees (4th / 5th axis), only when the caller's start
        position has them (5 values) and their limits are not None. G0 / G1 move them
        together with X/Y/Z; with X/Y/Z the feed is the speed along the X/Y/Z path and
        A/B follow in step, a move of A/B alone runs at F degrees per minute (G0: at
        the rapid feed in degrees per minute). Not in G2/G3 arcs or G38 probe moves.
    G54 .. G59  select work offset 1 .. 6 (machine position of the work zero); the
        following blocks are in its coordinates. Needs the caller's work_offsets.
    G10 L2 P1 .. P6  set work offset G54 .. G59 (P0: the active one): X/Y/Z (and A/B)
        give the machine position of the work zero (absolute, in program units); axes
        not given keep their offset. When it is the active offset, the following blocks
        use the new zero.
    G4  dwell (P = seconds)     G20 / G21  inch / millimetre units
    G90 / G91  absolute / incremental distance mode
    G94 feed per minute (the only feed mode)
    G17 G40 G49 G61 G64 G80  accepted as no-ops (common program preamble; G17 = XY
        plane, the only plane this machine has)
    M2 / M30  program end       M3 M4 M5 M7 M8 M9  accepted, no spindle/coolant
    T  select a tool (T1 .. T100, as on the MASSO), M6  change to the selected tool: Z first goes
        up to the tool change height (rapid), then the tool is swapped. T0 M6 empties
        the spindle. T and M6 may share a block or the T may come earlier.
    S  spindle speed (rpm), M3 / M4 / M5 spindle CW / CCW / stop, M7 / M8 coolant on,
        M9 coolant off: no motion; recorded in the modal state (see modal_log)
    N (line number)  ignored
    Comments in ( ) and after ;   '%' tape markers   '/' block delete (block skipped)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


MM_PER_INCH = 25.4
RAPID_FEED_MM_PER_MIN = 5000.0  # used when the caller gives no rapid feed

NO_OP_G_CODES = {17.0, 40.0, 49.0, 61.0, 64.0, 80.0, 94.0}
WORK_OFFSET_CODES = (54.0, 55.0, 56.0, 57.0, 58.0, 59.0)  # work offset 1 .. 6
WORK_OFFSET_NAMES = tuple(f"G{int(code)}" for code in WORK_OFFSET_CODES)
NO_OP_M_CODES = {3, 4, 5, 7, 8, 9}
IGNORED_WORDS = {"N"}
AXES = ("X", "Y", "Z")  # linear axes, mm
MAX_TOOL = 100  # tool numbers T1 .. T100 as on the MASSO; T0 = no tool
ROTARY_AXES = ("A", "B")  # rotary axes, degrees; a position has them as values 4 and 5
ALL_AXES = AXES + ROTARY_AXES
OTHER_AXES = set("CUVW")
WORD_RE = re.compile(r"([A-Za-z])\s*([+-]?(?:\d+\.?\d*|\.\d+))")


class NcError(ValueError):
    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"Line {line}: {message}")
        self.line = line


def travel(start: tuple[float, ...], end: tuple[float, ...]) -> float:
    """Length of a straight move: along X/Y/Z in mm, or for a move of the rotary
    axes alone the angle in degrees (the feed is then degrees per minute)."""
    linear = math.dist(start[:3], end[:3])
    return linear if linear > 1e-9 else math.dist(start[3:], end[3:])


def is_rotary_only(start: tuple[float, ...], end: tuple[float, ...]) -> bool:
    return math.dist(start[:3], end[:3]) <= 1e-9 and math.dist(start[3:], end[3:]) > 1e-9


@dataclass(frozen=True)
class Move:
    line: int
    start: tuple[float, ...]  # (X, Y, Z[, A, B]) mm and degrees
    end: tuple[float, ...]  # (X, Y, Z[, A, B]) mm and degrees
    feed: float  # mm/min along the path (degrees/min for a move of A/B alone)
    rapid: bool

    @property
    def length(self) -> float:
        return travel(self.start, self.end)

    @property
    def duration(self) -> float:
        """Seconds the move takes at its feed rate."""
        return self.length / self.feed * 60.0

    def at(self, fraction: float) -> tuple[float, ...]:
        """Position after the given fraction (0..1) of the move."""
        return tuple(a + (b - a) * fraction for a, b in zip(self.start, self.end))


@dataclass(frozen=True)
class Probe(Move):
    """G38.2 / G38.3: move towards end until the probe touches."""

    must_touch: bool = True  # G38.2: not touching is an error; G38.3: it is not


@dataclass(frozen=True)
class Dwell:
    line: int
    seconds: float


@dataclass(frozen=True)
class Arc:
    line: int
    start: tuple[float, ...]  # (X, Y, Z) mm
    end: tuple[float, ...]  # (X, Y, Z) mm; a different Z makes a helix
    center: tuple[float, ...]  # (X, Y) mm, in the XY plane
    sweep: float  # radians, positive = counter-clockwise (G3), negative = clockwise (G2)
    feed: float  # mm/min along the arc
    rapid: bool = False

    @property
    def radius(self) -> float:
        return math.dist(self.start[:2], self.center)

    @property
    def length(self) -> float:
        """Path length: the arc in XY, stretched by the Z change for a helix."""
        return math.hypot(self.radius * abs(self.sweep), self.end[2] - self.start[2])

    @property
    def turns(self) -> float:
        return abs(self.sweep) / math.tau

    @property
    def duration(self) -> float:
        """Seconds the arc takes at its feed rate."""
        return self.length / self.feed * 60.0

    def at(self, fraction: float) -> tuple[float, ...]:
        """Position after the given fraction (0..1) of the arc."""
        if fraction >= 1.0:
            return self.end
        cx, cy = self.center
        angle = math.atan2(self.start[1] - cy, self.start[0] - cx) + self.sweep * fraction
        z = self.start[2] + (self.end[2] - self.start[2]) * fraction
        return (cx + self.radius * math.cos(angle), cy + self.radius * math.sin(angle), z,
                *self.start[3:])


ARC_RADIUS_TOLERANCE_MM = 0.002


def arc_sweep(
    start: tuple[float, ...],
    end: tuple[float, ...],
    center: tuple[float, ...],
    clockwise: bool,
    turns: int = 1,
) -> float:
    """Signed sweep angle from start to end around center (XY); equal points = full
    circle. Each turn beyond the first adds a full revolution."""
    a0 = math.atan2(start[1] - center[1], start[0] - center[0])
    a1 = math.atan2(end[1] - center[1], end[0] - center[0])
    if clockwise:
        sweep = -((a0 - a1) % math.tau)
        sweep = -math.tau if abs(sweep) < 1e-9 else sweep
        return sweep - (turns - 1) * math.tau
    sweep = (a1 - a0) % math.tau
    sweep = math.tau if sweep < 1e-9 else sweep
    return sweep + (turns - 1) * math.tau


def arc_extremes(arc: Arc) -> list[tuple[float, ...]]:
    """The end points and every axis extreme (0/90/180/270 deg) the arc passes."""
    points = [arc.start, arc.end]
    cx, cy = arc.center
    a0 = math.atan2(arc.start[1] - cy, arc.start[0] - cx)
    for quarter in range(4):
        angle = quarter * math.pi / 2
        # Angle travelled from the start to this extreme, in the arc's direction.
        travel = (angle - a0) % math.tau if arc.sweep > 0 else (a0 - angle) % math.tau
        if travel <= abs(arc.sweep):
            # Z of these XY extremes lies between the end points, which are checked.
            point = (cx + arc.radius * math.cos(angle), cy + arc.radius * math.sin(angle))
            points.append(point + tuple(arc.start[2:]))
    return points


@dataclass(frozen=True)
class ToolChange:
    line: int
    tool: int  # 0 = no tool


@dataclass(frozen=True)
class SetWorkOffset:
    """G10 L2 P: a work offset (machine position of the work zero) changes."""
    line: int
    offset: tuple[float, ...]  # one value per axis of the position, machine mm / degrees
    index: int = 0  # 0 .. 5 = G54 .. G59


@dataclass(frozen=True)
class SelectWorkOffset:
    """G54 .. G59: the following blocks are in this work offset's coordinates."""
    line: int
    index: int  # 0 .. 5 = G54 .. G59
    offset: tuple[float, ...]  # its value, machine mm / degrees


Step = Move | Probe | Arc | Dwell | ToolChange | SetWorkOffset | SelectWorkOffset


@dataclass(frozen=True)
class ModalState:
    """What a control shows after a block: active G codes, feed, spindle, coolant, tool."""

    motion: int | None  # 0..3, None before the first motion code
    absolute: bool  # G90 / G91
    inch: bool  # G20 / G21
    feed: float | None  # mm/min
    spindle_rpm: float
    spindle: str  # "CW", "CCW" or "STOP"
    coolant: bool
    tool: int | None  # tool in the spindle (after M6); None = unknown
    work_offset: int = 0  # active work offset, 0 .. 5 = G54 .. G59

    def g_codes(self) -> list[str]:
        """The active modal G codes as labels, like a control's status line."""
        names = {0: "G00 Rapid", 1: "G01 Linear", 2: "G02 CW Arc", 3: "G03 CCW Arc"}
        codes = [names[self.motion]] if self.motion is not None else ["G80 No Motion"]
        codes += [
            "G17 XY Plane",
            "G90 Absolute" if self.absolute else "G91 Incremental",
            "G94 Units/Min",
            "G20 Inch" if self.inch else "G21 Metric",
            "G40 No Cutter Comp",
            f"{WORK_OFFSET_NAMES[self.work_offset]} Work Offset",
        ]
        return codes
Position = tuple[float, ...]  # one value per axis in AXES, mm


def strip_comments(text: str, line: int) -> str:
    result: list[str] = []
    in_comment = False
    for char in text:
        if in_comment:
            if char == ")":
                in_comment = False
        elif char == "(":
            in_comment = True
        elif char == ";":
            break
        else:
            result.append(char)
    if in_comment:
        raise NcError(line, "comment is not closed with ')'.")
    return "".join(result)


def parse_block(text: str, line: int) -> list[tuple[str, float]]:
    """Split one block into (letter, value) words. Returns [] for empty or deleted blocks."""
    body = strip_comments(text, line).strip()
    if not body or body == "%" or body.startswith("/"):
        return []
    words: list[tuple[str, float]] = []
    position = 0
    while position < len(body):
        if body[position].isspace():
            position += 1
            continue
        match = WORD_RE.match(body, position)
        if not match:
            raise NcError(line, f"cannot read '{body[position:]}'.")
        words.append((match.group(1).upper(), float(match.group(2))))
        position = match.end()
    return words


def compile_program(
    lines: list[str],
    start_position: Position,
    limits: tuple[tuple[float, float], ...],
    rapid_feed: float = RAPID_FEED_MM_PER_MIN,
    default_feed: float | None = None,
    tool_change_z: float | None = None,
    available_tools: set[int] | None = None,
    start_tool: int | None = None,
    modal_log: dict[int, ModalState] | None = None,
    first_line: int = 1,
    initial_state: ModalState | None = None,
    work_offset: tuple[float, ...] | None = None,
    work_offsets: list[tuple[float, ...]] | None = None,
    active_offset: int = 0,
) -> list[Step]:
    """Turn program lines into motion steps, starting from start_position (mm).

    start_position has X, Y, Z, or X, Y, Z, A, B (mm, degrees). limits gives each of
    these axes its (min, max) travel; None for a rotary axis the machine does not have.
    Both are in work coordinates (G54).

    work_offsets are the six work offsets G54 .. G59 (machine position of the work
    zero, one value per axis) and active_offset (0 .. 5) the one start_position and
    limits are in. Without them, work_offset is the active one alone: G10 can only set
    it, and selecting another offset is an error. With neither, G10 and selecting
    another offset are errors.

    rapid_feed is the G0 speed and default_feed the G1 feed used until the program
    sets F (both mm/min). With no default_feed, a G1 move before any F is an error.

    tool_change_z is the Z (mm) the machine rapids up to before an M6 tool change
    (None: no move). available_tools lists the tool numbers that exist; changing to
    any other is an error (None: any number is accepted). start_tool is the tool in
    the spindle when the program starts.

    If modal_log is given, it receives the modal state after every block that has
    words, keyed by line number.

    first_line and initial_state continue a program: compiling starts at that line
    with the modal state left by the block before it (as modal_log recorded it),
    e.g. after a probe move, from where the probe touched.
    """
    absolute = True
    scale = 1.0  # program units -> mm
    motion: int | None = None
    feed: float | None = default_feed  # mm/min
    position = tuple(start_position)
    selected_tool: int | None = None
    loaded_tool = start_tool
    spindle_rpm = 0.0
    spindle = "STOP"
    coolant = False
    if initial_state is not None:
        motion = initial_state.motion
        absolute = initial_state.absolute
        scale = MM_PER_INCH if initial_state.inch else 1.0
        feed = initial_state.feed
        spindle_rpm = initial_state.spindle_rpm
        spindle = initial_state.spindle
        coolant = initial_state.coolant
        loaded_tool = selected_tool = initial_state.tool
    steps: list[Step] = []
    axes = ALL_AXES[:len(position)]
    limits = tuple(limits)
    if initial_state is not None:
        active_offset = initial_state.work_offset
    offsets: list[tuple[float, ...] | None] = [None] * len(WORK_OFFSET_CODES)
    if work_offsets is not None:
        offsets = [tuple(o) for o in work_offsets]
    elif work_offset is not None:
        offsets[active_offset] = tuple(work_offset)
    active = active_offset

    def shift(new: tuple[float, ...]) -> None:
        """The active offset becomes new: the machine stays where it is, its work
        coordinates and travel shift."""
        nonlocal position, limits
        old = offsets[active]
        assert old is not None
        position = tuple(p + o - n for p, o, n in zip(position, old, new))
        limits = tuple(None if lim is None else (lim[0] + o - n, lim[1] + o - n)
                       for lim, o, n in zip(limits, old, new))

    for line, text in enumerate(lines, start=1):
        if line < first_line:
            continue
        words = parse_block(text, line)
        if not words:
            continue

        g_codes: list[float] = []
        m_codes: list[int] = []
        values: dict[str, float] = {}
        for letter, value in words:
            if letter == "G":
                g_codes.append(round(value, 1))
            elif letter == "M":
                if value != int(value):
                    raise NcError(line, f"M{value:g} is not a valid M code.")
                m_codes.append(int(value))
            elif letter in OTHER_AXES or (letter in ROTARY_AXES and (
                    letter not in axes or limits[axes.index(letter)] is None)):
                raise NcError(line, f"axis {letter} is not available on this machine "
                                    "(the CAD model has no such joint).")
            elif letter == "T":
                if value < 0 or value > MAX_TOOL or value != int(value):
                    raise NcError(line, f"T{value:g} is not a valid tool number (T1 to T{MAX_TOOL}, "
                                        "T0 = no tool).")
                if available_tools is not None and int(value) not in available_tools | {0}:
                    known = ", ".join(f"T{t}" for t in sorted(available_tools)) or "none"
                    raise NcError(line, f"tool T{int(value)} is not in the CAD model (tools: {known}).")
                selected_tool = int(value)
            elif letter == "S":
                if value < 0:
                    raise NcError(line, "spindle speed S must not be negative.")
                spindle_rpm = value
            elif letter in IGNORED_WORDS:
                continue
            elif letter in axes or letter in ("F", "P", "I", "J", "L"):
                if letter in values:
                    raise NcError(line, f"{letter} appears twice in one block.")
                values[letter] = value
            else:
                raise NcError(line, f"word {letter} is not supported.")

        # Sort G codes into their modal groups.
        block_motion: int | None = None
        probe: bool | None = None  # G38.2 (True: must touch) / G38.3 (False)
        dwell = False
        set_offset = False
        select: int | None = None  # G54 .. G59
        distance: bool | None = None
        units: float | None = None
        for code in g_codes:
            if code in (0.0, 1.0, 2.0, 3.0):
                if block_motion is not None or probe is not None:
                    raise NcError(line, "two motion codes in one block.")
                block_motion = int(code)
            elif code in (38.2, 38.3):
                if probe is not None or block_motion is not None:
                    raise NcError(line, "two motion codes in one block.")
                probe = code == 38.2
            elif code == 4.0:
                dwell = True
            elif code == 10.0:
                set_offset = True
            elif code in WORK_OFFSET_CODES:
                if select is not None:
                    raise NcError(line, "two work offsets (G54 .. G59) in one block.")
                select = WORK_OFFSET_CODES.index(code)
            elif code in (90.0, 91.0):
                if distance is not None:
                    raise NcError(line, "G90 and G91 in one block.")
                distance = code == 90.0
            elif code in (20.0, 21.0):
                if units is not None:
                    raise NcError(line, "G20 and G21 in one block.")
                units = MM_PER_INCH if code == 20.0 else 1.0
            elif code in NO_OP_G_CODES:
                pass
            else:
                raise NcError(line, f"G{code:g} is not supported.")

        program_end = False
        tool_change = False
        for code in m_codes:
            if code in (2, 30):
                program_end = True
            elif code == 6:
                tool_change = True
            elif code in (3, 4, 5):
                spindle = {3: "CW", 4: "CCW", 5: "STOP"}[code]
            elif code in (7, 8, 9):
                coolant = code != 9
            elif code not in NO_OP_M_CODES:
                raise NcError(line, f"M{code} is not supported.")

        # Execution order within a block (RS-274/NGC): units, feed, tool change,
        # dwell, distance mode, motion, program end.
        if units is not None:
            scale = units
        if "F" in values:
            if values["F"] <= 0:
                raise NcError(line, "feed rate F must be greater than 0.")
            feed = values["F"] * scale
        if tool_change:
            if selected_tool is None:
                raise NcError(line, "M6 without a tool selected with T.")
            if tool_change_z is not None and position[2] != tool_change_z:
                target = (*position[:2], tool_change_z, *position[3:])
                steps.append(Move(line, position, target, rapid_feed, True))
                position = target
            steps.append(ToolChange(line, selected_tool))
            loaded_tool = selected_tool
        # RS-274/NGC order: coordinate system selection before G10.
        if select is not None and select != active:
            chosen = offsets[select]
            if chosen is None or offsets[active] is None:
                raise NcError(line, f"{WORK_OFFSET_NAMES[select]} is not available here.")
            shift(chosen)
            active = select
            steps.append(SelectWorkOffset(line, select, chosen))
        if set_offset:
            if block_motion is not None or probe is not None or dwell:
                raise NcError(line, "G10 cannot share a block with a motion code or G4.")
            number = values.get("P")
            if values.get("L") != 2 or number not in (0, 1, 2, 3, 4, 5, 6):
                raise NcError(line, "only G10 L2 P0 .. P6 (set a work offset G54 .. G59) is supported.")
            target = active if number == 0 else int(number) - 1
            if offsets[target] is None:
                raise NcError(line, "G10 is not available here." if offsets[active] is None else
                              f"G10 L2 P{int(number)}: {WORK_OFFSET_NAMES[target]} is not available here.")
            if "F" in values or "I" in values or "J" in values:
                raise NcError(line, "G10 L2 takes only axis words.")
            new_offset = list(offsets[target])
            for index, axis in enumerate(axes):
                if axis in values:
                    new_offset[index] = values[axis] * (scale if index < 3 else 1.0)
            if target == active:
                shift(tuple(new_offset))
            offsets[target] = tuple(new_offset)
            steps.append(SetWorkOffset(line, tuple(new_offset), target))
            values = {}
        elif "L" in values:
            raise NcError(line, "L is only used with G10.")
        if dwell:
            if "P" not in values or values["P"] < 0:
                raise NcError(line, "G4 needs a dwell time P in seconds (P >= 0).")
            if any(axis in values for axis in axes):
                raise NcError(line, "G4 cannot be combined with an axis move.")
            steps.append(Dwell(line, values["P"]))
        elif "P" in values and (block_motion if block_motion is not None else motion) not in (2, 3):
            raise NcError(line, "P is only used with G4 (dwell) or G2/G3 (number of turns).")
        if distance is not None:
            absolute = distance
        if block_motion is not None:
            motion = block_motion

        moved_axes = [axis for axis in axes if axis in values]
        rotary_words = [axis for axis in moved_axes if axis in ROTARY_AXES]
        has_center = "I" in values or "J" in values
        if probe is not None:
            name = "G38.2" if probe else "G38.3"
            if not moved_axes:
                raise NcError(line, f"{name} needs a target X, Y and/or Z.")
            if has_center or dwell:
                raise NcError(line, f"{name} cannot be combined with I/J or G4.")
            if rotary_words:
                raise NcError(line, f"{name} cannot move the rotary axes {'/'.join(rotary_words)}.")
            if "F" not in values and feed is None:
                raise NcError(line, f"{name} needs a feed rate F.")
        if motion in (2, 3) and block_motion in (2, 3) and not moved_axes:
            raise NcError(line, f"G{motion} needs an end point X, Y and/or Z.")
        if has_center and not (moved_axes and motion in (2, 3)):
            raise NcError(line, "I/J are only used with a G2/G3 arc move.")
        if moved_axes:
            block = motion if probe is None else 1
            if block is None:
                raise NcError(
                    line,
                    f"{'/'.join(moved_axes)} move without a motion mode (G0, G1, G2 or G3).",
                )
            if motion in (2, 3) and probe is None and rotary_words:
                raise NcError(line, f"G{motion} arcs cannot move the rotary axes "
                                    f"{'/'.join(rotary_words)}.")
            coordinates = list(position)
            for index, axis in enumerate(axes):
                if axis not in values:
                    continue
                value = values[axis] * (scale if index < 3 else 1.0)  # A/B: always degrees
                coordinates[index] = value if absolute else position[index] + value
                low, high = limits[index]
                if not low - 1e-9 <= coordinates[index] <= high + 1e-9:
                    unit = "mm" if index < 3 else "deg"
                    raise NcError(
                        line,
                        f"{axis}{coordinates[index]:+.3f} {unit} is outside the travel "
                        f"{low:+g} to {high:+g} {unit}.",
                    )
            target = tuple(coordinates)
            if block in (1, 2, 3) and feed is None:
                raise NcError(line, f"G{block} move without a feed rate F.")
            if probe is not None:
                if target == position:
                    raise NcError(line, "the probe target is the current position.")
                assert feed is not None
                steps.append(Probe(line, position, target, feed, False, probe))
                position = target
            elif motion in (2, 3):
                if not has_center:
                    raise NcError(line, f"G{motion} needs the arc centre as I and/or J.")
                turns = values.get("P", 1.0)
                if turns < 1 or turns != int(turns):
                    raise NcError(line, f"P (number of turns) must be a whole number >= 1, not {turns:g}.")
                # I/J are offsets from the start point (incremental arc centre mode).
                center = (
                    position[0] + values.get("I", 0.0) * scale,
                    position[1] + values.get("J", 0.0) * scale,
                )
                start_radius = math.dist(position[:2], center)
                end_radius = math.dist(target[:2], center)
                if start_radius < ARC_RADIUS_TOLERANCE_MM:
                    raise NcError(line, "arc radius is zero (I and J are both 0).")
                if abs(start_radius - end_radius) > ARC_RADIUS_TOLERANCE_MM:
                    raise NcError(
                        line,
                        f"arc end point is not on the circle: radius {start_radius:.4f} mm "
                        f"at the start, {end_radius:.4f} mm at the end.",
                    )
                assert feed is not None
                arc = Arc(
                    line,
                    position,
                    target,
                    center,
                    arc_sweep(position, target, center, clockwise=motion == 2, turns=int(turns)),
                    feed,
                )
                for point in arc_extremes(arc):
                    for index, axis in enumerate(AXES):  # A/B do not move in an arc
                        low, high = limits[index]
                        if not low - 1e-9 <= point[index] <= high + 1e-9:
                            raise NcError(
                                line,
                                f"the arc reaches {axis}{point[index]:+.3f} mm, outside the "
                                f"travel {low:+g} to {high:+g} mm.",
                            )
                steps.append(arc)
                position = target
            elif target != position:
                rapid = motion == 0
                move_feed = rapid_feed if rapid else feed
                assert move_feed is not None
                steps.append(Move(line, position, target, move_feed, rapid))
                position = target

        if program_end:
            spindle, coolant = "STOP", False
        if modal_log is not None:
            modal_log[line] = ModalState(
                motion, absolute, scale != 1.0, feed, spindle_rpm, spindle, coolant, loaded_tool,
                active,
            )
        if program_end:
            break

    return steps
