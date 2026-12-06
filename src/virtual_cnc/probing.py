"""MASSO style probing cycles (the Probing window of F3 JOG & PROBING).

The window shows a 3 x 3 grid of a work piece seen from above (X to the right, Y up)
and a circle. Inside/Outside switches between probing a pocket from inside and a
part from outside:

  centre cell       top surface: Z down                        sets Z
  edge cells        one side:    X or Y towards that side      sets X or Y
                    (inside: towards the pocket wall; outside: from beside the part)
  corner cells      two sides:   X and Y                       sets X and Y
                    (outside: around the corner by the corner distances)
  circle            inside: centre of a bore; outside: centre of a boss   sets X and Y

Every touch is made by the machine (ProbeMachine.touch: fast, back off, slow at the
probing feedrate); between the touches the probe returns to its start position at
rapid, like MASSO. The found surface (or centre) gets the work coordinate of the
X/Y/Z Position field: G54 = surface + Offset - Position (offset_from_surface).
"""

from __future__ import annotations

import configparser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .ini_file import set_ini_value

AXES = "XYZ"
MAX_TRAVEL_MM = 50.0  # how far a touch looks for the surface beyond its start
CLEARANCE_MM = 5.0  # above the top and beside the boss in the boss cycle

# Corner cells (sx, sy): sx -1 = left (X-), +1 = right; sy +1 = top (Y+), -1 = bottom.
CORNERS: tuple[tuple[int, int], ...] = ((-1, 1), (1, 1), (1, -1), (-1, -1))
CORNER_KEYS = {(-1, 1): "top_left", (1, 1): "top_right", (1, -1): "bottom_right",
               (-1, -1): "bottom_left"}
CELL_NAMES = {(0, 0): "top surface", (-1, 0): "left edge", (1, 0): "right edge",
              (0, 1): "back edge (Y+)", (0, -1): "front edge (Y-)",
              (-1, 1): "back left corner", (1, 1): "back right corner",
              (1, -1): "front right corner", (-1, -1): "front left corner"}
SECTION = "probing"


@dataclass(frozen=True)
class ProbeSettings:
    """The values of the Probing window (saved in [probing] of the settings file)."""
    diameter: float = 4.0  # Probe Diameter (ball), mm
    feed: float = 100.0  # Probing Feedrate (the measuring touch), mm/min
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)  # X/Y/Z Offset, mm
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)  # X/Y/Z Position, mm
    outside: bool = False
    # outside corners: (X distance, Y distance) the probe travels around the corner
    corner_distances: dict[tuple[int, int], tuple[float, float]] = field(
        default_factory=lambda: {corner: (10.0, 10.0) for corner in CORNERS})
    boss_size: float = 100.0  # outside circle: boss size estimate, mm
    depth: float = 5.0  # outside circle: touch depth below the top, mm

    @property
    def radius(self) -> float:
        return self.diameter / 2

    def check(self) -> None:
        """Raises ValueError naming the first value that cannot work."""
        if self.diameter < 0:
            raise ValueError("Probe Diameter must not be negative.")
        if self.feed <= 0:
            raise ValueError("Probing Feedrate must be greater than 0.")
        if self.boss_size <= 0 or self.depth <= 0:
            raise ValueError("Boss Size and Probe Depth must be greater than 0.")
        for corner, distances in self.corner_distances.items():
            if min(distances) <= 0:
                raise ValueError(f"The distances of the {CELL_NAMES[corner]} must be greater than 0.")


def load_probe_settings(path: Path, default_diameter: float) -> ProbeSettings:
    """[probing] of the settings file; missing or bad values take the defaults
    (the probe diameter from the probe's tool file)."""
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        with path.open(encoding="utf-8-sig") as file:
            parser.read_file(file)
    except (OSError, configparser.Error):
        return ProbeSettings(diameter=default_diameter)
    defaults = ProbeSettings(diameter=default_diameter)

    def number(key: str, default: float) -> float:
        try:
            return parser.getfloat(SECTION, key, fallback=default)
        except ValueError:
            return default

    corners = {}
    for corner, name in CORNER_KEYS.items():
        dx, dy = defaults.corner_distances[corner]
        corners[corner] = (number(f"{name}_x_mm", dx), number(f"{name}_y_mm", dy))
    mode = parser.get(SECTION, "mode", fallback="inside").strip().lower()
    return ProbeSettings(
        diameter=number("probe_diameter_mm", defaults.diameter),
        feed=number("probing_feed_mm_per_min", defaults.feed),
        offset=tuple(number(f"{a.lower()}_offset_mm", 0.0) for a in AXES),  # type: ignore[arg-type]
        position=tuple(number(f"{a.lower()}_position_mm", 0.0) for a in AXES),  # type: ignore[arg-type]
        outside=mode == "outside",
        corner_distances=corners,
        boss_size=number("boss_size_mm", defaults.boss_size),
        depth=number("probe_depth_mm", defaults.depth),
    )


