import unittest

from virtual_cnc.nc_interpreter import compile_program
from virtual_cnc.teach import append_line, new_program, substitute_coordinates, taught_line

HERE = {"X": 12.0, "Y": -3.5, "Z": 5.0}


class TeachTests(unittest.TestCase):
    def test_substitute_keeps_other_words_and_comments(self) -> None:
        self.assertEqual(substitute_coordinates("N10 G1 X1 Y2 Z3 F300 (cut)", HERE),
                         "N10 G1 X12.000 Y-3.500 Z5.000 F300 (cut)")
        self.assertEqual(substitute_coordinates("g0 x1.5 (X9 stays) z-2 ; Y8 too", HERE),
                         "g0 x12.000 (X9 stays) z5.000 Y-3.500 ; Y8 too")

    def test_missing_axes_are_added(self) -> None:
        self.assertEqual(substitute_coordinates("G0 Z10", HERE), "G0 Z5.000 X12.000 Y-3.500")
        five = {**HERE, "A": -50.0, "B": 0.0}
        self.assertEqual(substitute_coordinates("G1 X0 Y0 Z0 A10", five),
                         "G1 X12.000 Y-3.500 Z5.000 A-50.000 B0.000")

    def test_line_without_coordinates(self) -> None:
        for line in ("M3 S1000", "", "(X1 Y2)", "G21 G90"):
            self.assertIsNone(substitute_coordinates(line, HERE), line)

    def test_new_program_compiles(self) -> None:
        lines = new_program({"X": 1.0, "Y": 2.0, "Z": -0.0}, "G54", 1, 250)
        self.assertEqual(lines, ["(Taught program)", "G90 G21 G54", "T1 M6", "G01 X1.000 Y2.000 Z0.000 F250",
                                 "M30"])
        steps = compile_program(lines, (0.0, 0.0, 10.0), ((-100, 100), (-100, 100), (-100, 100)))
        self.assertEqual(steps[-2].end, (1.0, 2.0, 0.0))  # machine = work here; then M30

    def test_append_line(self) -> None:
        lines = new_program(HERE, "G55", None, 250)
        self.assertEqual(append_line(lines, None), 4)  # before M30
        self.assertEqual(append_line(lines, 3), 4)
        self.assertEqual(append_line(["G0 X1", "G1 X2", ""], None), 3)
        self.assertEqual(append_line([], None), 1)
        self.assertEqual(taught_line(HERE), "G01 X12.000 Y-3.500 Z5.000")


if __name__ == "__main__":
    unittest.main()
