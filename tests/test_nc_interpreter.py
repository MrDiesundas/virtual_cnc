"""The MASSO G-code set of nc_interpreter (docs.masso.com.au, Supported G-/M-codes)."""
import math
import tempfile
import unittest
from pathlib import Path

from virtual_cnc.nc_interpreter import (
    Arc,
    CenterProbe,
    Dwell,
    Jump,
    Message,
    ModalState,
    Move,
    NcAlarm,
    NcError,
    Pause,
    Probe,
    ProgramEnd,
    SelectWorkOffset,
    SetTemporaryOffset,
    SetWorkOffset,
    ToolChange,
    compile_program,
    expand_subprograms,
    parse_block,
    parse_message,
)

# BF20 travel in machine coordinates; the default G54 = top centre of the work piece.
LIMITS = ((0.0, 480.0), (0.0, 175.0), (-280.0, 0.0))
LIMITS5 = LIMITS + ((-120.0, 120.0), (-math.inf, math.inf))
G54 = (200.0, 100.0, -200.0)
START = (200.0, 100.0, -190.0)  # work X0 Y0 Z10


def run(text: str, start=START, limits=LIMITS, offsets=(G54,), **options):
    """Compile text; returns (steps, skipped lines)."""
    skipped: list[NcError] = []
    steps = compile_program(text.strip().splitlines(), start, limits, work_offsets=list(offsets),
                            skipped=skipped, **options)
    return steps, [error.line for error in skipped]


def moves(steps):
    return [s for s in steps if isinstance(s, (Move, Arc))]


def ends(steps):
    return [tuple(round(v, 6) for v in s.end) for s in moves(steps)]


class ParseTests(unittest.TestCase):
    def test_words_comments_and_line_numbers(self) -> None:
        self.assertEqual(parse_block("n10 g1 x1.5 (move) y-.5 F100", 1),
                         [("N", 10.0), ("G", 1.0), ("X", 1.5), ("Y", -0.5), ("F", 100.0)])
        self.assertEqual(parse_block("%", 1), [])
        self.assertEqual(parse_block("(only a comment)", 1), [])

    def test_unreadable_lines(self) -> None:
        for text in ("(Comment 1 (Comment 2))", "G1 X1 (open", "G1 X1 ; note", "G1 X1\x07",
                     "G1 X1 Ø", "G1 X", "/G1 X1"):
            with self.assertRaises(NcError, msg=text):
                parse_block(text, 1)

    def test_msg(self) -> None:
        self.assertEqual(parse_message("N10 MSG Load Material"), ("Load Material", True))
        self.assertEqual(parse_message("MSG"), ("", True))
        self.assertEqual(parse_message("MSG_W Job Complete"), ("Job Complete", False))
        self.assertEqual(parse_message("MSG_SW x"), ("x", True))
        self.assertEqual(parse_message("MSG " + "x" * 40), ("x" * 34, True))
        self.assertIsNone(parse_message("G1 X1"))


class SkippingTests(unittest.TestCase):
    def test_a_line_it_cannot_run_is_skipped_whole(self) -> None:
        steps, skipped = run("""
            G1 F100
            G1 X10 G43 H1
            G0 X5 F500 Q3 E1
            G1 X20
        """)
        self.assertEqual(skipped, [2, 3])  # H and E are not MASSO words
        self.assertEqual(ends(steps), [(220.0, 100.0, -190.0)])
        self.assertEqual(steps[0].feed, 100.0)  # the F500 of the skipped line never took effect

    def test_unknown_and_other_machine_codes_are_skipped(self) -> None:
        _, skipped = run("G61\nG64\nG49\nG38.3 Z-10\nG32 Z-10 F1.5\nG96 D1000 S200\nG97\n"
                         "G200\nM666\nM667\nM48\nO1000\nG0 C10\nG0 A10")
        self.assertEqual(skipped, list(range(1, 15)))

    def test_a_rotary_axis_without_travel_is_not_on_the_machine(self) -> None:
        steps, skipped = run("G0 A10\nG0 B5\nG0 X10", start=START + (0.0, 0.0),
                             limits=LIMITS + (None, None), offsets=(G54 + (0.0, 0.0),))
        self.assertEqual(skipped, [1, 2])
        self.assertEqual(len(moves(steps)), 1)

    def test_soft_limits_and_unknown_tools_stop_the_program(self) -> None:
        with self.assertRaisesRegex(NcAlarm, "outside the travel"):
            run("G0 X500")
        with self.assertRaisesRegex(NcAlarm, "not in the CAD model"):
            run("T7 M6", available_tools={1, 2})

    def test_a_taught_travel_end_is_reached(self) -> None:
        # Go to Work Origin puts Z at machine 0; with G54 Z-199.9996 Teach writes Z200.000,
        # 0.0004 mm above the travel: the move ends on the travel end instead of an alarm
        offset = (200.0, 100.0, -199.9996)
        steps, _ = run("G1 X0 Y0 Z200.000 F100", offsets=(offset,))
        self.assertEqual(ends(steps)[-1], (200.0, 100.0, 0.0))
        with self.assertRaisesRegex(NcAlarm, "outside the travel"):
            run("G1 Z200.002 F100", offsets=(offset,))


