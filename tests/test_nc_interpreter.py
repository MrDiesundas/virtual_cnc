import math
import unittest
from pathlib import Path

from virtual_cnc.nc_interpreter import (
    RAPID_FEED_MM_PER_MIN,
    Arc,
    Dwell,
    Move,
    ModalState,
    NcError,
    Probe,
    SelectWorkOffset,
    SetWorkOffset,
    ToolChange,
    compile_program,
    parse_block,
)


LIMITS = ((-50.0, 50.0), (-50.0, 50.0), (-50.0, 50.0))


def compile_lines(text: str, start: tuple[float, ...] = (0.0, 0.0, 0.0)) -> list:
    return compile_program(text.splitlines(), start, LIMITS)


def x_move(line: int, x0: float, x1: float, feed: float, rapid: bool, y: float = 0.0) -> Move:
    """A move along X only, at Y = y and Z = 0."""
    return Move(line, (x0, y, 0), (x1, y, 0), feed, rapid)


class ParseTests(unittest.TestCase):
    def test_comments_spaces_and_case(self) -> None:
        self.assertEqual(
            parse_block("n10 g1 x 1.5 (move) f.5 ; rest", 1),
            [("N", 10.0), ("G", 1.0), ("X", 1.5), ("F", 0.5)],
        )

    def test_block_delete_and_tape_marker(self) -> None:
        self.assertEqual(parse_block("/G1 X5", 1), [])
        self.assertEqual(parse_block("%", 1), [])

    def test_garbage_is_reported(self) -> None:
        with self.assertRaises(NcError):
            parse_block("G1 X", 3)
        with self.assertRaises(NcError):
            parse_block("G1 (open comment", 3)