def save_probe_settings(path: Path, settings: ProbeSettings) -> None:
    """Write [probing] into the settings file (Save Settings), keeping its comments."""
    comment = "Probing window (F3): values saved with Save Settings."
    values = [("mode", "outside" if settings.outside else "inside"),
              ("probe_diameter_mm", f"{settings.diameter:.4f}"),
              ("probing_feed_mm_per_min", f"{settings.feed:.4f}")]
    values += [(f"{a.lower()}_offset_mm", f"{v:.4f}") for a, v in zip(AXES, settings.offset)]
    values += [(f"{a.lower()}_position_mm", f"{v:.4f}") for a, v in zip(AXES, settings.position)]
    for corner, name in CORNER_KEYS.items():
        dx, dy = settings.corner_distances[corner]
        values += [(f"{name}_x_mm", f"{dx:.4f}"), (f"{name}_y_mm", f"{dy:.4f}")]
    values += [("boss_size_mm", f"{settings.boss_size:.4f}"), ("probe_depth_mm", f"{settings.depth:.4f}")]
    for key, value in values:
        set_ini_value(path, SECTION, key, value, comment)


def offset_from_surface(surface: float, axis: int, settings: ProbeSettings) -> float:
    """G54 of an axis: the found surface gets the work coordinate Position (Offset
    corrects the probe, e.g. a touch plate thickness)."""
    return surface + settings.offset[axis] - settings.position[axis]


def outside_corner_order(corner: tuple[int, int]) -> tuple[int, int]:
    """Axes of the first and second touch of an outside corner. The cycles go round
    the part clockwise (seen from above): back left +X then -Y, back right -Y then -X,
    front right -X then +Y, front left +Y then +X."""
    sx, sy = corner
    return (0, 1) if sx != sy else (1, 0)


def describe(cell: tuple[int, int] | None, outside: bool) -> str:
    """What a cell (None = the circle) does and where the probe must start."""
    if cell is None:
        if outside:
            return ("Boss centre: start above the middle of the boss. Touches the top, then "
                    "both sides in X and Y at Probe Depth below the top (Boss Size: its "
                    "estimated size). Sets X and Y.")
        return ("Bore centre: start in the bore, below its top. Touches -X, +X, then -Y, +Y "
                "and stops in the centre. Sets X and Y.")
    sx, sy = cell
    if cell == (0, 0):
        return "Top surface: start above the surface. Touches Z down. Sets Z."
    name = CELL_NAMES[cell]
    if sx == 0 or sy == 0:
        axis, side = (0, sx) if sy == 0 else (1, sy)
        direction = side if not outside else -side
        where = "inside the pocket, below its top" if not outside else "beside the part, below its top"
        return (f"{'Inside' if not outside else 'Outside'} {name}: start {where}. Touches "
                f"{AXES[axis]}{'+' if direction > 0 else '-'}. Sets {AXES[axis]}.")
    if not outside:
        return (f"Inside {name}: start in the pocket near the corner, below its top. Touches "
                f"X{'+' if sx > 0 else '-'}, then Y{'+' if sy > 0 else '-'}. Sets X and Y.")
    first, second = outside_corner_order(cell)
    sign = {0: "+" if -sx > 0 else "-", 1: "+" if -sy > 0 else "-"}
    return (f"Outside {name}: start beside the part near the corner, below its top. Touches "
            f"{AXES[first]}{sign[first]}, goes round the corner by the X and Y distances of "
            f"this corner and touches {AXES[second]}{sign[second]}. Sets X and Y.")


class ProbeMachine(Protocol):
    """What a cycle needs of the machine (machine coordinates, mm)."""

    def position(self) -> tuple[float, ...]: ...

    def move_axis(self, axis: int, value: float) -> None:
        """Rapid move of one axis; a touch on the way is a collision (raises)."""

    def touch(self, axis: int, direction: int, distance: float) -> float:
        """Probe along one axis up to distance mm; returns the coordinate of the probe
        (ball centre) at the touch, left backed off a little. Raises RuntimeError
        when nothing is touched."""


@dataclass(frozen=True)
class ProbeResult:
    surfaces: dict[int, float]  # axis -> machine coordinate of the surface / centre
    text: str