class MotionTests(unittest.TestCase):
    def test_rapid_and_linear_moves_in_work_coordinates(self) -> None:
        steps, _ = run("G0 X10 Y20\nG1 Z-5 F300\nX0 Y0")
        self.assertEqual(ends(steps), [(210, 120, -190), (210, 120, -205), (200, 100, -205)])
        self.assertTrue(steps[0].rapid)
        self.assertEqual(steps[2].feed, 300.0)

    def test_u_v_w_are_incremental_in_g90(self) -> None:
        steps, skipped = run("G0 U5 V-5 W-2\nG0 X1 U1")
        self.assertEqual(ends(steps), [(205, 95, -192)])
        self.assertEqual(skipped, [2])

    def test_g91_and_inch(self) -> None:
        steps, _ = run("G20 G91 G1 X1 F10")
        self.assertEqual(ends(steps), [(225.4, 100, -190)])
        self.assertAlmostEqual(steps[0].feed, 254.0)

    def test_feed_is_limited_to_the_rapid_feed(self) -> None:
        steps, _ = run("G1 X10 F99999", rapid_feed=5000.0)
        self.assertEqual(steps[0].feed, 5000.0)

    def test_default_feed_until_f(self) -> None:
        steps, _ = run("G1 X10", default_feed=250.0)
        self.assertEqual(steps[0].feed, 250.0)

    def test_inverse_time_and_feed_per_revolution(self) -> None:
        steps, skipped = run("G93 G1 X10 F30\nG1 X20\nG94 G1 X0 F100\nS800 M3\nG95 G1 X10 F0.1")
        self.assertEqual(skipped, [2])  # G93: F on every feed move
        self.assertAlmostEqual(steps[0].duration, 2.0)  # 60 / F30 seconds
        self.assertAlmostEqual(moves(steps)[2].feed, 80.0)  # 800 rpm x 0.1 mm

    def test_dwell_is_milliseconds(self) -> None:
        steps, skipped = run("G4 P2000\nG4")
        self.assertEqual(steps, [Dwell(1, 2.0)])
        self.assertEqual(skipped, [2])

    def test_g80_returns_to_rapid(self) -> None:
        log: dict = {}
        run("G1 X1 F100\nG80\nX2", modal_log=log)
        self.assertEqual(log[3].motion, 0)