class CompileTests(unittest.TestCase):
    def test_sample_program_incremental(self) -> None:
        steps = compile_lines("G91\nG01 X10 F5\nG01 X-10 F50\nG01 X12 F10\nG01 X-12 F200")
        self.assertEqual(
            steps,
            [
                x_move(2, 0, 10, 5, False),
                x_move(3, 10, 0, 50, False),
                x_move(4, 0, 12, 10, False),
                x_move(5, 12, 0, 200, False),
            ],
        )
        self.assertAlmostEqual(steps[0].duration, 120.0)  # 10 mm at 5 mm/min

    def test_absolute_is_default_and_modal_motion_and_feed(self) -> None:
        steps = compile_lines("G1 X10 F100\nX20\nG0 X-5\nX0", start=(3, 0, 0))
        self.assertEqual(
            steps,
            [
                x_move(1, 3, 10, 100, False),
                x_move(2, 10, 20, 100, False),
                x_move(3, 20, -5, RAPID_FEED_MM_PER_MIN, True),
                x_move(4, -5, 0, RAPID_FEED_MM_PER_MIN, True),
            ],
        )

    def test_incremental_starts_from_current_position(self) -> None:
        self.assertEqual(compile_lines("G91 G1 X5 F60", start=(10, 0, 0)), [x_move(1, 10, 15, 60, False)])

    def test_inch_units_convert_position_and_feed(self) -> None:
        (move,) = compile_lines("G20 G90 G1 X1 F10")
        self.assertAlmostEqual(move.end[0], 25.4)
        self.assertAlmostEqual(move.feed, 254.0)

    def test_dwell_and_program_end(self) -> None:
        steps = compile_lines("G4 P1.5\nG0 X1\nM30\nG0 X5")
        self.assertEqual(steps, [Dwell(1, 1.5), x_move(2, 0, 1, RAPID_FEED_MM_PER_MIN, True)])

    def test_zero_length_move_is_skipped(self) -> None:
        self.assertEqual(compile_lines("G1 X0 F10"), [])

    def test_preamble_codes_are_accepted(self) -> None:
        self.assertEqual(compile_lines("%\nG17 G21 G40 G49 G54 G80 G90 G94\nM3 S1000 T1\n%"), [])

    def test_errors(self) -> None:
        cases = {
            "G1 X10": "feed rate",
            "X10": "motion mode",
            "G1 X60 F10": "outside the travel",
            "G91 G1 X30 F10\nX30": "outside the travel",
            "G0 A5": "axis A",
            "G1 Z-51 F10": "Z-51.000 mm is outside",
            "G2 X0 Y0 Z5 I-10 P2.5 F100": "whole number",
            "G2 X0 Y0 Z5 I-10 P0 F100": "whole number",
            "G1 X5 P2 F100": "P is only used",
            "G2 X0 Y0 Z-60 I-10 P4 F100": "Z-60.000 mm is outside",
            "G1 Y51 F10": "Y+51.000 mm is outside",
            "G4 P1 Y2": "axis move",
            "G18 X5": "G18 is not supported",
            "G0 G1 X5": "two motion codes",
            "G4": "dwell time P",
            "G1 X5 X6 F10": "X appears twice",
            "G1 X5 F0": "greater than 0",
        }
        for program, expected in cases.items():
            with self.subTest(program=program):
                with self.assertRaises(NcError) as raised:
                    compile_lines(program)
                self.assertIn(expected, str(raised.exception))

    def test_settings_feeds(self) -> None:
        steps = compile_program(
            ["G0 X10", "G1 X20", "G1 X5 F100", "X0"], (0, 0, 0), LIMITS,
            rapid_feed=5000, default_feed=250,
        )
        self.assertEqual(
            [(step.feed, step.rapid) for step in steps],
            [(5000, True), (250, False), (100, False), (100, False)],
        )

    def test_xy_move_is_a_straight_line_at_path_feed(self) -> None:
        (move,) = compile_lines("G1 X30 Y40 F600")
        self.assertEqual(move, Move(1, (0, 0, 0), (30, 40, 0), 600, False))
        self.assertAlmostEqual(move.length, 50.0)
        self.assertAlmostEqual(move.duration, 5.0)  # 50 mm at 600 mm/min
        self.assertEqual(move.at(0.5), (15.0, 20.0, 0.0))

    def test_y_only_and_incremental_y(self) -> None:
        steps = compile_lines("G0 Y-20\nG91 G1 X5 Y5 F100\nY-10", start=(1, 2, 0))
        self.assertEqual(
            [(step.start, step.end) for step in steps],
            [((1, 2, 0), (1, -20, 0)), ((1, -20, 0), (6, -15, 0)), ((6, -15, 0), (6, -25, 0))],
        )

    def test_default_program_helix_around_current_position(self) -> None:
        lines = Path(__file__).with_name("default.nc").read_text(encoding="utf-8").splitlines()
        out, helix, back, up = compile_program(lines, (5, -3, 7), LIMITS)
        self.assertEqual(out, Move(7, (5, -3, 7), (15, -3, 7), 800, False))
        self.assertIsInstance(helix, Arc)
        self.assertEqual((helix.start, helix.end, helix.center), ((15, -3, 7), (15, -3, -1), (5, -3)))
        self.assertAlmostEqual(helix.sweep, -4 * 2 * math.pi)  # 4 clockwise turns
        self.assertAlmostEqual(helix.turns, 4)
        self.assertAlmostEqual(helix.length, math.hypot(4 * 20 * math.pi, 8))  # 251.45 mm
        self.assertAlmostEqual(helix.duration, helix.length / 800 * 60)  # 18.9 s
        self.assertEqual(back, Move(9, (15, -3, -1), (5, -3, -1), 800, False))
        self.assertEqual(up, Move(10, (5, -3, -1), (5, -3, 7), RAPID_FEED_MM_PER_MIN, True))
        # After one turn the tool is back at the start in XY, 2 mm lower (pitch 2 mm).
        x, y, z = helix.at(0.25)
        self.assertAlmostEqual(x, 15)
        self.assertAlmostEqual(y, -3)
        self.assertAlmostEqual(z, 5)
        # Clockwise: a quarter of the first turn goes from the right to the bottom.
        x, y, z = helix.at(1 / 16)
        self.assertAlmostEqual(x, 5)
        self.assertAlmostEqual(y, -13)
        self.assertAlmostEqual(z, 6.5)

    def test_partial_arc_with_extra_turns(self) -> None:
        (ccw,) = compile_lines("G3 X0 Y10 Z3 I-10 P2 F100", start=(10, 0, 0))
        self.assertAlmostEqual(ccw.sweep, 2 * math.pi + math.pi / 2)  # quarter + 1 turn
        self.assertEqual(ccw.end, (0, 10, 3))

    def test_quarter_arcs_and_direction(self) -> None:
        (ccw,) = compile_lines("G3 X0 Y10 I-10 F100", start=(10, 0, 0))
        self.assertAlmostEqual(ccw.sweep, math.pi / 2)
        x, y, _ = ccw.at(0.5)
        self.assertAlmostEqual(x, 10 * math.cos(math.pi / 4))
        self.assertAlmostEqual(y, 10 * math.sin(math.pi / 4))
        (cw,) = compile_lines("G2 X0 Y10 I-10 F100", start=(10, 0, 0))
        self.assertAlmostEqual(cw.sweep, -3 * math.pi / 2)

    def test_arc_errors(self) -> None:
        cases = {
            "G2 X10 Y0 F100": "needs the arc centre",
            "G2 X12 Y0 I5 F100": "not on the circle",
            "G2 X0 Y0 I0 J0 F100": "radius is zero",
            "G1 X5 I2 F100": "I/J are only used",
            "G2 I5 F100": "needs an end point",
            "G2 X0 Y0 I-45 F100": "the arc reaches X-90.000",  # start at 0: circle -90..0
        }
        for program, expected in cases.items():
            with self.subTest(program=program):
                with self.assertRaises(NcError) as raised:
                    compile_lines(program)
                self.assertIn(expected, str(raised.exception))

    def test_xyz_move(self) -> None:
        (move,) = compile_lines("G1 X3 Y4 Z12 F130")
        self.assertEqual(move.end, (3, 4, 12))
        self.assertAlmostEqual(move.length, 13.0)
        self.assertAlmostEqual(move.duration, 6.0)  # 13 mm at 130 mm/min

    def test_error_reports_line_number(self) -> None:
        with self.assertRaises(NcError) as raised:
            compile_lines("G90\n\nG1 X99 F10")
        self.assertEqual(raised.exception.line, 3)


