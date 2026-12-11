import tempfile
import unittest
from pathlib import Path

from virtual_cnc.cnc_settings import (
    CncSettings,
    ToolSetter,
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
    set_ini_value,
)


def write_settings(text: str) -> Path:
    path = Path(tempfile.mkdtemp()) / "cnc_settings.ini"
    path.write_text(text, encoding="utf-8")
    return path


class SettingsTests(unittest.TestCase):
    def test_release_default_settings(self) -> None:
        app_folder = Path(__file__).resolve().parents[1] / "app_virtual_cnc"  # what a release ships
        machine_folder = app_folder / "nc_machines" / "optimill_bf20"
        expected = {"3axis": (239.2, 101.0617, -230.216, 0.0, 0.0),
                    "5axis": (351.696, 74.068, -225.216, 0.0, 0.0)}
        for machine, offset in expected.items():
            settings = load_settings(machine_folder / f"cnc_settings_{machine}.ini")
            self.assertEqual(
                (settings.rapid_feed, settings.default_feed, settings.home_x, settings.home_y, settings.home_z),
                (5000, 2500, 0, 0, 0))
            self.assertEqual(settings.model, default_model("optimill_bf20", machine))
            self.assertTrue((machine_folder / settings.model).is_file(), settings.model)
            self.assertEqual(settings.work_offset, offset)
        from virtual_cnc.app_paths import machine_choices
        self.assertEqual(machine_choices(app_folder / "nc_machines"),
                         [("optimill_bf20", "3axis"), ("optimill_bf20", "5axis")])

    def test_machine_and_screen_in_the_app_config(self) -> None:
        path = Path(tempfile.mkdtemp()) / "cnc_control.ini"
        save_machine(path, "optimill_bf20", "5axis")
        save_orientation(path, "landscape")
        save_machine(path, "my_mill", "3axis")
        from virtual_cnc.app_paths import read_app_config
        self.assertEqual(read_app_config(path), ("my_mill", "3axis", "landscape"))
        self.assertIn("type = 3axis", path.read_text(encoding="utf-8"))  # for 1.6.1
        with self.assertRaises(ValueError):
            save_machine(path, "..", "3axis")
        with self.assertRaises(ValueError):
            save_machine(path, "optimill_bf20", "a/b")

    def test_values_and_inline_comments(self) -> None:
        path = write_settings(
            "[feed]\nrapid_feed_mm_per_min = 4000  # fast\ndefault_feed_mm_per_min = 120\n"
            "[home]\nx_mm = 25.5\n"
        )
        self.assertEqual(load_settings(path), CncSettings(4000, 120, 25.5))

    def test_byte_order_mark_is_accepted(self) -> None:
        # Notepad and PowerShell may save UTF-8 with a BOM
        path = Path(tempfile.mkdtemp()) / "cnc_settings.ini"
        path.write_text("[home]\nx_mm = 10\n", encoding="utf-8-sig")
        self.assertEqual(load_settings(path).home_x, 10)
        set_ini_value(path, "home", "y_mm", "20")
        self.assertEqual(load_settings(path).home_y, 20)
        config = path.with_name("cnc_control.ini")
        config.write_text("[machine]\ntype = 5axis\n", encoding="utf-8-sig")
        from virtual_cnc.app_paths import read_app_config
        self.assertEqual(read_app_config(config)[:2], ("optimill_bf20", "5axis"))

    def test_missing_values_use_defaults(self) -> None:
        self.assertEqual(load_settings(write_settings("[home]\nx_mm = 10\n")).rapid_feed, 5000)

    def test_bad_values(self) -> None:
        for text, expected in {
            "[home]\nx_mm = 101\n": "x_mm",
            "[home]\ny_mm = -1\n": "y_mm",
            "[home]\ny_mm = 81\n": "y_mm",
            "[home]\nz_mm = 1\n": "z_mm",
            "[home]\nz_mm = -101\n": "z_mm",
            "[feed]\nrapid_feed_mm_per_min = 0\n": "rapid_feed",
            "[feed]\ndefault_feed_mm_per_min = fast\n": "must be a number",
        }.items():
            with self.subTest(text=text), self.assertRaises(ValueError) as raised:
                load_settings(write_settings(text))
            self.assertIn(expected, str(raised.exception))

    def test_orientation(self) -> None:
        path = write_settings("[screen]\norientation = Portrait\n")
        self.assertEqual(load_settings(path).orientation, "side")  # old portrait = side panel
        side = write_settings("[screen]\norientation = Side\n")
        self.assertEqual(load_settings(side).orientation, "side")
        with self.assertRaises(ValueError):
            load_settings(write_settings("[screen]\norientation = upside\n"))

    def test_save_orientation_keeps_comments(self) -> None:
        path = write_settings("# keep me\n[home]\nx_mm = 5\n")
        save_orientation(path, "side")
        self.assertEqual(load_settings(path), CncSettings(home_x=5, orientation="side"))
        with self.assertRaises(ValueError):
            save_orientation(path, "portrait")
        save_orientation(path, "landscape")
        text = path.read_text(encoding="utf-8")
        self.assertIn("# keep me", text)
        self.assertEqual(text.count("orientation ="), 1)
        self.assertEqual(load_settings(path).orientation, "landscape")

    def test_work_offset_round_trip(self) -> None:
        path = write_settings("[feed]\nrapid_feed_mm_per_min = 4000\n\n[home]\n# top\nz_mm = -40\n")
        save_work_offset(path, (1.5, -2.25, 30))
        settings = load_settings(path)
        self.assertEqual(settings.work_offset, (1.5, -2.25, 30, 0, 0))
        self.assertEqual((settings.rapid_feed, settings.home_z), (4000, -40))
        save_work_offset(path, (0, 0, 10))
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count("g54_z_mm"), 1)
        self.assertIn("# top", text)
        self.assertEqual(load_settings(path).work_offset, (0, 0, 10, 0, 0))
        save_work_offset(path, (0, 0, 10, -50, 120))
        self.assertEqual(load_settings(path).work_offset, (0, 0, 10, -50, 120))

    def test_g55_to_g59_and_the_active_offset(self) -> None:
        path = write_settings("[work_offset]\ng54_x_mm = 5\n")
        settings = load_settings(path)
        self.assertEqual(settings.active_offset, 0)
        self.assertEqual(settings.work_offsets[1:], [(0, 0, 0, 0, 0)] * 105)  # G55 .. G54.1 P100
        save_work_offset(path, (1, 2, 3), 2)  # G56
        save_active_offset(path, 2)
        settings = load_settings(path)
        self.assertEqual(settings.active_offset, 2)
        self.assertEqual(settings.work_offsets[0], (5, 0, 0, 0, 0))
        self.assertEqual(settings.work_offsets[2], (1, 2, 3, 0, 0))
        self.assertIn("active = G56", path.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "G54 to G59"):
            load_settings(write_settings("[work_offset]\nactive = G60\n"))

    def test_extended_offsets_and_parking(self) -> None:
        path = write_settings("[work_offset]\ng54_1_p50_x_mm = 7\nactive = G54.1  P50\n")
        settings = load_settings(path)
        self.assertEqual(settings.active_offset, 55)  # G54.1 P50
        self.assertEqual(settings.work_offsets[55], (7, 0, 0, 0, 0))
        save_active_offset(path, 6)
        self.assertIn("active = G54.1 P1", path.read_text(encoding="utf-8"))
        self.assertIsNone(settings.parking)
        save_parking(path, (400, 170, -50))
        self.assertEqual(load_settings(path).parking, (400, 170, -50))

    def test_tool_setter_and_tool_lengths(self) -> None:
        self.assertIsNone(load_settings(write_settings("[home]\nx_mm = 1\n")).tool_setter)
        path = write_settings("[tool_setter]\nx_mm = 39.2\ny_mm = 96\nz_safe_mm = -190\n"
                              "feed_mm_per_min = 500\ngauge_z_mm = -322.3\n")
        settings = load_settings(path)
        self.assertEqual(settings.tool_setter, ToolSetter(39.2, 96, -190, 500, -322.3))
        self.assertEqual(settings.tool_setter.tool_offsets({4: 105.0, 3: 70.0}), {4: 30.0, 3: -5.0})
        path2 = write_settings("[tool_setter]\nx_mm = 1\ny_mm = 1\nz_safe_mm = 1\nfeed_mm_per_min = 1\n"
                               "gauge_z_mm = 1\nauto_tool_zero = yes\nreference_length_mm = 60\n")
        setter = load_settings(path2).tool_setter
        self.assertTrue(setter.auto_tool_zero)
        self.assertEqual(setter.reference_length, 60)
        self.assertEqual(settings.tool_lengths, {})
        save_tool_length(path, 4, 105.01234)
        save_tool_length(path, 1, 75)
        self.assertEqual(load_settings(path).tool_lengths, {4: 105.0123, 1: 75.0})
        with self.assertRaisesRegex(ValueError, "gauge_z_mm"):
            load_settings(write_settings("[tool_setter]\nx_mm = 1\ny_mm = 1\nz_safe_mm = 1\n"
                                         "feed_mm_per_min = 1\n"))

    def test_offset_names_and_home(self) -> None:
        path = write_settings("[home]\n# top\nz_mm = 0\n")
        save_offset_name(path, 1, "  Vise   2 ")
        save_home(path, (10, 20, -5))
        settings = load_settings(path)
        self.assertEqual(settings.offset_names[:6], ("", "Vise 2", "", "", "", ""))
        self.assertEqual((settings.home_x, settings.home_y, settings.home_z), (10, 20, -5))
        self.assertIn("# top", path.read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            save_offset_name(path, 0, "a # b")

    def test_model(self) -> None:
        self.assertEqual(load_settings(write_settings("[home]\nx_mm = 1\n")).model, "cnc_cpl.sc")
        path = write_settings("[machine]\nmodel = optimill_f20_cpl.sc\n")
        self.assertEqual(load_settings(path).model, "optimill_f20_cpl.sc")
        with self.assertRaises(ValueError):
            load_settings(write_settings("[machine]\nmodel = machine.obj\n"))

    def test_home_check_can_be_left_to_the_caller(self) -> None:
        path = write_settings("[home]\nx_mm = 300\n")
        self.assertEqual(load_settings(path, limits=None).home_x, 300)
        with self.assertRaises(ValueError):
            load_settings(path)

    def test_set_value_in_existing_section(self) -> None:
        path = write_settings("[home]\nx_mm = 1\n\n[feed]\nrapid_feed_mm_per_min = 4000\n")
        set_ini_value(path, "home", "y_mm", "7")
        settings = load_settings(path)
        self.assertEqual((settings.home_x, settings.home_y, settings.rapid_feed), (1, 7, 4000))


if __name__ == "__main__":
    unittest.main()