class ArcTests(unittest.TestCase):
    def test_masso_example_arc(self) -> None:
        steps, _ = run("G0 X50 Y40 Z-1\nG2 X20 Y10 I-30 J0 F100", offsets=((0, 0, -100),),
                       start=(0, 0, -100))
        arc = steps[-1]
        self.assertEqual(arc.center, (20.0, 40.0))
        self.assertAlmostEqual(arc.sweep, -math.pi / 2)

    def test_helix_and_full_circle(self) -> None:
        steps, _ = run("G1 F100\nG3 X0 Y0 Z-3 I10 J0")
        arc = steps[0]
        self.assertAlmostEqual(arc.sweep, math.tau)
        self.assertEqual(arc.end[2], -203.0)

    def test_r_arcs_up_to_90_degrees(self) -> None:
        steps, skipped = run("G1 F100\nG2 X10 Y10 R10\nG2 X30 Y10 R10\nG2 X40 Y0 R-5")
        self.assertEqual(skipped, [3, 4])  # half circle; negative R
        self.assertEqual(steps[0].center, (210.0, 100.0))
        self.assertAlmostEqual(steps[0].sweep, -math.pi / 2)

    def test_planes(self) -> None:
        steps, skipped = run("G18 G2 X10 Z10 I5 K0 F100\nG19 G3 Y10 Z10 J5 K0\nG17 G2 X0 Y0 K5")
        self.assertEqual(steps[0].plane, (2, 0, 1))
        self.assertEqual(steps[1].plane, (1, 2, 0))
        self.assertEqual(skipped, [3])  # K is not used in G17

    def test_arc_errors_skip_the_line(self) -> None:
        _, skipped = run("G1 F100\nG2 X10 Y0 I1 J0\nG2 X10\nG2 X10 Y0 I5 P2\nG2 X5 Y5 I5 A10",
                         limits=LIMITS5, start=START + (0, 0), offsets=(G54 + (0, 0),))
        self.assertEqual(skipped, [2, 3, 4, 5])

    def test_arc_outside_the_travel(self) -> None:
        with self.assertRaisesRegex(NcAlarm, "outside"):
            run("G1 F100\nG2 X0 Y0 I0 J-60")


class ToolTests(unittest.TestCase):
    def test_tool_change_does_not_move(self) -> None:
        steps, _ = run("T2 M6\nT2 M6\nT3\nM6\nM6.1", start_tool=1)
        self.assertEqual(steps, [ToolChange(1, 2), ToolChange(4, 3), ToolChange(5, 0)])

    def test_t_after_m6_uses_the_previous_tool(self) -> None:
        steps, _ = run("T2\nM6 T3\nM6")
        self.assertEqual(steps, [ToolChange(2, 2), ToolChange(3, 3)])

    def test_tool_numbers(self) -> None:
        _, skipped = run("T0 M6\nT100\nT101\nT111\nT105\nT119\nT1.5\nM6")
        self.assertEqual(skipped, [5, 6, 7])  # T105, T119, T1.5

    def test_m6_without_t_is_skipped(self) -> None:
        _, skipped = run("M6")
        self.assertEqual(skipped, [1])


class WorkOffsetTests(unittest.TestCase):
    OFFSETS = (G54, (300.0, 50.0, -150.0))

    def test_select_and_g54_1(self) -> None:
        offsets = list(self.OFFSETS) + [(0, 0, 0)] * 4 + [(10.0, 10.0, -10.0)]
        steps, _ = run("G55 G0 X0 Y0\nG54.1 P1 G0 X0 Y0\nG54.1 P101", offsets=offsets)
        self.assertEqual(steps[0], SelectWorkOffset(1, 1, (300.0, 50.0, -150.0)))
        self.assertEqual(ends(steps), [(300, 50, -190), (10, 10, -190)])
        self.assertEqual(steps[2].index, 6)

    def test_g10_l2_l2_1_l20_l20_1(self) -> None:
        steps, skipped = run("G10 L2 P2 X10 Y20\nG10 L2.1 P1 X10\nG10 L20 P50 Z-5\n"
                             "G10 L20.1 P0 X0 Y0\nG10 L2 P7 X0\nG10 L3 P1 X0\nG10 L2 P1",
                             offsets=self.OFFSETS)
        self.assertEqual(steps[0], SetWorkOffset(1, (10.0, 20.0, -150.0), 1))
        self.assertEqual(steps[1], SetWorkOffset(2, (210.0, 100.0, -200.0), 0))  # here + 10
        self.assertEqual(steps[2], SetWorkOffset(3, (0.0, 0.0, -5.0), 55))
        self.assertEqual(steps[3], SetWorkOffset(4, (200.0, 100.0, -200.0), 0))
        self.assertEqual(skipped, [5, 6, 7])

    def test_g10_moves_the_following_blocks(self) -> None:
        steps, _ = run("G10 L2 P1 X0 Y0 Z0\nG0 X10 Y10 Z-10")
        self.assertEqual(ends(steps), [(10, 10, -10)])

    def test_g92_and_g92_1(self) -> None:
        steps, _ = run("G92 X10 Y20\nG0 X0 Y0\nG92.1\nG0 X0 Y0")
        self.assertEqual(steps[0], SetTemporaryOffset(1, (-10.0, -20.0, 0.0)))
        self.assertEqual(ends(steps), [(190, 80, -190), (200, 100, -190)])
        self.assertEqual(steps[2], SetTemporaryOffset(3, (0.0, 0.0, 0.0)))

    def test_g92_after_a_probe_touch_example(self) -> None:
        # MASSO: G38.2 Z-50 / G92 Z0 / G0 Z1 (after the touch the rest is compiled again)
        steps, _ = run("G92 Z0\nG0 Z1", start=(200.0, 100.0, -230.0))
        self.assertEqual(ends(steps), [(200, 100, -229)])

    def test_g53_machine_coordinates_this_line_only(self) -> None:
        steps, skipped = run("G53 G0 Z0\nG53 G1 X10 Y20 F100\nG0 X0\nG53 X5")
        self.assertEqual(ends(steps), [(200, 100, 0), (10, 20, 0), (200, 20, 0), (5, 20, 0)])
        self.assertEqual(skipped, [])