class ToolChangeTests(unittest.TestCase):
    def compile(self, text: str, start=(0.0, 0.0, 10.0), tools=None):
        return compile_program(
            text.splitlines(), start, LIMITS, tool_change_z=50.0, available_tools=tools
        )

    def test_z_goes_up_then_tool_changes(self) -> None:
        steps = self.compile("T60 M6\nG0 X5")
        self.assertEqual(steps[0], Move(1, (0, 0, 10), (0, 0, 50), RAPID_FEED_MM_PER_MIN, True))
        self.assertEqual(steps[1], ToolChange(1, 60))
        self.assertEqual(steps[2].start, (0, 0, 50))

    def test_t_on_an_earlier_line_and_no_move_at_change_height(self) -> None:
        steps = self.compile("T2\nM6", start=(0.0, 0.0, 50.0))
        self.assertEqual(steps, [ToolChange(2, 2)])

    def test_masso_tool_numbers_t1_to_t100(self) -> None:
        self.assertEqual(self.compile("T100 M6", start=(0.0, 0.0, 50.0)), [ToolChange(1, 100)])
        with self.assertRaisesRegex(NcError, "T101 is not a valid tool number"):
            self.compile("T101 M6")

    def test_t_alone_does_not_change(self) -> None:
        self.assertEqual(self.compile("T60"), [])

    def test_m6_without_t(self) -> None:
        with self.assertRaisesRegex(NcError, "without a tool"):
            self.compile("M6")

    def test_unknown_tool(self) -> None:
        with self.assertRaisesRegex(NcError, "T7 is not in the CAD model"):
            self.compile("T7 M6", tools={3, 2})
        self.assertEqual(self.compile("T0 M6", tools={60})[-1], ToolChange(1, 0))

    def test_bad_tool_number(self) -> None:
        with self.assertRaises(NcError):
            self.compile("T1.5 M6")


