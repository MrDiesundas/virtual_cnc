"""Interpreter for NC programs, following the G-code set of the MASSO G3 controller
(docs.masso.com.au, "Supported G-codes" and "Supported M-codes").

The program is compiled into a list of steps before anything moves. All positions
in the steps are MACHINE coordinates (X, Y, Z in mm and the rotary axes A, B in
degrees), so work offsets, G92, G53, G28, G30 and G38.2 need no conversion while
running.

A line the controller cannot run is skipped, as on the MASSO ("MASSO skips any line
of G-code it can't run"): unsupported codes or words, wrong syntax, nested comments,
unprintable characters, missing required words. The whole line is ignored (nothing of
it takes effect) and the program goes on with the next line; compile_program reports
the skipped lines in its skipped list. Two things stop the program instead (NcAlarm):
a move outside the machine travel (soft limits) and a tool that has no body in the
CAD model (the simulation cannot show it).

Supported (MASSO mill):
    G00 / G01      rapid / linear move; U V W are incremental X Y Z in G90 and G91
    G02 / G03      arcs in the selected plane; centre I J K (always incremental) or
                   R (arcs up to 90 degrees only); X Y Z of the third axis makes a helix
    G04 P          dwell, P in milliseconds
    G10 L2 / L2.1 P0..P6       set G54..G59 (P0: the active one): L2 the machine
                   values given, L2.1 the current position shifted by the values
    G10 L20 / L20.1 P0..P100   the same for the extended offsets G54.1 P1..P100
    G17 G18 G19    plane XY / ZX / YZ
    G20 G21        inch / millimetre
    G28            rapid to machine home (Z first); axis words: intermediate point
                   first, then only those axes go home
    G30            rapid to the parking position (Z up to home Z, X Y A B to parking,
                   then Z to parking: MASSO software 6.00 and later)
    G38.2          straight probe, target in MACHINE coordinates; no touch: alarm
    G38.6          digitizing probe, target in work coordinates; the touch point goes
                   into the probe data file; no touch: alarm
    G38.7          centre probing: +X, -X, +Y, -Y up to the soft limits, then to the
                   centre
    G40 G41 G42    cutter compensation off / left / right (P adds to the radius)
    G53            this line's G00/G01 in machine coordinates
    G54..G59, G54.1 P1..P100   select a work offset
    G68 X Y R / G69  rotate the toolpath about X Y by R degrees / cancel
    G73 G81 G82 G83  drilling cycles (R plane, Z depth, Q peck, P dwell ms, K repeats);
                   G80 cancels them (motion becomes G00); G98 / G99 retract to the
                   initial Z / the R plane
    G90 G91        absolute / incremental
    G92 / G92.1    temporary work offset / cancel it
    G93 G94 G95    inverse time / units per minute / per revolution feed
    M00 M01        program stop / optional stop    M02 M30 (L repeats)  program end
    Tool lengths   no G43: the caller passes per tool the Z offset Auto Tool Zero
                   measured (tool_offsets); it applies while that tool is in the spindle
    M03 M04 M05    spindle            M06 tool change (T before M06; the same tool
                   again is ignored; no axis moves)   M06.1 tool unload
    M07 M08 M09    mist / flood / coolant off      M10 M11 clamp close / open
    M62..M65 P     auxiliary outputs   M66 P L Q S  wait for an input (the
                   simulation has no inputs: they are all low)
    M85 M86        door open / close   M98 P L / M99  sub-program call / return
                   (see expand_subprograms)
    MSG text       message on the screen (MSG_S, MSG_W, MSG_SW)
    F S T N, comments in ( ) (not nested), % lines
Lathe, plasma and laser codes (G32 G96 G97 G200, M666 M667) are skipped on this mill.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from pathlib import Path


MM_PER_INCH = 25.4
RAPID_FEED_MM_PER_MIN = 5000.0  # used when the caller gives no rapid feed

AXES = ("X", "Y", "Z")  # linear axes, mm
ROTARY_AXES = ("A", "B")  # rotary axes, degrees; a position has them as values 4 and 5
ALL_AXES = AXES + ROTARY_AXES
INCREMENTAL_AXES = {"U": 0, "V": 1, "W": 2}  # incremental X, Y, Z in G90 and G91
# A target less than this beyond a travel end (mm or deg) is put onto the end: the
# rounding of a 3-decimal program value, e.g. a position at the end of the travel taught
# with Teach Position (Go to Work Origin puts Z at the top, machine Z0).
TRAVEL_SNAP = 0.001
MAX_TOOL = 100  # T1 .. T100 main spindle tools; T0 = no tool
MULTI_HEAD_TOOLS = range(101, 105)  # T101 .. T104 multi-spindle heads
ACCESSORY_TOOLS = range(111, 119)  # T111 .. T118 laser, plasma, pen, camera ...
WORK_OFFSET_CODES = (54.0, 55.0, 56.0, 57.0, 58.0, 59.0)  # work offset 1 .. 6
EXTENDED_OFFSETS = 100  # G54.1 P1 .. P100
WORK_OFFSET_NAMES = (tuple(f"G{int(code)}" for code in WORK_OFFSET_CODES)
                     + tuple(f"G54.1 P{number}" for number in range(1, EXTENDED_OFFSETS + 1)))
WORK_OFFSET_COUNT = len(WORK_OFFSET_NAMES)
PECK_RETRACT_MM = 1.0  # G73 backs off 1.0 mm between pecks; G83 stops this far above the last depth
R_ARC_MAX_DEG = 90.0  # MASSO: the R form only for arcs up to 90 degrees
MESSAGE_LENGTH = 34  # MSG: one line of 34 characters
SUBPROGRAM_DEPTH = 5  # M98 nesting
OUTPUTS = range(1, 17)  # M62 .. M66 P1 .. P16
OTHER_MACHINE_G = {32.0: "lathe", 96.0: "lathe", 97.0: "lathe", 200.0: "plasma and laser"}
OTHER_MACHINE_M = {666.0: "plasma", 667.0: "plasma"}
ARC_RADIUS_TOLERANCE_MM = 0.002
WORD_RE = re.compile(r"([A-Za-z])\s*([+-]?(?:\d+\.?\d*|\.\d+))")
MESSAGE_RE = re.compile(r"^\s*(?:N\s*\d+\s*)?MSG(?:_([SW]{1,2}))?(?:\s(.*))?$", re.IGNORECASE)
PLANES = {17: ((0, 1), 2, ("I", "J")), 18: ((2, 0), 1, ("K", "I")), 19: ((1, 2), 0, ("J", "K"))}
CYCLES = {73: "G73 Peck Drill", 81: "G81 Drill", 82: "G82 Drill Dwell", 83: "G83 Peck Drill"}


class NcError(ValueError):
    """A line the controller cannot run: it is skipped (see compile_program)."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"Line {line}: {message}")
        self.line = line
        self.reason = message


class NcAlarm(NcError):
    """Stops the program before it starts: outside the travel, or a tool the CAD
    model does not have."""


def travel(start: tuple[float, ...], end: tuple[float, ...]) -> float:
    """Length of a straight move: along X/Y/Z in mm, or for a move of the rotary
    axes alone the angle in degrees (the feed is then degrees per minute)."""
    linear = math.dist(start[:3], end[:3])
    return linear if linear > 1e-9 else math.dist(start[3:], end[3:])


def is_rotary_only(start: tuple[float, ...], end: tuple[float, ...]) -> bool:
    return math.dist(start[:3], end[:3]) <= 1e-9 and math.dist(start[3:], end[3:]) > 1e-9


# --- Steps -------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    line: int
    start: tuple[float, ...]  # machine (X, Y, Z[, A, B]) mm and degrees
    end: tuple[float, ...]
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
    """G38.2 / G38.6: move towards end until the probe touches; not touching is an
    alarm. digitize (G38.6): the touch point is written to the probe data file."""

    must_touch: bool = True
    digitize: bool = False


@dataclass(frozen=True)
class Jump(Move):
    """G28 of an endless rotary axis: the axis stands at a whole turn and its counter
    is set back to the home value without turning."""


@dataclass(frozen=True)
class CenterProbe:
    """G38.7: probe +X, -X, +Y, -Y from start (up to the soft limits), then move to the centre."""

    line: int
    start: tuple[float, ...]
    feed: float