class HomeAndParkingTests(unittest.TestCase):
    def test_g28_z_first(self) -> None:
        steps, _ = run("G28", home=(0.0, 0.0, 0.0))
        self.assertEqual(ends(steps), [(200, 100, 0), (0, 0, 0)])

    def test_g28_with_an_intermediate_point(self) -> None:
        steps, _ = run("G91 G28 Z8", home=(0.0, 0.0, 0.0))
        self.assertEqual(ends(steps), [(200, 100, -182), (200, 100, 0)])
        steps, _ = run("G28 X0 Y0", home=(0.0, 0.0, 0.0), start=(250.0, 150.0, -190.0))
        self.assertEqual(ends(steps), [(200, 100, -190), (0, 0, -190)])

    def test_g28_unwinds_an_endless_rotary_axis(self) -> None:
        steps, _ = run("G91 G28 B0", start=START + (0.0, 900.0), limits=LIMITS5,
                       offsets=(G54 + (0.0, 0.0),))
        self.assertEqual(ends(steps)[0][4] % 360.0, 0.0)  # a whole turn ...
        self.assertLessEqual(abs(ends(steps)[0][4] - 900.0), 180.0)  # ... within half a turn
        self.assertIsInstance(steps[-1], Jump)
        self.assertEqual(steps[-1].end[4], 0.0)

    def test_g30_parking(self) -> None:
        steps, _ = run("G30", home=(0.0, 0.0, 0.0), parking=(400.0, 170.0, -50.0))
        self.assertEqual(ends(steps), [(200, 100, 0), (400, 170, 0), (400, 170, -50)])


class ProbeTests(unittest.TestCase):
    def test_g38_2_targets_are_machine_coordinates(self) -> None:
        steps, _ = run("G38.2 Z-250 F100")
        self.assertEqual(steps, [Probe(1, START, (200.0, 100.0, -250.0), 100.0, False, True, False)])

    def test_g38_6_digitizes_in_work_coordinates(self) -> None:
        steps, _ = run("G38.6 Z-3 F100")
        self.assertTrue(steps[0].digitize)
        self.assertEqual(steps[0].end, (200.0, 100.0, -203.0))

    def test_g38_7_centre(self) -> None:
        steps, skipped = run("G38.7 F100\nG38.7 X1 F100")
        self.assertEqual(steps, [CenterProbe(1, START, 100.0)])
        self.assertEqual(skipped, [2])

    def test_continue_after_a_touch(self) -> None:
        lines = ["G38.2 Z-250 F100", "G92 Z0", "G0 Z1"]
        log: dict = {}
        compile_program(lines, START, LIMITS, work_offsets=[G54], modal_log=log)
        rest = compile_program(lines, (200.0, 100.0, -231.0), LIMITS, work_offsets=[G54],
                               first_line=2, initial_state=log[1])
        self.assertEqual(rest[-1].end, (200.0, 100.0, -230.0))