class ProbeTests(unittest.TestCase):
    def test_g38_2_is_a_probe_move_for_its_block_only(self) -> None:
        steps = compile_lines("G1 X1 F100\nG38.2 Z-10 F50\nX2")
        self.assertEqual(steps[1], Probe(2, (1, 0, 0), (1, 0, -10), 50, False, True))
        self.assertIsInstance(steps[2], Move)
        self.assertNotIsInstance(steps[2], Probe)  # G1 is still the motion mode
        self.assertEqual((steps[2].end, steps[2].feed), ((2, 0, -10), 50))

    def test_g38_3_does_not_need_a_touch(self) -> None:
        self.assertFalse(compile_lines("G38.3 X5 F100")[0].must_touch)

    def test_g38_errors(self) -> None:
        for text, message in {
            "G38.2 Z-5": "feed rate",
            "G38.2 F100": "target",
            "G1 G38.2 Z-5 F100": "two motion codes",
            "G38.2 Z0 F100": "current position",
            "G38.2 Z-60 F100": "outside the travel",
        }.items():
            with self.subTest(text=text), self.assertRaises(NcError) as raised:
                compile_lines(text)
            self.assertIn(message, str(raised.exception))

    def test_continue_after_the_probe_from_where_it_touched(self) -> None:
        lines = "G91\nG38.2 Z-20 F100\nG0 Z2".splitlines()
        log: dict[int, ModalState] = {}
        compile_program(lines, (0, 0, 0), LIMITS, modal_log=log)
        rest = compile_program(lines, (0, 0, -7.5), LIMITS, first_line=3, initial_state=log[2])
        self.assertEqual(rest, [Move(3, (0, 0, -7.5), (0, 0, -5.5), RAPID_FEED_MM_PER_MIN, True)])


if __name__ == "__main__":
    unittest.main()


ROTARY_LIMITS = LIMITS + ((-120.0, 120.0), (-math.inf, math.inf))
START5 = (0.0, 0.0, 0.0, 0.0, 0.0)


class RotaryAxesTests(unittest.TestCase):
    def compile(self, text, **kw):
        return compile_program(text.splitlines(), kw.pop("start", START5),
                               kw.pop("limits", ROTARY_LIMITS), **kw)

    def test_rotary_only_rapid_runs_in_degrees(self) -> None:
        (move,) = self.compile("G0 A-50 B300")
        self.assertEqual(move.end, (0, 0, 0, -50, 300))
        self.assertAlmostEqual(move.length, math.hypot(50, 300))
        self.assertEqual(move.feed, RAPID_FEED_MM_PER_MIN)

    def test_combined_move_feed_along_xyz(self) -> None:
        (move,) = self.compile("G1 X30 Y40 A10 F600")
        self.assertAlmostEqual(move.length, 50.0)
        self.assertEqual(move.at(0.5), (15, 20, 0, 5, 0))

    def test_rotary_words_are_degrees_also_in_inch(self) -> None:
        (move,) = self.compile("G20 G0 X1 B90")
        self.assertAlmostEqual(move.end[0], 25.4)
        self.assertEqual(move.end[4], 90)

    def test_a_limit_and_missing_axes(self) -> None:
        with self.assertRaisesRegex(NcError, "A-130.000 deg is outside"):
            self.compile("G0 A-130")
        with self.assertRaisesRegex(NcError, "axis B is not available"):
            self.compile("G0 B10", limits=ROTARY_LIMITS[:4] + (None,))
        with self.assertRaisesRegex(NcError, "axis A is not available"):
            self.compile("G0 A10", start=(0.0, 0.0, 0.0), limits=LIMITS)
        with self.assertRaisesRegex(NcError, "axis C is not available"):
            self.compile("G0 C10")

    def test_no_rotary_in_arcs_or_probes(self) -> None:
        with self.assertRaisesRegex(NcError, "arcs cannot move"):
            self.compile("G2 X10 I5 A10 F100")
        with self.assertRaisesRegex(NcError, "cannot move the rotary"):
            self.compile("G38.2 Z-10 A5 F100")

    def test_arcs_keep_the_rotary_position(self) -> None:
        steps = self.compile("G0 A-50\nG2 X10 I5 F100")
        self.assertEqual(steps[1].at(0.5)[3:], (-50, 0))