@dataclass(frozen=True)
class Dwell:
    line: int
    seconds: float


@dataclass(frozen=True)
class Arc:
    line: int
    start: tuple[float, ...]  # machine (X, Y, Z[, A, B])
    end: tuple[float, ...]  # a different value on the plane's normal axis makes a helix
    center: tuple[float, ...]  # (first, second) coordinates of the centre in the plane
    sweep: float  # radians, positive = counter-clockwise (G3), negative = clockwise (G2)
    feed: float  # mm/min along the arc
    rapid: bool = False
    plane: tuple[int, int, int] = (0, 1, 2)  # axis indexes: first, second, normal (G17)

    @property
    def radius(self) -> float:
        first, second, _ = self.plane
        return math.dist((self.start[first], self.start[second]), self.center)

    @property
    def length(self) -> float:
        """Path length: the arc in its plane, stretched by the normal axis for a helix."""
        normal = self.plane[2]
        return math.hypot(self.radius * abs(self.sweep), self.end[normal] - self.start[normal])

    @property
    def turns(self) -> float:
        return abs(self.sweep) / math.tau

    @property
    def duration(self) -> float:
        return self.length / self.feed * 60.0

    def at(self, fraction: float) -> tuple[float, ...]:
        """Position after the given fraction (0..1) of the arc."""
        if fraction >= 1.0:
            return self.end
        first, second, normal = self.plane
        cx, cy = self.center
        angle = math.atan2(self.start[second] - cy, self.start[first] - cx) + self.sweep * fraction
        point = list(self.start)
        point[first] = cx + self.radius * math.cos(angle)
        point[second] = cy + self.radius * math.sin(angle)
        point[normal] = self.start[normal] + (self.end[normal] - self.start[normal]) * fraction
        return tuple(point)


def arc_sweep(start: tuple[float, ...], end: tuple[float, ...], center: tuple[float, ...],
              clockwise: bool, turns: int = 1) -> float:
    """Signed sweep angle from start to end around center (the first two values of
    each); equal points = full circle."""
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
    first, second, _ = arc.plane
    points = [arc.start, arc.end]
    cx, cy = arc.center
    a0 = math.atan2(arc.start[second] - cy, arc.start[first] - cx)
    for quarter in range(4):
        angle = quarter * math.pi / 2
        gone = (angle - a0) % math.tau if arc.sweep > 0 else (a0 - angle) % math.tau
        if gone <= abs(arc.sweep):
            point = list(arc.start)
            point[first] = cx + arc.radius * math.cos(angle)
            point[second] = cy + arc.radius * math.sin(angle)
            points.append(tuple(point))
    return points


@dataclass(frozen=True)
class ToolChange:
    line: int
    tool: int  # 0 = no tool


@dataclass(frozen=True)
class SetWorkOffset:
    """G10: a work offset (machine position of the work zero) changes."""
    line: int
    offset: tuple[float, ...]  # one value per axis, machine mm / degrees
    index: int = 0  # 0 .. 5 = G54 .. G59, 6 .. 105 = G54.1 P1 .. P100


@dataclass(frozen=True)
class SelectWorkOffset:
    """G54 .. G59, G54.1 P: the active work offset."""
    line: int
    index: int
    offset: tuple[float, ...]


@dataclass(frozen=True)
class SetTemporaryOffset:
    """G92 / G92.1: the temporary offset added to the active work offset (zeros: none)."""
    line: int
    offset: tuple[float, ...]


@dataclass(frozen=True)
class Pause:
    """M00 (or M01 when Optional Stop is on): wait for Cycle Start."""
    line: int
    optional: bool = False
    text: str = ""


@dataclass(frozen=True)
class Message:
    """MSG and machine notes (outputs, clamp, door): shown on the screen (screen=True)
    or only sent on (MSG_W). An empty text clears the message."""
    line: int
    text: str
    screen: bool = True


@dataclass(frozen=True)
class ProgramEnd:
    """M02 / M30: end of the program; M30 L repeats it (0 = until stopped)."""
    line: int
    repeat: int = 1


Step = (Move | Probe | Jump | CenterProbe | Arc | Dwell | ToolChange | SetWorkOffset
        | SelectWorkOffset | SetTemporaryOffset | Pause | Message | ProgramEnd)


# --- Modal state ----------------------------------------------------------------


@dataclass(frozen=True)
class ModalState:
    """What a control shows after a block, and what continuing the program needs."""

    motion: int | None  # 0..3, 73/81/82/83 canned cycles; None before the first motion code
    absolute: bool  # G90 / G91
    inch: bool  # G20 / G21
    feed: float | None  # F in mm (per minute G94, per revolution G95) or 1/min (G93)
    spindle_rpm: float
    spindle: str  # "CW", "CCW" or "STOP"
    coolant: bool  # mist or flood
    tool: int | None  # tool in the spindle (after M6); None = unknown
    work_offset: int = 0  # active work offset, 0 .. 105
    plane: int = 17
    feed_mode: int = 94
    retract: int = 98  # G98 / G99
    cutter_comp: int = 40
    rotation: tuple[float, float, float] | None = None  # G68 X Y R (work mm, degrees)
    cycle: tuple[float | None, ...] = (None, None, None, None)  # R, Z (work mm), Q mm, P s
    cycle_initial_z: float | None = None  # machine Z a G98 cycle returns to
    selected_tool: int | None = None
    mist: bool = False
    flood: bool = False
    clamp_open: bool = False
    door_open: bool = False
    outputs: frozenset[int] = frozenset()

    def g_codes(self) -> list[str]:
        """The active modal G codes as labels, like a control's status line."""
        names = {0: "G00 Rapid", 1: "G01 Linear", 2: "G02 CW Arc", 3: "G03 CCW Arc", **CYCLES}
        codes = [names[self.motion]] if self.motion is not None else ["G80 No Motion"]
        codes += [
            {17: "G17 XY Plane", 18: "G18 ZX Plane", 19: "G19 YZ Plane"}[self.plane],
            "G90 Absolute" if self.absolute else "G91 Incremental",
            {93: "G93 Inverse Time", 94: "G94 Units/Min", 95: "G95 Units/Rev"}[self.feed_mode],
            "G20 Inch" if self.inch else "G21 Metric",
            {40: "G40 No Cutter Comp", 41: "G41 Comp Left", 42: "G42 Comp Right"}[self.cutter_comp],
            f"{WORK_OFFSET_NAMES[self.work_offset]} Work Offset",
        ]
        if self.motion in CYCLES:
            codes.append("G98 Initial Z" if self.retract == 98 else "G99 R Plane")
        if self.rotation is not None:
            codes.append(f"G68 R{self.rotation[2]:g}")
        return codes


Position = tuple[float, ...]


# --- Reading a line ----------------------------------------------------------------


def strip_comments(text: str, line: int) -> str:
    """The line without its ( ) comments. Nested or unclosed comments, ';' and
    unprintable characters make the line unreadable (NcError)."""
    result: list[str] = []
    in_comment = False
    for char in text:
        if in_comment:
            if char == "(":
                raise NcError(line, "comments cannot be nested.")
            if char == ")":
                in_comment = False
        elif char == "(":
            in_comment = True
        elif char == ")":
            raise NcError(line, "')' without '('.")
        elif not (char.isprintable() or char in "\t\r\n") or ord(char) > 126:
            raise NcError(line, f"unprintable character {char!r}.")
        else:
            result.append(char)
    if in_comment:
        raise NcError(line, "comment is not closed with ')'.")
    return "".join(result)


def parse_message(text: str) -> tuple[str, bool] | None:
    """MSG line: (text cut to 34 characters, shown on the screen) or None."""
    match = MESSAGE_RE.match(text.rstrip("\r\n"))
    if not match:
        return None
    where = (match.group(1) or "S").upper()
    return (match.group(2) or "").strip()[:MESSAGE_LENGTH], "S" in where


def parse_block(text: str, line: int) -> list[tuple[str, float]]:
    """Split one block into (letter, value) words. Returns [] for empty blocks and %
    lines; raises NcError for a line that cannot be read."""
    body = strip_comments(text, line).strip()
    if not body or body == "%":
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