class CycleTests(unittest.TestCase):
    def test_g81_g98_returns_to_the_initial_z(self) -> None:
        steps, _ = run("G98 G81 X10 Y10 Z-5 R2 F100\nX20")
        self.assertEqual(ends(steps)[:4], [(210, 110, -190), (210, 110, -198), (210, 110, -205),
                                           (210, 110, -190)])
        self.assertEqual(ends(steps)[4], (220, 110, -190))

    def test_g99_returns_to_r(self) -> None:
        steps, _ = run("G99 G81 X10 Z-5 R2 F100")
        self.assertEqual(ends(steps)[-1], (210, 100, -198))

    def test_g82_dwell_milliseconds(self) -> None:
        steps, _ = run("G82 X10 Z-5 R2 P1000 F100")
        self.assertIn(Dwell(1, 1.0), steps)

    def test_g73_pecks_back_off_1_mm(self) -> None:
        steps, _ = run("G73 X0 Z-3 R0 Q1 F100")
        z = [round(s.end[2] + 200, 6) for s in moves(steps)]
        self.assertEqual(z, [0, -1, 0, -2, -1, -3, 10])

    def test_g83_pecks_go_back_to_r(self) -> None:
        steps, _ = run("G83 X0 Z-2 R1 Q1 F100")
        z = [round(s.end[2] + 200, 6) for s in moves(steps)]
        # R1, peck to 0, back to R, rapid to 1 mm above 0 (= R: no move), peck to -1,
        # back to R, rapid to 0, peck to -2, back to the initial Z
        self.assertEqual(z, [1, 0, 1, -1, 1, 0, -2, 10])

    def test_k_repeats_incremental(self) -> None:
        steps, _ = run("G91 G81 X10 Z-5 R-8 K3 F100")
        holes = sorted({(round(s.end[0], 6)) for s in moves(steps)})
        self.assertEqual(holes, [210, 220, 230])

    def test_missing_words(self) -> None:
        _, skipped = run("G81 X10 Z-5 F100\nG83 X10 Z-5 R1 F100\nG73 X1 Z-5 R1 Q0 F100")
        self.assertEqual(skipped, [1, 2, 3])


class CutterCompensationTests(unittest.TestCase):
    SQUARE = """
        T2 M6
        G0 X-50 Y-25
        G1 Z-5 F250
        G41
        X-25
        X25
        Y25
        X-25
        Y-25
        G40
        X-50 Y-50
    """

    def test_right_compensation_goes_round_the_outside(self) -> None:
        steps, skipped = run(self.SQUARE.replace("G41", "G42"), offsets=((0.0, 0.0, -100.0),),
                             start=(0.0, 0.0, 0.0), tool_diameters={2: 12.0},
                             limits=((-100, 100), (-100, 100), (-280, 0)))
        self.assertEqual(skipped, [])
        corners = [(round(s.end[0], 6), round(s.end[1], 6)) for s in moves(steps)[2:]]
        # The path runs counter-clockwise: right of it is outside (y -25 - 6).
        self.assertEqual(corners[0], (-25.0, -31.0))
        self.assertIn((25.0, -31.0), corners)
        self.assertIn((31.0, 25.0), corners)
        arcs = [s for s in steps if isinstance(s, Arc)]
        self.assertEqual(len(arcs), 3)  # the three outside corners are rounded
        self.assertTrue(all(abs(a.radius - 6.0) < 1e-9 for a in arcs))
        self.assertEqual(corners[-1], (-50.0, -50.0))

    def test_left_compensation_cuts_inside(self) -> None:
        steps, _ = run(self.SQUARE, offsets=((0.0, 0.0, -100.0),),
                       start=(0.0, 0.0, 0.0), tool_diameters={2: 12.0},
                       limits=((-100, 100), (-100, 100), (-280, 0)))
        corners = [(round(s.end[0], 6), round(s.end[1], 6)) for s in moves(steps)[2:]]
        self.assertEqual(corners[:4], [(-25.0, -19.0), (19.0, -19.0), (19.0, 19.0), (-19.0, 19.0)])
        self.assertFalse([s for s in steps if isinstance(s, Arc)])

    def test_p_adds_to_the_radius_and_z_moves_are_skipped(self) -> None:
        steps, skipped = run("G41 P1\nG1 X10 F100\nZ-5\nX20\nG40\nX30", tool_diameters={})
        self.assertEqual(skipped, [3])
        self.assertAlmostEqual(moves(steps)[0].end[1], 101.0)