class WorkOffsetTests(unittest.TestCase):
    def test_g10_shifts_the_following_blocks(self) -> None:
        # Machine at X100 Y50 Z-20 with G54 X100 Y50 Z0: work X0 Y0 Z-20.
        steps = compile_program(
            ["G10 L2 P1 X150 Z-100", "G0 X0 Z10"], START5[:0] + (0.0, 0.0, -20.0, 0.0, 0.0),
            ((-100, 380), (-50, 125), (-280, 0), (-120, 120), (-math.inf, math.inf)),
            work_offset=(100.0, 50.0, 0.0, 0.0, 0.0))
        self.assertEqual(steps[0], SetWorkOffset(1, (150.0, 50.0, -100.0, 0.0, 0.0)))
        # Same machine position in the new zero: X-50 Z80; then to work X0 Z10.
        self.assertEqual((steps[1].start, steps[1].end),
                         ((-50.0, 0.0, 80.0, 0.0, 0.0), (0.0, 0.0, 10.0, 0.0, 0.0)))

    def test_g10_travel_follows_the_new_zero(self) -> None:
        with self.assertRaisesRegex(NcError, "outside the travel"):
            compile_program(["G10 L2 P1 Z-270", "G0 Z-20"], (0.0, 0.0, 0.0), ((0, 10), (0, 10), (-280, 0)),
                            work_offset=(0.0, 0.0, 0.0))

    OFFSETS = [(100.0, 50.0, 0.0), (200.0, 60.0, -10.0), (0.0, 0.0, 0.0),
               (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)]

    def test_g55_selects_the_second_offset(self) -> None:
        # Machine X100 Y50 Z-20 = G54 work X0 Y0 Z-20 = G55 work X-100 Y-10 Z-10.
        log: dict = {}
        steps = compile_program(["G55", "G0 X0", "G54 G0 X0"], (0.0, 0.0, -20.0),
                                ((-200, 400), (-100, 200), (-280, 0)),
                                work_offsets=self.OFFSETS, modal_log=log)
        self.assertEqual(steps[0], SelectWorkOffset(1, 1, (200.0, 60.0, -10.0)))
        self.assertEqual((steps[1].start, steps[1].end), ((-100.0, -10.0, -10.0), (0.0, -10.0, -10.0)))
        # back in G54: the same machine point X200 is work X100
        self.assertEqual(steps[2], SelectWorkOffset(3, 0, (100.0, 50.0, 0.0)))
        self.assertEqual((steps[3].start, steps[3].end), ((100.0, 0.0, -20.0), (0.0, 0.0, -20.0)))
        self.assertEqual(log[1].work_offset, 1)
        self.assertIn("G55 Work Offset", log[1].g_codes())
        self.assertIn("G54 Work Offset", log[3].g_codes())

    def test_g10_sets_another_offset_without_a_shift(self) -> None:
        steps = compile_program(["G10 L2 P3 X10 Y20", "G0 X1", "G56", "G0 X1"], (0.0, 0.0, 0.0),
                                ((-200, 400), (-100, 200), (-280, 0)), work_offsets=self.OFFSETS)
        self.assertEqual(steps[0], SetWorkOffset(1, (10.0, 20.0, 0.0), 2))
        self.assertEqual(steps[1].start, (0.0, 0.0, 0.0))  # still G54
        self.assertEqual(steps[2], SelectWorkOffset(3, 2, (10.0, 20.0, 0.0)))
        self.assertEqual(steps[3].start, (91.0, 30.0, 0.0))  # machine X101 Y50 in the new G56

    def test_g10_p0_is_the_active_offset(self) -> None:
        steps = compile_program(["G55", "G10 L2 P0 X0"], (0.0, 0.0, 0.0),
                                ((-200, 400), (-100, 200), (-280, 0)), work_offsets=self.OFFSETS)
        self.assertEqual(steps[1], SetWorkOffset(2, (0.0, 60.0, -10.0), 1))

    def test_selecting_an_unknown_offset(self) -> None:
        self.assertEqual(compile_program(["G54"], (0.0, 0.0, 0.0), LIMITS, work_offset=(0.0, 0.0, 0.0)), [])
        with self.assertRaisesRegex(NcError, "G55 is not available here"):
            compile_program(["G55"], (0.0, 0.0, 0.0), LIMITS, work_offset=(0.0, 0.0, 0.0))
        with self.assertRaisesRegex(NcError, "two work offsets"):
            compile_program(["G54 G55"], (0.0, 0.0, 0.0), LIMITS, work_offsets=self.OFFSETS)

    def test_g10_errors(self) -> None:
        with self.assertRaisesRegex(NcError, "only G10 L2 P0 .. P6"):
            compile_program(["G10 L20 P1 X0"], (0.0, 0.0, 0.0), LIMITS, work_offset=(0.0, 0.0, 0.0))
        with self.assertRaisesRegex(NcError, "not available here"):
            compile_program(["G10 L2 P1 X0"], (0.0, 0.0, 0.0), LIMITS)
        with self.assertRaisesRegex(NcError, "L is only used"):
            compile_program(["G0 X1 L2"], (0.0, 0.0, 0.0), LIMITS)


