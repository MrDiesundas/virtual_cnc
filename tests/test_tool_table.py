import tempfile
import unittest
from pathlib import Path

from virtual_cnc.tool_table import load_tool_files, read_tool_file

SAMPLE = (
    "[Tool]\r\nType=0\r\nName=6,00 mm Schaftfr\xe4ser\r\nComment=\xe4hnl. ~~Hoffmann\r\n"
    "Number=60\r\nFreeLength=25\r\nFluteDiameter=6\r\nCuttingLength=13\r\nTotalLength=57\r\n"
    "SpindleSpeed=3000\r\nFeedRate=171\r\nTeeth=3\r\nFeedRateZ=86\r\nBevelLength=4"
)


class ToolFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())

    def test_reads_ansi_file(self) -> None:
        path = self.folder / "T60 (6,00 mm Schaftfr\xe4ser).tol"
        path.write_bytes(SAMPLE.encode("cp1252"))
        tool = read_tool_file(path)
        self.assertEqual((tool.number, tool.name), (60, "6,00 mm Schaftfr\xe4ser"))
        self.assertEqual((tool.diameter, tool.total_length, tool.free_length), (6, 57, 25))
        self.assertEqual((tool.teeth, tool.spindle_speed, tool.feed_rate), (3, 3000, 171))

    def test_folder_skips_other_files(self) -> None:
        (self.folder / "T60.tol").write_bytes(SAMPLE.encode("cp1252"))
        (self.folder / "notes.txt").write_text("hello")
        self.assertEqual(list(load_tool_files(self.folder)), [60])
        self.assertEqual(load_tool_files(self.folder / "missing"), {})

    def test_numbers_outside_t1_to_t100_are_left_out(self) -> None:
        (self.folder / "T120.tol").write_bytes(SAMPLE.replace("Number=60", "Number=120").encode("cp1252"))
        (self.folder / "T100.tol").write_bytes(SAMPLE.replace("Number=60", "Number=100").encode("cp1252"))
        self.assertEqual(list(load_tool_files(self.folder)), [100])


if __name__ == "__main__":
    unittest.main()