class ToolLengthTests(unittest.TestCase):
    def test_the_tool_in_the_spindle_moves_z_by_its_offset(self) -> None:
        steps, _ = run("G0 Z20\nG53 G0 Z0\nT4 M6\nG0 Z10\nT3 M6\nG0 Z10", start_tool=2,
                       available_tools={2, 3, 4}, tool_offsets={4: 30.0, 3: -5.0})
        z = [round(m.end[2], 6) for m in moves(steps) if m.end[2] != 0.0]
        self.assertEqual(z, [-180.0, -160.0, -195.0])  # T2 (no offset), T4 +30, T3 -5

    def test_g10_l2_1_and_g92_use_the_tool_tip(self) -> None:
        steps, _ = run("T4 M6\nG10 L2.1 P1 Z0\nG92 Z5", start_tool=2, available_tools={4},
                       tool_offsets={4: 30.0})
        g10 = [s for s in steps if isinstance(s, SetWorkOffset)][0]
        self.assertAlmostEqual(g10.offset[2], -190.0 - 30.0)  # the tip, not the spindle nose
        g92 = [s for s in steps if isinstance(s, SetTemporaryOffset)][0]
        self.assertAlmostEqual(g92.offset[2], -5.0)


class RotationTests(unittest.TestCase):
    def test_g68_rotates_about_a_point(self) -> None:
        steps, skipped = run("G68 X0 Y0 R90\nG0 X10 Y0\nG69\nG0 X10 Y0\nG68 X0 Y0")
        self.assertEqual(ends(steps), [(200, 110, -190), (210, 100, -190)])
        self.assertEqual(skipped, [5])


class MCodeTests(unittest.TestCase):
    def test_stops(self) -> None:
        steps, _ = run("M0\nM1\nM30 L3\nG0 X1")
        self.assertEqual(steps, [Pause(1), Pause(2, optional=True), ProgramEnd(3, 3)])
        steps, _ = run("M2")
        self.assertEqual(steps, [ProgramEnd(1, 1)])

    def test_clamp_interlocks(self) -> None:
        log: dict = {}
        steps, _ = run("M11\nM3 S1000\nM10\nM3\nM11", modal_log=log)
        self.assertEqual(log[2].spindle, "STOP")  # clamp open: no spindle
        self.assertEqual(log[4].spindle, "CW")
        self.assertFalse(log[5].clamp_open)  # spindle running: stays closed
        self.assertTrue(any(isinstance(s, Message) and "stays closed" in s.text for s in steps))

    def test_outputs_and_door(self) -> None:
        log: dict = {}
        _, skipped = run("M62 P3\nM64 P16\nM65 P3\nM62 P17\nM85", modal_log=log)
        self.assertEqual(log[3].outputs, frozenset({16}))
        self.assertTrue(log[5].door_open)
        self.assertEqual(skipped, [4])

    def test_m66_without_inputs(self) -> None:
        steps, _ = run("M66 P4 L3 Q1000 S2\nG0 X1\nG0 X2\nM66 P4 L4 Q1000 S2\nG0 X3\nG0 X4\nG0 X5")
        self.assertIn(Dwell(1, 1.0), steps)  # waits for a high input: times out
        self.assertEqual([e[0] for e in ends(steps)], [201, 202, 205])  # low: skips 2 lines

    def test_msg_and_coolant(self) -> None:
        log: dict = {}
        steps, _ = run("MSG Load Material\nM8\nM7\nM9", modal_log=log)
        self.assertEqual(steps[0], Message(1, "Load Material"))
        self.assertTrue(log[2].flood and log[3].mist)
        self.assertFalse(log[4].coolant)