class FiveAxisExampleTests(unittest.TestCase):
    def test_drill_6_holes_compiles(self) -> None:
        path = Path(__file__).resolve().parents[1] / "app_virtual_cnc" / "nc_programms" / "5axis_drill_6_holes.nc"
        if not path.is_file():
            self.skipTest("example program not found")
        machine = ((0, 480), (0, 175), (-280, 0), (-120, 120), (-math.inf, math.inf))
        offset = (239.2, 101.06, -230.2, 0.0, 0.0)  # any old G54: the program sets its own
        position = (0.0, 0.0, 0.0, 0.0, 0.0)  # machine home
        work = tuple(p - o for p, o in zip(position, offset))
        limits = tuple((lo - o, hi - o) for (lo, hi), o in zip(machine, offset))
        steps = compile_program(path.read_text().splitlines(), work, limits, tool_change_z=0 - offset[2],
                                available_tools={4}, work_offset=offset)
        g10 = [s for s in steps if isinstance(s, SetWorkOffset)]
        self.assertEqual(g10[0].offset, (351.696, 74.068, -195.216, 0.0, 0.0))
        b_values = sorted({s.end[4] for s in steps if isinstance(s, Move)})
        self.assertEqual(b_values, [0, 60, 120, 180, 240, 300])
        lowest = min(s.end[2] for s in steps if isinstance(s, Move))
        self.assertAlmostEqual(lowest + g10[0].offset[2], -147.416)

    def test_wave_groove_moves_all_five_axes(self) -> None:
        path = Path(__file__).resolve().parents[1] / "app_virtual_cnc" / "nc_programms" / "5axis_wave_groove.nc"
        if not path.is_file():
            self.skipTest("example program not found")
        machine = ((0, 480), (0, 175), (-280, 0), (-120, 120), (-math.inf, math.inf))
        offset = (239.2, 101.06, -230.2, 0.0, 0.0)  # any old G54: the program sets its own
        work = tuple(0.0 - o for o in offset)  # from machine home
        limits = tuple((lo - o, hi - o) for (lo, hi), o in zip(machine, offset))
        steps = compile_program(path.read_text().splitlines(), work, limits, tool_change_z=0 - offset[2],
                                available_tools={5}, work_offset=offset)
        g10 = [s for s in steps if isinstance(s, SetWorkOffset)]
        self.assertEqual(g10[0].offset, (351.696, 74.068, -215.216, 0.0, 0.0))
        cutting = [s for s in steps if isinstance(s, Move) and not s.rapid and len(set(
            axis for axis in range(5) if abs(s.end[axis] - s.start[axis]) > 1e-6)) == 5]
        self.assertGreaterEqual(len(cutting), 350)  # nearly every block moves X, Y, Z, A and B
        b_values = [s.end[4] for s in cutting]
        self.assertGreater(max(b_values) - min(b_values), 355)  # once round the part