def expand_subprograms(lines: list[str], folder: Path | None) -> tuple[list[str], list[int]]:
    """M98 P<n> L<count>: the sub-program <n>.nc from folder (the main program's
    folder), up to its M99, inserted after the M98 line count times, nested up to 5
    levels. Returns the flat program and, per flat line, the line of the main program
    it belongs to. A missing sub-program becomes a message and M00 (the MASSO shows an
    error and goes into Feed Hold)."""
    flat: list[str] = []
    origin: list[int] = []

    def add(source: list[str], main_line: int | None, depth: int) -> None:
        for number, text in enumerate(source, start=1):
            here = number if main_line is None else main_line
            flat.append(text)
            origin.append(here)
            if main_line is not None and parse_message(text) is None and _has_m(text, 99.0):
                return
            if parse_message(text) is not None or not _has_m(text, 98.0):
                continue
            values = dict(_words(text))
            program = values.get("P")
            count = values.get("L", 1.0)
            name = f"{int(program)}.nc" if program is not None and program == int(program) else "?"
            path = folder / name if folder is not None and name != "?" else None
            if depth >= SUBPROGRAM_DEPTH:
                problem = "sub-programs nested too deep"
            elif path is None or not path.is_file():
                problem = f"sub-program {name} not found"
            else:
                problem = ""
            if problem:
                flat.extend([f"MSG {problem}", "M00"])
                origin.extend([here, here])
                continue
            sub = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            for _ in range(max(int(count), 0)):
                add(sub, here, depth + 1)

    add(list(lines), None, 0)
    return flat, origin


def _words(text: str) -> list[tuple[str, float]]:
    try:
        return parse_block(text, 0)
    except NcError:
        return []


def _has_m(text: str, code: float) -> bool:
    return any(letter == "M" and round(value, 1) == code for letter, value in _words(text))


# --- Cutter compensation geometry --------------------------------------------------


@dataclass
class _Segment:
    """A programmed XY move while G41/G42 is on (machine coordinates)."""
    line: int
    start: tuple[float, float]
    end: tuple[float, float]
    center: tuple[float, float] | None  # None: straight
    clockwise: bool
    feed: float
    rapid: bool


def _unit(dx: float, dy: float) -> tuple[float, float]:
    length = math.hypot(dx, dy)
    return (dx / length, dy / length) if length > 1e-12 else (0.0, 0.0)


def _tangent(segment: _Segment, at_end: bool) -> tuple[float, float]:
    if segment.center is None:
        return _unit(segment.end[0] - segment.start[0], segment.end[1] - segment.start[1])
    point = segment.end if at_end else segment.start
    ux, uy = _unit(point[0] - segment.center[0], point[1] - segment.center[1])
    return (uy, -ux) if segment.clockwise else (-uy, ux)


def _offset(segment: _Segment, distance: float, line: int) -> _Segment:
    """The segment moved sideways by distance (positive: to the left of travel)."""
    if segment.center is None:
        tx, ty = _tangent(segment, False)
        nx, ny = -ty * distance, tx * distance
        return _Segment(segment.line, (segment.start[0] + nx, segment.start[1] + ny),
                        (segment.end[0] + nx, segment.end[1] + ny), None, False, segment.feed,
                        segment.rapid)
    cx, cy = segment.center
    radius = math.dist(segment.start, segment.center)
    new_radius = radius + distance if segment.clockwise else radius - distance
    if new_radius <= 1e-6:
        raise NcAlarm(line, f"the cutter is too large for the arc of line {segment.line}.")

    def moved(point: tuple[float, float]) -> tuple[float, float]:
        ux, uy = _unit(point[0] - cx, point[1] - cy)
        return (cx + ux * new_radius, cy + uy * new_radius)

    return _Segment(segment.line, moved(segment.start), moved(segment.end), segment.center,
                    segment.clockwise, segment.feed, segment.rapid)


def _intersections(a: _Segment, b: _Segment) -> list[tuple[float, float]]:
    """Points where the (infinite) line or full circle of a meets that of b."""
    def circle(s: _Segment) -> tuple[tuple[float, float], float]:
        assert s.center is not None
        return s.center, math.dist(s.start, s.center)

    if a.center is None and b.center is None:
        (x1, y1), (x2, y2) = a.start, a.end
        (x3, y3), (x4, y4) = b.start, b.end
        det = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(det) < 1e-12:
            return []
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / det
        return [(x1 + t * (x2 - x1), y1 + t * (y2 - y1))]
    if a.center is None or b.center is None:
        line_seg, arc_seg = (a, b) if a.center is None else (b, a)
        (cx, cy), r = circle(arc_seg)
        (x1, y1), (x2, y2) = line_seg.start, line_seg.end
        dx, dy = x2 - x1, y2 - y1
        fx, fy = x1 - cx, y1 - cy
        qa = dx * dx + dy * dy
        qb = 2 * (fx * dx + fy * dy)
        qc = fx * fx + fy * fy - r * r
        disc = qb * qb - 4 * qa * qc
        if qa < 1e-12 or disc < 0:
            return []
        root = math.sqrt(disc)
        return [(x1 + t * dx, y1 + t * dy) for t in ((-qb - root) / (2 * qa), (-qb + root) / (2 * qa))]
    (c0, r0), (c1, r1) = circle(a), circle(b)
    d = math.dist(c0, c1)
    if d < 1e-12 or d > r0 + r1 or d < abs(r0 - r1):
        return []
    along = (r0 * r0 - r1 * r1 + d * d) / (2 * d)
    h = math.sqrt(max(r0 * r0 - along * along, 0.0))
    mx = c0[0] + along * (c1[0] - c0[0]) / d
    my = c0[1] + along * (c1[1] - c0[1]) / d
    ox, oy = h * (c1[1] - c0[1]) / d, -h * (c1[0] - c0[0]) / d
    return [(mx + ox, my + oy), (mx - ox, my - oy)]


# --- Compiler -------------------------------------------------------------------------


@dataclass
class _State:
    position: tuple[float, ...]
    motion: int | None = None
    absolute: bool = True
    inch: bool = False
    feed: float | None = None
    feed_mode: int = 94
    spindle_rpm: float = 0.0
    spindle: str = "STOP"
    mist: bool = False
    flood: bool = False
    selected_tool: int | None = None
    loaded_tool: int | None = None
    plane: int = 17
    retract: int = 98
    active: int = 0
    offsets: list[tuple[float, ...]] = field(default_factory=list)
    temporary: tuple[float, ...] = ()
    rotation: tuple[float, float, float] | None = None
    cycle: tuple[float | None, ...] = (None, None, None, None)
    cycle_initial_z: float | None = None
    comp: int = 40
    comp_radius: float = 0.0
    comp_items: list = field(default_factory=list)
    clamp_open: bool = False
    door_open: bool = False
    outputs: frozenset[int] = frozenset()
    skip_lines: int = 0
    ended: bool = False