def run_cycle(machine: ProbeMachine, cell: tuple[int, int] | None,
              settings: ProbeSettings) -> ProbeResult:
    """Run the cycle of a cell (None = the circle) from the probe's current position."""
    if cell is None:
        return _boss(machine, settings) if settings.outside else _bore(machine, settings)
    if cell == (0, 0):
        start = machine.position()[2]
        top = machine.touch(2, -1, MAX_TRAVEL_MM)
        machine.move_axis(2, start)
        return ProbeResult({2: top}, f"Top surface at machine Z{top:+.3f}")
    sx, sy = cell
    sign = -1 if settings.outside else 1  # inside: towards the wall; outside: from beside
    if sx == 0 or sy == 0:
        axis, side = (0, sx) if sy == 0 else (1, sy)
        edge = _side(machine, axis, sign * side, MAX_TRAVEL_MM, settings.radius)
        return ProbeResult({axis: edge}, f"{CELL_NAMES[cell].capitalize()} at machine "
                                         f"{AXES[axis]}{edge:+.3f}")
    if not settings.outside:
        x = _side(machine, 0, sx, MAX_TRAVEL_MM, settings.radius)
        y = _side(machine, 1, sy, MAX_TRAVEL_MM, settings.radius)
    else:
        x, y = _outside_corner(machine, cell, settings)
    return ProbeResult({0: x, 1: y}, f"{CELL_NAMES[cell].capitalize()} at machine "
                                     f"X{x:+.3f} Y{y:+.3f}")


def _side(machine: ProbeMachine, axis: int, direction: int, distance: float,
          radius: float) -> float:
    """Touch one side and return to the start: the surface (ball radius added)."""
    start = machine.position()[axis]
    centre = machine.touch(axis, direction, distance)
    machine.move_axis(axis, start)
    return centre + direction * radius


def _outside_corner(machine: ProbeMachine, corner: tuple[int, int],
                    settings: ProbeSettings) -> tuple[float, float]:
    sx, sy = corner
    directions = {0: -sx, 1: -sy}
    first, second = outside_corner_order(corner)
    distances = dict(enumerate(settings.corner_distances[corner]))
    start = machine.position()
    found = {first: _side(machine, first, directions[first], MAX_TRAVEL_MM, settings.radius)}
    # round the corner: out past the second side, then over the part along the first axis
    clear = start[second] - directions[second] * distances[second]
    machine.move_axis(second, clear)
    machine.move_axis(first, start[first] + directions[first] * distances[first])
    centre = machine.touch(second, directions[second], distances[second] + MAX_TRAVEL_MM)
    found[second] = centre + directions[second] * settings.radius
    machine.move_axis(second, clear)  # and back the same way
    machine.move_axis(first, start[first])
    machine.move_axis(second, start[second])
    return found[0], found[1]


def _bore(machine: ProbeMachine, settings: ProbeSettings) -> ProbeResult:
    centre: dict[int, float] = {}
    sizes: dict[int, float] = {}
    for axis in (0, 1):
        start = machine.position()[axis]
        low = machine.touch(axis, -1, MAX_TRAVEL_MM)
        machine.move_axis(axis, start)
        high = machine.touch(axis, 1, MAX_TRAVEL_MM)
        centre[axis] = (low + high) / 2  # the ball radius cancels out
        sizes[axis] = high - low + settings.diameter
        machine.move_axis(axis, centre[axis])
    return ProbeResult(centre, f"Bore centre at machine X{centre[0]:+.3f} Y{centre[1]:+.3f}, "
                               f"size {sizes[0]:.3f} x {sizes[1]:.3f} mm")


def _boss(machine: ProbeMachine, settings: ProbeSettings) -> ProbeResult:
    """Start above the middle of the boss: top, then both sides in X and in Y."""
    radius = settings.radius
    top = machine.touch(2, -1, MAX_TRAVEL_MM)
    safe = top + CLEARANCE_MM
    low_z = top - settings.depth
    reach = settings.boss_size / 2 + radius + CLEARANCE_MM
    centre: dict[int, float] = {}
    sizes: dict[int, float] = {}
    for axis in (0, 1):
        middle = machine.position()[axis]
        sides = []
        for direction in (1, -1):  # from the low side moving +, then from the high side
            machine.move_axis(2, safe)
            machine.move_axis(axis, middle - direction * reach)
            machine.move_axis(2, low_z)
            sides.append(machine.touch(axis, direction, reach))
        machine.move_axis(2, safe)
        centre[axis] = (sides[0] + sides[1]) / 2
        sizes[axis] = sides[1] - sides[0] - 2 * radius
        machine.move_axis(axis, centre[axis])
    return ProbeResult(centre, f"Boss centre at machine X{centre[0]:+.3f} Y{centre[1]:+.3f}, "
                               f"size {sizes[0]:.3f} x {sizes[1]:.3f} mm, top Z{top:+.3f}")