class SubprogramTests(unittest.TestCase):
    def test_expand_with_repeats_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "10.nc").write_text("G91 G0 X1\nM99\nG0 X99\n")
            flat, origin = expand_subprograms(["G90", "M98 P10 L2", "M98 P11", "M30"], Path(folder))
        self.assertEqual(flat, ["G90", "M98 P10 L2", "G91 G0 X1", "M99", "G91 G0 X1", "M99",
                                "M98 P11", "MSG sub-program 11.nc not found", "M00", "M30"])
        self.assertEqual(origin, [1, 2, 2, 2, 2, 2, 3, 3, 3, 4])
        steps, _ = run("\n".join(flat))
        self.assertEqual(ends(steps), [(201, 100, -190), (202, 100, -190)])
        self.assertIsInstance(steps[-2], Pause)

    def test_nesting_is_limited(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "1.nc").write_text("M98 P1\nM99\n")
            flat, _ = expand_subprograms(["M98 P1"], Path(folder))
        self.assertEqual(flat.count("M98 P1"), 6)
        self.assertIn("MSG sub-programs nested too deep", flat)


class ModalTests(unittest.TestCase):
    def test_g_code_labels(self) -> None:
        log: dict = {}
        run("G91 G18 G95 G99 G81 X1 Z-1 R1 F0.1 S100", modal_log=log)
        codes = log[1].g_codes()
        for code in ("G81 Drill", "G18 ZX Plane", "G91 Incremental", "G95 Units/Rev", "G99 R Plane"):
            self.assertIn(code, codes)
        self.assertIn("G80 No Motion", ModalState(None, True, False, None, 0, "STOP", False, None).g_codes())