class _Compiler:
    def __init__(self, start: Position, limits, rapid_feed: float, default_feed: float | None,
                 available_tools: set[int] | None, home: tuple[float, ...],
                 parking: tuple[float, ...], tool_diameters: dict[int, float],
                 tool_offsets: dict[int, float] | None = None) -> None:
        self.size = len(start)
        self.axes = ALL_AXES[:self.size]
        self.limits = tuple(limits) + (None,) * (self.size - len(tuple(limits)))
        # a rotary axis without limits is one the machine does not have
        self.available = {axis for index, axis in enumerate(self.axes)
                          if index < len(AXES) or self.limits[index] is not None}
        self.rapid_feed = rapid_feed
        self.default_feed = default_feed
        self.available_tools = available_tools
        self.home = home
        self.parking = parking
        self.tool_diameters = tool_diameters
        self.tool_offsets = dict(tool_offsets or {})
        self.steps: list[Step] = []
        self.state = _State(tuple(float(v) for v in start))

    # --- coordinates --------------------------------------------------------

    def tool_offset(self) -> float:
        """Z tool length offset of the tool in the spindle (MASSO Auto Tool Zero: its
        measured length minus the reference length; 0 when it was not measured)."""
        return self.tool_offsets.get(self.state.loaded_tool or 0, 0.0)

    def effective(self) -> tuple[float, ...]:
        s = self.state
        offset = [o + t for o, t in zip(s.offsets[s.active], s.temporary)]
        if len(offset) > 2:
            offset[2] += self.tool_offset()
        return tuple(offset)

    def rotate(self, work: list[float], inverse: bool = False) -> list[float]:
        rotation = self.state.rotation
        if rotation is None:
            return work
        cx, cy, degrees = rotation
        angle = math.radians(-degrees if inverse else degrees)
        x, y = work[0] - cx, work[1] - cy
        work = list(work)
        work[0] = cx + x * math.cos(angle) - y * math.sin(angle)
        work[1] = cy + x * math.sin(angle) + y * math.cos(angle)
        return work

    def program_position(self) -> list[float]:
        """The current position in program coordinates (work, before G68)."""
        work = [p - o for p, o in zip(self.state.position, self.effective())]
        return self.rotate(work, inverse=True)

    def to_machine(self, program: list[float]) -> tuple[float, ...]:
        work = self.rotate(list(program))
        return tuple(round(w + o, 9) + 0.0 for w, o in zip(work, self.effective()))

    def scale(self) -> float:
        return MM_PER_INCH if self.state.inch else 1.0

    def snap(self, point: tuple[float, ...]) -> tuple[float, ...]:
        """The point with values up to TRAVEL_SNAP beyond a travel end put onto that end,
        so a program value rounded to 3 decimals can still reach the end of the travel."""
        values = list(point)
        for index, value in enumerate(values[:self.size]):
            limit = self.limits[index]
            if limit is None:
                continue
            low, high = limit
            if low - TRAVEL_SNAP <= value < low:
                values[index] = low
            elif high < value <= high + TRAVEL_SNAP:
                values[index] = high
        return tuple(values)

    def check(self, line: int, point: tuple[float, ...]) -> None:
        for index, value in enumerate(point[:self.size]):
            limit = self.limits[index]
            if limit is None:
                continue
            low, high = limit
            if not low - 1e-6 <= value <= high + 1e-6:
                unit = "mm" if index < 3 else "deg"
                raise NcAlarm(line, f"{self.axes[index]}{value:+.3f} {unit} (machine) is outside the "
                                    f"travel {low:+g} to {high:+g} {unit}.")

    # --- emitting --------------------------------------------------------------

    def emit(self, step: Step) -> None:
        if self.state.comp != 40:
            self.state.comp_items.append(("step", step))
        else:
            self.steps.append(step)

    def move(self, line: int, target: tuple[float, ...], feed: float, rapid: bool) -> None:
        s = self.state
        target = self.snap(target)
        if math.dist(target, s.position) <= 1e-9:
            return
        self.check(line, target)
        self.emit(Move(line, s.position, target, feed, rapid))
        s.position = target

    def rapid(self, line: int, target: tuple[float, ...]) -> None:
        self.move(line, target, self.rapid_feed, True)

    def path_feed(self, line: int, values: dict[str, float], start: tuple[float, ...],
                  end: tuple[float, ...], length: float | None = None) -> float:
        """mm/min (degrees/min for A/B alone) of a feed move, limited to the rapid feed."""
        s = self.state
        if s.feed_mode == 93:
            if "F" not in values or values["F"] <= 0:
                raise NcError(line, "G93 needs F on every feed move.")
            distance = travel(start, end) if length is None else length
            feed = distance * values["F"]
        elif s.feed_mode == 95:
            if s.feed is None or s.spindle_rpm <= 0:
                raise NcError(line, "G95 needs F (per revolution) and a spindle speed S.")
            feed = s.feed * s.spindle_rpm
        else:
            feed = s.feed if s.feed is not None else self.default_feed
            if feed is None:
                raise NcError(line, "feed move without a feed rate F.")
        return min(feed, self.rapid_feed) if feed > 0 else self.rapid_feed

    # --- one block ---------------------------------------------------------------

    def block(self, line: int, text: str) -> None:
        s = self.state
        message = parse_message(text)
        if message is not None:
            self.emit(Message(line, *message))
            return
        words = parse_block(text, line)
        if not words:
            return
        g_codes: list[float] = []
        m_codes: list[float] = []
        values: dict[str, float] = {}
        t_index = m6_index = None
        for index, (letter, value) in enumerate(words):
            if letter == "G":
                g_codes.append(round(value, 2))
            elif letter == "M":
                m_codes.append(round(value, 2))
                if round(value, 2) == 6.0:
                    m6_index = index
            elif letter == "N":
                continue
            elif letter in self.available or letter in INCREMENTAL_AXES or letter in "IJKRPQLFSTD":
                if letter in values:
                    raise NcError(line, f"{letter} appears twice in one block.")
                if letter == "T":
                    t_index = index
                values[letter] = value
            elif letter in ROTARY_AXES:
                raise NcError(line, f"this machine has no {letter} axis.")
            else:
                raise NcError(line, f"word {letter} is not supported.")

        groups: dict[str, float] = {}

        def group(name: str, code: float) -> None:
            if name in groups:
                raise NcError(line, f"G{groups[name]:g} and G{code:g} in one block.")
            groups[name] = code

        for code in g_codes:
            if code in OTHER_MACHINE_G:
                raise NcError(line, f"G{code:g} is only for a {OTHER_MACHINE_G[code]} machine.")
            if code in (0, 1, 2, 3, 38.2, 38.6, 38.7, 73, 80, 81, 82, 83):
                group("motion", code)
            elif code in (17, 18, 19):
                group("plane", code)
            elif code in (20, 21):
                group("units", code)
            elif code in (90, 91):
                group("distance", code)
            elif code in (93, 94, 95):
                group("feed", code)
            elif code in (40, 41, 42):
                group("comp", code)
            elif code in WORK_OFFSET_CODES or code == 54.1:
                group("offset", code)
            elif code in (98, 99):
                group("retract", code)
            elif code in (68, 69):
                group("rotation", code)
            elif code in (4, 10, 28, 30, 53, 92, 92.1):
                group("other", code)
            else:
                raise NcError(line, f"G{code:g} is not supported.")
        stops = []
        spindle_codes = []
        coolant_codes = []
        tool_codes = []
        other_m = []
        for code in m_codes:
            if code in OTHER_MACHINE_M:
                raise NcError(line, f"M{code:g} is only for a {OTHER_MACHINE_M[code]} machine.")
            if code in (0, 1, 2, 30):
                stops.append(int(code))
            elif code in (3, 4, 5):
                spindle_codes.append(int(code))
            elif code in (7, 8, 9):
                coolant_codes.append(int(code))
            elif code in (6, 6.1):
                tool_codes.append(code)
            elif code in (10, 11, 62, 63, 64, 65, 66, 85, 86, 98, 99):
                other_m.append(int(code))
            else:
                raise NcError(line, f"M{code:g} is not supported.")
        if len(stops) > 1 or len(spindle_codes) > 1 or len(tool_codes) > 1:
            raise NcError(line, "two M codes of the same kind in one block.")
        waits = 66 in other_m
        uses_p = [name for name, used in (
            ("G04", groups.get("other") == 4), ("G10", groups.get("other") == 10),
            ("G54.1", groups.get("offset") == 54.1), ("G41/G42", groups.get("comp") in (41, 42)),
            ("cycle", groups.get("motion") in (82,)),
            ("M62..M66", any(c in (62, 63, 64, 65, 66) for c in other_m)), ("M98", 98 in other_m)) if used]
        if len(uses_p) > 1:
            raise NcError(line, f"P is used by {' and '.join(uses_p)} in one block.")

        if "units" in groups:  # the block's own G20 / G21 applies to all its words
            s.inch = groups["units"] == 20
        scale = self.scale()
        # 1. feed mode, feed, spindle speed, tool
        if "feed" in groups and int(groups["feed"]) != s.feed_mode:
            s.feed_mode = int(groups["feed"])
            s.feed = None if s.feed_mode != 94 else self.default_feed  # F means something else now
        if "F" in values:
            if values["F"] <= 0:
                raise NcError(line, "feed rate F must be greater than 0.")
            s.feed = values["F"] * (1.0 if s.feed_mode == 93 else scale)
        if "S" in values and not waits:
            if values["S"] < 0:
                raise NcError(line, "spindle speed S must not be negative.")
            s.spindle_rpm = values["S"]
        new_tool = None
        if "T" in values:
            number = values["T"]
            if number != int(number) or not (0 <= number <= MAX_TOOL or int(number) in MULTI_HEAD_TOOLS
                                              or int(number) in ACCESSORY_TOOLS):
                raise NcError(line, f"T{number:g} is not a tool number.")
            number = int(number)
            if self.available_tools is not None and number not in self.available_tools | {0}:
                known = ", ".join(f"T{t}" for t in sorted(self.available_tools)) or "none"
                raise NcAlarm(line, f"tool T{number} is not in the CAD model (tools: {known}).")
            new_tool = number
        t_after_m6 = new_tool is not None and m6_index is not None and t_index is not None and t_index > m6_index
        if new_tool is not None and not t_after_m6:
            s.selected_tool = new_tool
        # 2. tool change
        if tool_codes == [6.0]:
            if s.selected_tool is None:
                raise NcError(line, "M06 without a tool number T before it.")
            if s.selected_tool != s.loaded_tool:
                self.emit(ToolChange(line, s.selected_tool))
                s.loaded_tool = s.selected_tool
        elif tool_codes == [6.1] and s.loaded_tool != 0:
            self.emit(ToolChange(line, 0))
            s.loaded_tool = 0
        if t_after_m6:
            s.selected_tool = new_tool
        # 3. spindle, coolant, clamp, outputs, door
        if spindle_codes:
            code = spindle_codes[0]
            if code == 5:
                s.spindle = "STOP"
            elif s.clamp_open:
                s.spindle = "STOP"
                self.emit(Message(line, "Clamp open: the spindle does not start."))
            else:
                s.spindle = "CW" if code == 3 else "CCW"
        for code in coolant_codes:
            if code == 7:
                s.mist = True
            elif code == 8:
                s.flood = True
            else:
                s.mist = s.flood = False
        for code in other_m:
            if code == 10:
                s.clamp_open = False
                self.emit(Message(line, "Clamp closed (M10)."))
            elif code == 11:
                if s.spindle != "STOP":
                    self.emit(Message(line, "Spindle running: the clamp stays closed."))
                else:
                    s.clamp_open = True
                    self.emit(Message(line, "Clamp open (M11)."))
            elif code in (62, 63, 64, 65):
                number = values.get("P")
                if number is None or number != int(number) or int(number) not in OUTPUTS:
                    raise NcError(line, f"M{code} needs an output P1 to P16.")
                on = code in (62, 64)
                outputs = set(s.outputs)
                (outputs.add if on else outputs.discard)(int(number))
                s.outputs = frozenset(outputs)
                when = " with the next move" if code in (62, 63) else ""
                self.emit(Message(line, f"Output {int(number)} {'ON' if on else 'OFF'}{when}."))
            elif code in (85, 86):
                s.door_open = code == 85
                self.emit(Message(line, "Door open (M85)." if code == 85 else "Door close (M86)."))
        # 4. dwell and wait
        if groups.get("other") == 4:
            if "P" not in values or values["P"] < 0:
                raise NcError(line, "G04 needs a dwell time P in milliseconds.")
            self.emit(Dwell(line, values["P"] / 1000.0))
        if waits:
            number, mode, timeout = values.get("P"), values.get("L"), values.get("Q")
            if number is None or number != int(number) or int(number) not in OUTPUTS:
                raise NcError(line, "M66 needs an input P1 to P16.")
            if mode not in (1, 2, 3, 4):
                raise NcError(line, "M66 needs L1 to L4.")
            if timeout is None or timeout < 1:
                raise NcError(line, "M66 needs a timeout Q of 1 ms or more.")
            if mode == 4:  # the input is low: met at once (the simulation has no inputs)
                s.skip_lines = int(values.get("S", 0))
                self.emit(Message(line, f"Input {int(number)} is low: "
                                        f"{s.skip_lines} line(s) skipped."))
            else:
                self.emit(Message(line, f"Waiting for input {int(number)} "
                                        f"(no inputs in the simulation)."))
                self.emit(Dwell(line, timeout / 1000.0))
        # 5. plane, units, cutter compensation, work offset, distance, retract, rotation
        if "plane" in groups:
            s.plane = int(groups["plane"])
        if "comp" in groups:
            code = int(groups["comp"])
            if code == 40:
                if s.comp != 40:
                    self.flush_compensation(line)
            else:
                if s.plane != 17:
                    raise NcError(line, f"G{code} works only in the XY plane (G17).")
                if s.comp != 40:
                    self.flush_compensation(line)
                tool = s.loaded_tool or 0
                s.comp_radius = self.tool_diameters.get(tool, 0.0) / 2 + values.get("P", 0.0) * scale
                s.comp = code
                s.comp_items = []
        if "offset" in groups:
            code = groups["offset"]
            if code == 54.1:
                number = values.get("P")
                if number is None or number != int(number) or not 1 <= number <= EXTENDED_OFFSETS:
                    raise NcError(line, "G54.1 needs P1 to P100.")
                index = len(WORK_OFFSET_CODES) + int(number) - 1
            else:
                index = WORK_OFFSET_CODES.index(code)
            if s.comp != 40:
                raise NcError(line, "no work offset change while cutter compensation is on.")
            if index != s.active:
                s.active = index
                self.emit(SelectWorkOffset(line, index, s.offsets[index]))
        if "distance" in groups:
            s.absolute = groups["distance"] == 90
        if "retract" in groups:
            s.retract = int(groups["retract"])
        if "rotation" in groups:
            if s.comp != 40:
                raise NcError(line, "no G68/G69 while cutter compensation is on.")
            if groups["rotation"] == 69:
                s.rotation = None
            else:
                if "R" not in values or not -360 <= values["R"] <= 360:
                    raise NcError(line, "G68 needs an angle R from -360 to 360.")
                s.rotation = (values.get("X", 0.0) * scale, values.get("Y", 0.0) * scale, values["R"])
                return  # X and Y are the rotation point, not a move
        # 6. G10, G92
        other = groups.get("other")
        if other == 10:
            self.set_offset(line, values, groups)
            values = {}
        elif other in (92, 92.1):
            if s.comp != 40:
                raise NcError(line, "no G92 while cutter compensation is on.")
            if other == 92.1:
                s.temporary = (0.0,) * self.size
            else:
                given = [i for i, axis in enumerate(self.axes) if axis in values]
                if not given:
                    raise NcError(line, "G92 needs the axis values.")
                temporary = list(s.temporary)
                base = s.offsets[s.active]
                for index in given:
                    value = values[self.axes[index]] * (scale if index < 3 else 1.0)
                    length = self.tool_offset() if index == 2 else 0.0
                    temporary[index] = round(s.position[index] - base[index] - length - value, 9) + 0.0
                s.temporary = tuple(temporary)
            self.emit(SetTemporaryOffset(line, s.temporary))
            values = {}
        # 7. motion
        self.motion(line, values, groups)
        # 8. stops
        if stops:
            code = stops[0]
            if code in (0, 1):
                self.emit(Pause(line, optional=code == 1))
            else:
                if s.comp != 40:
                    self.flush_compensation(line)
                repeat = values.get("L", 1.0) if code == 30 else 1.0
                if repeat < 0 or repeat != int(repeat):
                    raise NcError(line, "M30 L must be a whole number (0 = repeat until stopped).")
                self.emit(ProgramEnd(line, int(repeat)))
                s.spindle, s.mist, s.flood = "STOP", False, False
                s.ended = True

    def set_offset(self, line: int, values: dict[str, float], groups: dict[str, float]) -> None:
        s = self.state
        if "motion" in groups:
            raise NcError(line, "G10 cannot share a block with a motion code.")
        mode, number = values.get("L"), values.get("P")
        if mode is None or round(mode, 1) not in (2, 2.1, 20, 20.1):
            raise NcError(line, "G10 needs L2, L2.1, L20 or L20.1.")
        mode = round(mode, 1)
        extended = mode >= 20
        highest = EXTENDED_OFFSETS if extended else len(WORK_OFFSET_CODES)
        if number is None or number != int(number) or not 0 <= number <= highest:
            raise NcError(line, f"G10 L{mode:g} needs P0 to P{highest}.")
        if number == 0:
            target = s.active
        else:
            target = int(number) - 1 + (len(WORK_OFFSET_CODES) if extended else 0)
        scale = self.scale()
        new = list(s.offsets[target])
        given = False
        for index, axis in enumerate(self.axes):
            if axis in values:
                given = True
                value = values[axis] * (scale if index < 3 else 1.0)
                if mode in (2.1, 20.1):  # the current position, shifted by the value
                    value = s.position[index] - s.temporary[index] + value
                    if index == 2:
                        value -= self.tool_offset()  # the tool tip's position
                new[index] = round(value, 9) + 0.0
        if not given:
            raise NcError(line, "G10 needs at least one axis value.")
        s.offsets[target] = tuple(new)
        self.emit(SetWorkOffset(line, tuple(new), target))

    def motion(self, line: int, values: dict[str, float], groups: dict[str, float]) -> None:
        s = self.state
        other = groups.get("other")
        code = groups.get("motion")
        axis_words = [axis for axis in self.axes if axis in values]
        incremental = [letter for letter in INCREMENTAL_AXES if letter in values]
        for letter in incremental:
            if AXES[INCREMENTAL_AXES[letter]] in values:
                raise NcError(line, f"{AXES[INCREMENTAL_AXES[letter]]} and {letter} in one block.")
        has_axes = bool(axis_words or incremental)
        if other in (28, 30):
            if code is not None:
                raise NcError(line, f"G{other:g} cannot share a block with a motion code.")
            self.no_compensation(line, f"G{other:g}")
            if other == 28:
                self.home_return(line, values, axis_words)
            else:
                if has_axes:
                    raise NcError(line, "G30 takes no axis values.")
                self.park(line)
            return
        if other == 53:
            self.machine_move(line, values, code, axis_words, incremental)
            return
        if code == 80:
            s.motion = 0
            code = None
        if code in (38.2, 38.6, 38.7):
            self.probe(line, code, values, axis_words, incremental)
            return
        if code is not None:
            if int(code) in CYCLES and s.motion not in CYCLES:
                s.cycle_initial_z = s.position[2]
            s.motion = int(code)
        if s.motion in CYCLES:
            if has_axes or "R" in values:
                self.cycle(line, values, axis_words, incremental)
            return
        if not has_axes:
            if code in (2.0, 3.0):
                raise NcError(line, f"G0{int(code)} needs an end point.")
            return
        if s.motion is None:
            raise NcError(line, "axis move without a motion code (G00, G01, G02 or G03).")
        target_program = self.program_position()
        for index, axis in enumerate(self.axes):
            if axis in values:
                value = values[axis] * (self.scale() if index < 3 else 1.0)
                target_program[index] = value if s.absolute else target_program[index] + value
        for letter in incremental:
            target_program[INCREMENTAL_AXES[letter]] += values[letter] * self.scale()
        if s.motion in (2, 3):
            self.arc(line, values, target_program, axis_words)
            return
        target = self.to_machine(target_program)
        if s.comp != 40:
            self.compensated_line(line, values, target)
            return
        if s.motion == 0:
            self.rapid(line, target)
        else:
            self.move(line, target, self.path_feed(line, values, s.position, target), False)

    def no_compensation(self, line: int, what: str) -> None:
        if self.state.comp != 40:
            raise NcError(line, f"{what} is not allowed while cutter compensation is on.")

    def home_return(self, line: int, values: dict[str, float], axis_words: list[str]) -> None:
        """G28: intermediate point (work coordinates, or incremental in G91), then home:
        Z first, then the other axes together. Only the axes given move."""
        s = self.state
        scale = self.scale()
        home = list(self.home) + [0.0] * (self.size - len(self.home))
        axes = [i for i, axis in enumerate(self.axes) if axis in values] or list(range(self.size))
        if axis_words:
            program = self.program_position()
            for index in axes:
                value = values[self.axes[index]] * (scale if index < 3 else 1.0)
                program[index] = value if s.absolute else program[index] + value
            via = self.to_machine(program)
            point = list(s.position)
            for index in axes:
                point[index] = via[index]
            self.rapid(line, tuple(point))
        if 2 in axes:
            self.rapid(line, (*s.position[:2], home[2], *s.position[3:]))
        point = list(s.position)
        unwind = []
        for index in axes:
            if index >= 3 and self.limits[index] is not None and math.isinf(self.limits[index][1]):
                turns = round((s.position[index] - home[index]) / 360.0)
                point[index] = home[index] + turns * 360.0  # nearest whole turn
                if turns:
                    unwind.append(index)
            else:
                point[index] = home[index]
        self.rapid(line, tuple(point))
        if unwind:
            reset = list(s.position)
            for index in unwind:
                reset[index] = home[index]
            self.emit(Jump(line, s.position, tuple(reset), self.rapid_feed, True))
            s.position = tuple(reset)

    def park(self, line: int) -> None:
        """G30: Z up to home Z, X Y (A B) to the parking position, then Z down to it."""
        s = self.state
        home = list(self.home) + [0.0] * (self.size - len(self.home))
        parking = list(self.parking) + [0.0] * (self.size - len(self.parking))
        self.rapid(line, (*s.position[:2], home[2], *s.position[3:]))
        self.rapid(line, (parking[0], parking[1], s.position[2], *parking[3:self.size]))
        self.rapid(line, (*s.position[:2], parking[2], *s.position[3:]))

    def machine_move(self, line: int, values: dict[str, float], code: float | None,
                     axis_words: list[str], incremental: list[str]) -> None:
        """G53: this line's G00 / G01 to machine coordinates."""
        s = self.state
        self.no_compensation(line, "G53")
        mode = int(code) if code is not None else s.motion
        if mode not in (0, 1) or incremental:
            raise NcError(line, "G53 needs G00 or G01 and X Y Z A B.")
        if code is not None:
            s.motion = mode
        target = list(s.position)
        for index, axis in enumerate(self.axes):
            if axis in values:
                target[index] = values[axis] * (self.scale() if index < 3 else 1.0)
        target = tuple(target)
        if mode == 0:
            self.rapid(line, target)
        else:
            self.move(line, target, self.path_feed(line, values, s.position, target), False)

    def probe(self, line: int, code: float, values: dict[str, float], axis_words: list[str],
              incremental: list[str]) -> None:
        s = self.state
        self.no_compensation(line, f"G{code:g}")
        rotary = [axis for axis in axis_words if axis in ROTARY_AXES]
        if rotary:
            raise NcError(line, f"G{code:g} cannot move the rotary axes.")
        if s.feed_mode != 94:
            raise NcError(line, f"G{code:g} needs the feed in units per minute (G94).")
        feed = self.path_feed(line, values, s.position, s.position)
        if code == 38.7:
            if axis_words or incremental:
                raise NcError(line, "G38.7 takes only F.")
            self.steps.append(CenterProbe(line, s.position, feed))
            return
        if not axis_words and not incremental:
            raise NcError(line, f"G{code:g} needs a target.")
        if code == 38.2:  # always machine coordinates
            if incremental:
                raise NcError(line, "G38.2 targets are machine coordinates (no U V W).")
            target = list(s.position)
            for index, axis in enumerate(self.axes):
                if axis in values:
                    target[index] = values[axis] * self.scale()
        else:  # G38.6: work coordinates
            program = self.program_position()
            for index, axis in enumerate(self.axes):
                if axis in values:
                    value = values[axis] * self.scale()
                    program[index] = value if s.absolute else program[index] + value
            for letter in incremental:
                program[INCREMENTAL_AXES[letter]] += values[letter] * self.scale()
            target = list(self.to_machine(program))
        target = self.snap(tuple(round(v, 9) + 0.0 for v in target))
        if math.dist(target, s.position) <= 1e-9:
            raise NcError(line, "the probe target is the current position.")
        self.check(line, target)
        self.steps.append(Probe(line, s.position, target, feed, False, True, code == 38.6))
        s.position = target

    def arc(self, line: int, values: dict[str, float], target_program: list[float],
            axis_words: list[str]) -> None:
        s = self.state
        (first, second), normal, letters = PLANES[s.plane]
        if s.rotation is not None and s.plane != 17:
            raise NcError(line, "arcs with G68 only in the XY plane (G17).")
        if any(axis in ROTARY_AXES for axis in axis_words):
            raise NcError(line, f"G0{s.motion} arcs cannot move the rotary axes.")
        wrong = [letter for letter in "IJK" if letter in values and letter not in letters]
        if wrong:
            raise NcError(line, f"{'/'.join(wrong)} is not used in the G{s.plane} plane.")
        if "P" in values:
            raise NcError(line, "P is not used in arcs.")
        start_program = self.program_position()
        has_center = any(letter in values for letter in letters)
        scale = self.scale()
        start2 = (start_program[first], start_program[second])
        end2 = (target_program[first], target_program[second])
        clockwise = s.motion == 2
        if "R" in values:
            if has_center:
                raise NcError(line, "R and I/J/K in one arc.")
            radius = values["R"] * scale
            chord = math.dist(start2, end2)
            if radius <= 0 or chord < 1e-9 or chord > 2 * radius + ARC_RADIUS_TOLERANCE_MM:
                raise NcError(line, "this R arc is not possible.")
            half = chord / 2
            height = math.sqrt(max(radius * radius - half * half, 0.0))
            dx, dy = (end2[0] - start2[0]) / chord, (end2[1] - start2[1]) / chord
            side = -1.0 if clockwise else 1.0  # the short arc's centre: right of the chord for G02
            center2 = (start2[0] + dx * half - dy * height * side, start2[1] + dy * half + dx * height * side)
            sweep = arc_sweep(start2, end2, center2, clockwise)
            if abs(math.degrees(sweep)) > R_ARC_MAX_DEG + 1e-6:
                raise NcError(line, "R arcs over 90 degrees are not supported: use I J K.")
        else:
            if not has_center:
                raise NcError(line, f"G0{s.motion} needs the centre ({'/'.join(letters)}) or R.")
            center2 = (start2[0] + values.get(letters[0], 0.0) * scale,
                       start2[1] + values.get(letters[1], 0.0) * scale)
            start_radius = math.dist(start2, center2)
            if start_radius < ARC_RADIUS_TOLERANCE_MM:
                raise NcError(line, "arc radius is zero.")
            if abs(start_radius - math.dist(end2, center2)) > ARC_RADIUS_TOLERANCE_MM:
                raise NcError(line, "the arc end point is not on the circle.")
            sweep = arc_sweep(start2, end2, center2, clockwise)
        # Centre to machine coordinates (G68 rotates in XY only).
        center_program = list(start_program)
        center_program[first], center_program[second] = center2
        center_machine = self.to_machine(center_program)
        center = (center_machine[first], center_machine[second])
        target = self.to_machine(target_program)
        if s.comp != 40:
            if s.plane != 17 or abs(target[2] - s.position[2]) > 1e-9:
                raise NcError(line, "with cutter compensation, arcs only in XY without Z.")
            feed = self.path_feed(line, values, s.position, target,
                                  math.dist(start2, center2) * abs(sweep))
            s.comp_items.append(("segment", _Segment(line, tuple(s.position[:2]), tuple(target[:2]),
                                                     center, clockwise, feed, False)))
            s.position = target
            return
        plane = (first, second, normal)
        length = math.hypot(math.dist(start2, center2) * abs(sweep), target[normal] - s.position[normal])
        arc = Arc(line, s.position, target, center, sweep,
                  self.path_feed(line, values, s.position, target, length), plane=plane)
        for point in arc_extremes(arc):
            self.check(line, point)
        self.emit(arc)
        s.position = target

    def compensated_line(self, line: int, values: dict[str, float], target: tuple[float, ...]) -> None:
        s = self.state
        if any(abs(a - b) > 1e-9 for a, b in zip(target[2:], s.position[2:])):
            raise NcError(line, "no Z, A or B moves while cutter compensation is on.")
        rapid = s.motion == 0
        feed = self.rapid_feed if rapid else self.path_feed(line, values, s.position, target)
        s.comp_items.append(("segment", _Segment(line, tuple(s.position[:2]), tuple(target[:2]),
                                                 None, False, feed, rapid)))
        s.position = target

    def flush_compensation(self, line: int) -> None:
        """G40 (or the end): turn the programmed path into the compensated one."""
        s = self.state
        items, radius, side = s.comp_items, s.comp_radius, 1.0 if s.comp == 41 else -1.0
        s.comp, s.comp_items = 40, []
        segments = [item for kind, item in items if kind == "segment"]
        if not segments:
            for kind, item in items:
                self.steps.append(item)
            return
        z_rest = s.position[2:]

        def point3(xy: tuple[float, float]) -> tuple[float, ...]:
            return (xy[0], xy[1], *z_rest)

        offsets = [None] + [_offset(segment, side * radius, line) for segment in segments[1:]]
        lead_in = segments[0]
        if len(segments) > 1:
            lead_end = offsets[1].start
        else:
            tx, ty = _tangent(lead_in, True)
            lead_end = (lead_in.end[0] - ty * side * radius, lead_in.end[1] + tx * side * radius)
        joins: dict[int, list] = {}
        for index in range(1, len(segments) - 1):
            current, following = offsets[index], offsets[index + 1]
            corner = segments[index].end
            t1, t2 = _tangent(segments[index], True), _tangent(segments[index + 1], False)
            cross = t1[0] * t2[1] - t1[1] * t2[0]
            dot = t1[0] * t2[0] + t1[1] * t2[1]
            if abs(cross) < 1e-9 and dot > 0:
                if math.dist(current.end, following.start) > 1e-9:
                    joins[index] = [("line", current.end, following.start, None, False)]
                continue
            if cross * side < 0:  # outside corner: round it about the corner point
                joins[index] = [("arc", current.end, following.start, corner, side > 0)]
                continue
            points = _intersections(current, following)
            if points:
                meet = min(points, key=lambda p: math.dist(p, corner))
                current.end = meet
                following.start = meet
            else:
                joins[index] = [("line", current.end, following.start, None, False)]
        out: list[Step] = []
        position = s.position

        def add_line(segment_line: int, end: tuple[float, float], feed: float, rapid: bool) -> None:
            nonlocal position
            target = point3(end)
            if math.dist(target, position) > 1e-9:
                out.append(Move(segment_line, position, target, feed, rapid))
                position = target

        def add_arc(segment_line: int, end: tuple[float, float], center: tuple[float, float],
                    clockwise: bool, feed: float) -> None:
            nonlocal position
            target = point3(end)
            if math.dist(target, position) <= 1e-9:
                return
            sweep = arc_sweep(position[:2], end, center, clockwise)
            out.append(Arc(segment_line, position, target, center, sweep, feed))
            position = target

        position = point3(lead_in.start)
        segment_index = 0
        for kind, item in items:
            if kind == "step":
                out.append(item)
                continue
            if segment_index == 0:
                add_line(lead_in.line, lead_end, lead_in.feed, lead_in.rapid)
            else:
                geometry = offsets[segment_index]
                if segment_index - 1 in joins:
                    for join_kind, _start, end, center, clockwise in joins[segment_index - 1]:
                        if join_kind == "arc":
                            add_arc(geometry.line, end, center, clockwise, geometry.feed)
                        else:
                            add_line(geometry.line, end, geometry.feed, geometry.rapid)
                if math.dist(point3(geometry.start), position) > 1e-9:
                    add_line(geometry.line, geometry.start, geometry.feed, geometry.rapid)
                if geometry.center is None:
                    add_line(geometry.line, geometry.end, geometry.feed, geometry.rapid)
                else:
                    add_arc(geometry.line, geometry.end, geometry.center, geometry.clockwise,
                            geometry.feed)
            segment_index += 1
        for step in out:
            if isinstance(step, Arc):
                for point in arc_extremes(step):
                    self.check(step.line, point)
            elif isinstance(step, Move):
                self.check(step.line, step.end)
        self.steps.extend(out)
        s.position = position

    def cycle(self, line: int, values: dict[str, float], axis_words: list[str],
              incremental: list[str]) -> None:
        """G73 / G81 / G82 / G83 at the X Y of this block (K times)."""
        s = self.state
        self.no_compensation(line, f"G{s.motion}")
        if any(axis in ROTARY_AXES for axis in axis_words):
            raise NcError(line, "drilling cycles cannot move the rotary axes.")
        if s.feed_mode == 93:
            raise NcError(line, "drilling cycles do not work in G93.")
        scale = self.scale()
        r_value, z_value, q_value, p_value = s.cycle
        if "R" in values:
            r_value = values["R"] * scale
        if "Z" in values:
            z_value = values["Z"] * scale
        if "Q" in values:
            q_value = values["Q"] * scale
        if "P" in values:
            p_value = values["P"] / 1000.0
        if r_value is None or z_value is None:
            raise NcError(line, f"G{s.motion} needs R and Z.")
        if s.motion in (73, 83) and (q_value is None or q_value <= 0):
            raise NcError(line, f"G{s.motion} needs a peck depth Q greater than 0.")
        repeats = values.get("K", 1.0)
        if repeats < 1 or repeats != int(repeats):
            raise NcError(line, "K must be a whole number of 1 or more.")
        feed = self.path_feed(line, values, s.position, s.position, 1.0)
        s.cycle = (r_value, z_value, q_value, p_value)
        initial_z = s.cycle_initial_z if s.cycle_initial_z is not None else s.position[2]
        work_z = s.position[2] - self.effective()[2]
        if s.absolute:
            r_plane, bottom = r_value, z_value
        else:  # G91: R from the Z at the start, Z from the R plane
            r_plane = work_z + r_value
            bottom = r_plane + z_value
        if bottom > r_plane:
            raise NcError(line, "the hole bottom Z is above the R plane.")
        offset_z = self.effective()[2]
        r_machine, bottom_machine = r_plane + offset_z, bottom + offset_z
        clear_machine = max(initial_z, r_machine) if s.retract == 98 else r_machine
        for _ in range(int(repeats)):
            program = self.program_position()
            for index, axis in enumerate(("X", "Y")):
                if axis in values:
                    value = values[axis] * scale
                    program[index] = value if s.absolute else program[index] + value
            for letter in incremental:
                index = INCREMENTAL_AXES[letter]
                if index < 2:
                    program[index] += values[letter] * scale
            hole = self.to_machine(program)
            if s.position[2] < r_machine:
                self.rapid(line, (*s.position[:2], r_machine, *s.position[3:]))
            self.rapid(line, (hole[0], hole[1], s.position[2], *s.position[3:]))
            self.rapid(line, (*s.position[:2], r_machine, *s.position[3:]))
            if s.motion in (81, 82):
                self.move(line, (*s.position[:2], bottom_machine, *s.position[3:]), feed, False)
                if s.motion == 82 and p_value:
                    self.emit(Dwell(line, p_value))
            else:
                depth = r_machine
                assert q_value is not None
                while depth > bottom_machine + 1e-9:
                    depth = max(depth - q_value, bottom_machine)
                    self.move(line, (*s.position[:2], depth, *s.position[3:]), feed, False)
                    if depth <= bottom_machine + 1e-9:
                        break
                    if s.motion == 73:
                        self.rapid(line, (*s.position[:2], depth + PECK_RETRACT_MM, *s.position[3:]))
                    else:
                        self.rapid(line, (*s.position[:2], r_machine, *s.position[3:]))
                        self.rapid(line, (*s.position[:2], depth + PECK_RETRACT_MM, *s.position[3:]))
            self.rapid(line, (*s.position[:2], clear_machine, *s.position[3:]))

    def modal(self) -> ModalState:
        s = self.state
        return ModalState(
            s.motion, s.absolute, s.inch, s.feed, s.spindle_rpm, s.spindle, s.mist or s.flood,
            s.loaded_tool, s.active, s.plane, s.feed_mode, s.retract, s.comp, s.rotation, s.cycle,
            s.cycle_initial_z, s.selected_tool, s.mist, s.flood, s.clamp_open, s.door_open, s.outputs)


