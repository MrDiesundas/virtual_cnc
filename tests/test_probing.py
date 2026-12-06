import tempfile
import unittest
from pathlib import Path

from virtual_cnc.probing import (
    ProbeSettings,
    describe,
    load_probe_settings,
    offset_from_surface,
    outside_corner_order,
    run_cycle,
    save_probe_settings,
)

Box = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]


class FakeMachine:
    """A ball probe (radius r) among solid boxes; moves along one axis at a time."""

    def __init__(self, boxes: list[Box], radius: float, start: tuple[float, float, float]):
        self.boxes = boxes
        self.radius = radius
        self.pos = list(start)
        self.touches: list[tuple[int, int]] = []

    def position(self) -> tuple[float, ...]:
        return tuple(self.pos)

    def _hit(self, axis: int, target: float) -> float | None:
        """The first coordinate along axis where the ball meets a box, else None."""
        start = self.pos[axis]
        best = None
        for box in self.boxes:
            # the ball centre must stay out of the box grown by the radius
            grown = [(lo - self.radius, hi + self.radius) for lo, hi in box]
            if not all(grown[a][0] < self.pos[a] < grown[a][1] for a in range(3) if a != axis):
                continue
            lo, hi = grown[axis]
            if target > start and start <= lo <= target:
                hit = lo
            elif target < start and target <= hi <= start:
                hit = hi
            else:
                continue
            if best is None or abs(hit - start) < abs(best - start):
                best = hit
        return best

    def move_axis(self, axis: int, value: float) -> None:
        if self._hit(axis, value) is not None:
            raise RuntimeError(f"collision moving {'XYZ'[axis]} to {value}")
        self.pos[axis] = value

    def touch(self, axis: int, direction: int, distance: float) -> float:
        hit = self._hit(axis, self.pos[axis] + direction * distance)
        if hit is None:
            raise RuntimeError("no contact")
        self.touches.append((axis, direction))
        self.pos[axis] = hit - direction * 0.5  # backed off
        return hit


PART: Box = ((10.0, 110.0), (20.0, 110.0), (-80.0, 0.0))  # 100 x 90, top Z0


def pocket(x0: float, x1: float, y0: float, y1: float) -> list[Box]:
    """A pocket from Z-20 to the top Z0 in a large block."""
    return [((x0 - 50, x0), (y0 - 50, y1 + 50), (-50, 0)), ((x1, x1 + 50), (y0 - 50, y1 + 50), (-50, 0)),
            ((x0, x1), (y0 - 50, y0), (-50, 0)), ((x0, x1), (y1, y1 + 50), (-50, 0)),
            ((x0, x1), (y0, y1), (-50, -20))]


class CycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.inside = ProbeSettings(diameter=4.0)
        self.outside = ProbeSettings(diameter=4.0, outside=True)

    def test_top_surface_returns_to_start(self) -> None:
        machine = FakeMachine([PART], 2.0, (60, 60, 20))
        result = run_cycle(machine, (0, 0), self.inside)
        self.assertAlmostEqual(result.surfaces[2], 2.0)  # ball centre at the touch
        self.assertEqual(machine.position(), (60, 60, 20))

    def test_outside_edges(self) -> None:
        for cell, start, axis, surface in (((-1, 0), (0, 60, -5), 0, 10.0), ((1, 0), (120, 60, -5), 0, 110.0),
                                           ((0, 1), (60, 120, -5), 1, 110.0), ((0, -1), (60, 5, -5), 1, 20.0)):
            machine = FakeMachine([PART], 2.0, start)
            result = run_cycle(machine, cell, self.outside)
            self.assertEqual(set(result.surfaces), {axis}, cell)
            self.assertAlmostEqual(result.surfaces[axis], surface, msg=str(cell))
            self.assertEqual(machine.position(), start)

    def test_inside_edges_and_corners(self) -> None:
        walls = pocket(0, 80, 0, 60)
        machine = FakeMachine(walls, 2.0, (40, 30, -5))
        self.assertAlmostEqual(run_cycle(machine, (-1, 0), self.inside).surfaces[0], 0.0)
        self.assertAlmostEqual(run_cycle(machine, (0, 1), self.inside).surfaces[1], 60.0)
        machine = FakeMachine(walls, 2.0, (70, 10, -5))
        result = run_cycle(machine, (1, -1), self.inside)
        self.assertAlmostEqual(result.surfaces[0], 80.0)
        self.assertAlmostEqual(result.surfaces[1], 0.0)
        self.assertEqual(machine.touches, [(0, 1), (1, -1)])

    def test_outside_corners_go_round_clockwise(self) -> None:
        # each corner starts beside the first side, 5 mm in from the corner
        starts = {(-1, 1): (0, 105, -5), (1, 1): (105, 120, -5), (1, -1): (120, 25, -5), (-1, -1): (15, 12, -5)}
        firsts = {(-1, 1): (0, 1), (1, 1): (1, -1), (1, -1): (0, -1), (-1, -1): (1, 1)}
        for corner, start in starts.items():
            machine = FakeMachine([PART], 2.0, start)
            result = run_cycle(machine, corner, self.outside)
            x = 10.0 if corner[0] < 0 else 110.0
            y = 110.0 if corner[1] > 0 else 20.0
            self.assertAlmostEqual(result.surfaces[0], x, msg=str(corner))
            self.assertAlmostEqual(result.surfaces[1], y, msg=str(corner))
            self.assertEqual(machine.touches[0], firsts[corner])
            self.assertEqual(machine.position(), start)

    def test_outside_corner_needs_distance_past_the_corner(self) -> None:
        settings = ProbeSettings(diameter=4.0, outside=True,
                                 corner_distances={c: (10.0, 3.0) for c in ((-1, 1), (1, 1), (1, -1), (-1, -1))})
        machine = FakeMachine([PART], 2.0, (0, 105, -5))
        with self.assertRaises(RuntimeError):  # 3 mm do not clear the back side: it runs into the part
            run_cycle(machine, (-1, 1), settings)

    def test_bore_centre(self) -> None:
        machine = FakeMachine(pocket(0, 80, 0, 60), 2.0, (30, 20, -5))
        result = run_cycle(machine, None, self.inside)
        self.assertAlmostEqual(result.surfaces[0], 40.0)
        self.assertAlmostEqual(result.surfaces[1], 30.0)
        self.assertIn("size 80.000 x 60.000", result.text)
        self.assertEqual(machine.position()[:2], (40.0, 30.0))

    def test_boss_centre(self) -> None:
        machine = FakeMachine([PART], 2.0, (55, 70, 10))
        result = run_cycle(machine, None, self.outside)
        self.assertAlmostEqual(result.surfaces[0], 60.0)
        self.assertAlmostEqual(result.surfaces[1], 65.0)
        self.assertIn("size 100.000 x 90.000", result.text)
        self.assertEqual(set(result.surfaces), {0, 1})


class SettingsTests(unittest.TestCase):
    def test_offset_and_position(self) -> None:
        settings = ProbeSettings(offset=(0.5, 0, 0), position=(10.0, 0, 0))
        self.assertAlmostEqual(offset_from_surface(100.0, 0, settings), 90.5)

    def test_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cnc_settings_3axis.ini"
            path.write_text("[work_offset]\ng54_x_mm = 1\n", encoding="utf-8")
            self.assertEqual(load_probe_settings(path, 3.0), ProbeSettings(diameter=3.0))
            settings = ProbeSettings(diameter=2.5, feed=50, offset=(1, 2, 3), position=(4, 5, 6), outside=True,
                                     corner_distances={(-1, 1): (7, 8), (1, 1): (9, 10), (1, -1): (11, 12),
                                                       (-1, -1): (13, 14)}, boss_size=60, depth=4)
            save_probe_settings(path, settings)
            self.assertEqual(load_probe_settings(path, 3.0), settings)
            self.assertIn("g54_x_mm = 1", path.read_text(encoding="utf-8"))

    def test_corner_order_and_texts(self) -> None:
        self.assertEqual(outside_corner_order((-1, 1)), (0, 1))
        self.assertEqual(outside_corner_order((1, 1)), (1, 0))
        self.assertIn("Touches X+", describe((-1, 0), True))
        self.assertIn("Touches X-", describe((-1, 0), False))
        self.assertIn("Bore", describe(None, False))
        self.assertIn("Boss", describe(None, True))


if __name__ == "__main__":
    unittest.main()