class ExampleProgramTests(unittest.TestCase):
    FOLDER = Path(__file__).resolve().parents[1] / "app_virtual_cnc" / "nc_programms"

    def test_every_example_runs_without_skipped_lines(self) -> None:
        for path in sorted(self.FOLDER.glob("*.nc")):
            with self.subTest(path.name):
                five = path.name.startswith("5axis")
                lines, _ = expand_subprograms(path.read_text().splitlines(), self.FOLDER)
                skipped: list[NcError] = []
                compile_program(lines, (0.0,) * (5 if five else 3), LIMITS5 if five else LIMITS,
                                work_offsets=[(239.2, 101.062, -230.216, 0.0, 0.0)],
                                available_tools={1, 2, 3, 4, 5}, start_tool=1, skipped=skipped)
                self.assertEqual([str(e) for e in skipped], [])

    def test_probe_and_drill_sets_g54_from_the_touches(self) -> None:
        lines = (self.FOLDER / "3axis_probe_and_drill.nc").read_text().splitlines()
        old = (239.2, 101.062, -230.216)  # the last part's G54 (T1 and T2 alike)
        part = (243.0, 98.0, -230.216)  # this part: 3.8 mm right, 3 mm nearer
        # Where each probe move stops (machine): the ball touches the top or an edge.
        touch = {"Z": lambda p: (p[0], p[1], part[2]),
                 "X": lambda p: (part[0] - 52.0, p[1], p[2]),
                 "Y": lambda p: (p[0], part[1] - 47.0, p[2])}
        offsets = [old]
        position, line, state, log = (0.0, 0.0, 0.0), 1, None, {}
        drilled = []
        while True:  # as the GUI: after each touch the rest is compiled again from there
            steps = compile_program(lines, position, LIMITS, work_offsets=offsets, available_tools={1, 4},
                                    start_tool=2, first_line=line, initial_state=state, modal_log=log,
                                    tool_offsets={4: 30.0})  # T4 measured 105 mm, 30 more than T1
            probe = next((s for s in steps if isinstance(s, Probe)), None)
            for step in steps[:steps.index(probe) if probe else None]:
                if isinstance(step, SetWorkOffset):
                    offsets = [step.offset]
            if probe is None:
                drilled = [s for s in steps if isinstance(s, Move) and not s.rapid]
                break
            axis = "XYZ"[[a != b for a, b in zip(probe.start, probe.end)].index(True)]
            position, line, state = touch[axis](probe.start), probe.line + 1, log[probe.line]
        self.assertEqual(tuple(round(v, 6) for v in offsets[0]), part)
        self.assertEqual({(round(m.end[0], 6), round(m.end[1], 6)) for m in drilled}, {part[:2]})
        self.assertAlmostEqual(min(m.end[2] for m in drilled), part[2] + 30 - 20)  # T4's tip 20 deep

    def test_boss_probe_and_mill_hole(self) -> None:
        lines = (self.FOLDER / "3axis_boss_probe_mill_hole.nc").read_text().splitlines()
        part = (241.0, 99.0, -231.0)  # top centre of this part (machine, for T1)
        touch = {("Z", -1): lambda p: (p[0], p[1], part[2]),
                 ("X", 1): lambda p: (part[0] - 52.0, p[1], p[2]),
                 ("X", -1): lambda p: (part[0] + 52.0, p[1], p[2]),
                 ("Y", 1): lambda p: (p[0], part[1] - 47.0, p[2]),
                 ("Y", -1): lambda p: (p[0], part[1] + 47.0, p[2])}
        offsets = [(239.2, 101.062, -230.216)]
        position, line, state, log, touches = (0.0, 0.0, 0.0), 1, None, {}, []
        while True:
            skipped: list[NcError] = []
            steps = compile_program(lines, position, LIMITS, work_offsets=offsets, available_tools={1, 2},
                                    start_tool=2, first_line=line, initial_state=state, modal_log=log,
                                    tool_offsets={2: 0.5}, skipped=skipped)  # T2 measured 75.5 mm
            self.assertEqual(skipped, [])
            probe = next((s for s in steps if isinstance(s, Probe)), None)
            for step in steps[:steps.index(probe) if probe else None]:
                if isinstance(step, SetWorkOffset):
                    offsets = [step.offset]
            if probe is None:
                break
            index = [a != b for a, b in zip(probe.start, probe.end)].index(True)
            direction = 1 if probe.end[index] > probe.start[index] else -1
            touches.append(("XYZ"[index], direction))
            position, line, state = touch[touches[-1]](probe.start), probe.line + 1, log[probe.line]
        self.assertEqual(touches, [("Z", -1), ("X", 1), ("X", -1), ("Y", 1), ("Y", -1)])
        self.assertEqual(tuple(round(v, 6) for v in offsets[0]), part)
        changes = [s.tool for s in steps if isinstance(s, ToolChange)]
        self.assertEqual(changes, [2])
        cuts = [s for s in steps if isinstance(s, Arc)]
        self.assertEqual(len(cuts), 6)
        for arc in cuts:  # path radius 4 about the part centre: a 20 mm hole with the 12 mm cutter
            self.assertAlmostEqual(arc.center[0], part[0])
            self.assertAlmostEqual(arc.center[1], part[1])
            self.assertAlmostEqual(math.dist(arc.end[:2], part[:2]), 4.0)
        self.assertAlmostEqual(min(a.end[2] for a in cuts), part[2] + 0.5 - 5)  # tip 5 mm deep

    def test_drill_6_holes(self) -> None:
        path = self.FOLDER / "5axis_drill_6_holes.nc"
        steps = compile_program(path.read_text().splitlines(), (0.0,) * 5, LIMITS5,
                                work_offsets=[(239.2, 101.06, -230.2, 0.0, 0.0)], available_tools={4},
                                tool_offsets={4: 30.0})  # T4 measured: 105 mm
        g10 = [s for s in steps if isinstance(s, SetWorkOffset)]
        self.assertEqual(g10[0].offset, (351.696, 74.068, -225.216, 0.0, 0.0))
        b_values = sorted({round(s.end[4], 6) for s in steps if isinstance(s, Move)})
        self.assertEqual(b_values, [0, 60, 120, 180, 240, 300])
        self.assertAlmostEqual(min(s.end[2] for s in steps if isinstance(s, Move)), -147.416)


if __name__ == "__main__":
    unittest.main()