def compile_program(
    lines: list[str],
    start_position: Position,
    limits: tuple[tuple[float, float] | None, ...],
    rapid_feed: float = RAPID_FEED_MM_PER_MIN,
    default_feed: float | None = None,
    available_tools: set[int] | None = None,
    start_tool: int | None = None,
    modal_log: dict[int, ModalState] | None = None,
    first_line: int = 1,
    initial_state: ModalState | None = None,
    work_offsets: list[tuple[float, ...]] | None = None,
    active_offset: int = 0,
    temporary_offset: tuple[float, ...] | None = None,
    home: tuple[float, ...] | None = None,
    parking: tuple[float, ...] | None = None,
    tool_diameters: dict[int, float] | None = None,
    skipped: list[NcError] | None = None,
    tool_offsets: dict[int, float] | None = None,
) -> list[Step]:
    """Turn program lines into steps, starting at start_position.

    start_position (X, Y, Z or X, Y, Z, A, B) and limits (per axis (min, max), None for
    a rotary axis the machine does not have) are MACHINE coordinates, and so are all
    positions in the steps. work_offsets are the machine positions of the work zeros
    (G54 .. G59, then G54.1 P1 .. P100; missing ones are 0), active_offset the active
    one, temporary_offset the G92 offset added to it. home and parking are the machine
    positions G28 and G30 go to (parking defaults to home).

    rapid_feed is the G00 speed (and the most any feed may be), default_feed the G01
    feed until the program sets F (mm/min). available_tools lists the tools of the CAD
    model (None: any). start_tool is the tool in the spindle. tool_diameters (by tool
    number, mm) are used by G41/G42. tool_offsets (by tool number, mm) are the Z tool
    length offsets the MASSO applies after M06 (no G43): the work Z of the tool tip is
    machine Z - work offset Z - the offset of the tool in the spindle.

    A line that cannot be run is skipped and added to skipped (an NcError with its
    line and reason). NcAlarm (outside the travel, unknown tool) is raised.

    modal_log receives the modal state after every line, keyed by line number.
    first_line and initial_state continue a program, e.g. after a probe touch.
    """
    size = len(start_position)
    compiler = _Compiler(start_position, limits, rapid_feed, default_feed, available_tools,
                         tuple(home) if home is not None else (0.0,) * size,
                         tuple(parking) if parking is not None else
                         (tuple(home) if home is not None else (0.0,) * size),
                         dict(tool_diameters or {}), tool_offsets)
    s = compiler.state
    offsets = [tuple(o)[:size] + (0.0,) * (size - len(tuple(o)[:size])) for o in (work_offsets or [])]
    s.offsets = offsets + [(0.0,) * size] * (WORK_OFFSET_COUNT - len(offsets))
    s.temporary = (tuple(temporary_offset)[:size] if temporary_offset is not None else (0.0,) * size)
    s.active = active_offset
    s.feed = default_feed
    s.loaded_tool = start_tool
    if initial_state is not None:
        m = initial_state
        s.motion, s.absolute, s.inch, s.feed = m.motion, m.absolute, m.inch, m.feed
        s.spindle_rpm, s.spindle, s.loaded_tool = m.spindle_rpm, m.spindle, m.tool
        s.selected_tool = m.selected_tool if m.selected_tool is not None else m.tool
        s.active, s.plane, s.feed_mode, s.retract = m.work_offset, m.plane, m.feed_mode, m.retract
        s.rotation, s.cycle, s.cycle_initial_z = m.rotation, m.cycle, m.cycle_initial_z
        s.mist, s.flood = m.mist, m.flood or (m.coolant and not m.mist)
        s.clamp_open, s.door_open, s.outputs = m.clamp_open, m.door_open, m.outputs
    for line, text in enumerate(lines, start=1):
        if line < first_line:
            continue
        if compiler.state.skip_lines > 0:
            if text.strip():
                compiler.state.skip_lines -= 1
                continue
        saved = copy.deepcopy(compiler.state)
        mark = len(compiler.steps)
        try:
            compiler.block(line, text)
        except NcAlarm:
            raise
        except NcError as exc:
            compiler.state = saved
            del compiler.steps[mark:]
            if skipped is not None:
                skipped.append(exc)
            continue
        if modal_log is not None:
            modal_log[line] = compiler.modal()
        if compiler.state.ended:
            break
    if compiler.state.comp != 40:
        compiler.flush_compensation(len(lines))
    return compiler.steps
