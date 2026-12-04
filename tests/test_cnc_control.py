import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from virtual_cnc.cnc_control import (
    candidate_ports,
    find_running_solidcraft,
    find_tools,
    HolderGeometry,
    home_moves,
    list_nc_programs,
    probe_summary,
    probe_touch_axis,
    read_axis_positions,
    read_holder_geometry,
    tool_build_commands,
    read_joint_limits,
    run_start_script,
)
from virtual_cnc.joint_control import PORT_RANGE


class FakeSolidCraft:
    """Answers control requests that carry the right token, like SolidCraft in remote mode."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.listener = socket.socket()
        self.port = 0
        for port in PORT_RANGE:  # the GUI only searches SolidCraft's port range
            try:
                self.listener.bind(("127.0.0.1", port))
            except OSError:
                continue
            self.port = port
            break
        if not self.port:
            raise unittest.SkipTest("no free port in SolidCraft's range")
        self.listener.listen()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            with connection:
                request = json.loads(connection.makefile("rb").readline())
                if request.get("token") == self.token:
                    reply = {"id": request["id"], "ok": True, "result": {"ready": True}}
                else:
                    reply = {"id": request["id"], "ok": False, "error": "bad token"}
                connection.sendall((json.dumps(reply) + "\n").encode())

    def close(self) -> None:
        self.listener.close()


class FindRunningSolidCraftTests(unittest.TestCase):
    def setUp(self) -> None:
        self.control_dir = Path(tempfile.mkdtemp())
        environment = {"SOLIDCRAFT_CONTROL_DIR": str(self.control_dir)}
        patcher = mock.patch.dict(os.environ, environment)
        patcher.start()
        os.environ.pop("SOLIDCRAFT_CONTROL_TOKEN", None)
        self.addCleanup(patcher.stop)

    def test_current_port_is_tried_first(self) -> None:
        (self.control_dir / "current.port").write_text("27885\n")
        ports = candidate_ports()
        self.assertEqual(ports[0], 27885)
        self.assertEqual(sorted(ports), list(PORT_RANGE))

    def test_connects_to_running_instance(self) -> None:
        server = FakeSolidCraft("secret")
        self.addCleanup(server.close)
        (self.control_dir / f"{server.port}.token").write_text("secret\n")
        client = find_running_solidcraft()
        self.assertIsNotNone(client)
        self.assertEqual(client.port, server.port)

    def test_stale_token_or_no_instance_returns_none(self) -> None:
        server = FakeSolidCraft("new-token")
        self.addCleanup(server.close)
        (self.control_dir / f"{server.port}.token").write_text("old-token")
        self.assertIsNone(find_running_solidcraft(timeout=0.5))


@unittest.skipUnless(os.name == "nt", "batch files need Windows")
class StartScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())

    def write_script(self, body: str) -> Path:
        script = self.folder / "start_solidcraft.bat"
        script.write_text("@echo off\r\n" + body.replace("\n", "\r\n"), encoding="utf-8")
        return script

    def test_passes_the_port_and_succeeds(self) -> None:
        marker = self.folder / "port.txt"
        script = self.write_script(f'echo %~1> "{marker}"\nexit /b 0\n')
        run_start_script(27885, script)
        self.assertEqual(marker.read_text().strip(), "27885")

    def test_passes_the_model(self) -> None:
        marker = self.folder / "model.txt"
        script = self.write_script(f'echo %~2> "{marker}"\nexit /b 0\n')
        run_start_script(27885, script, model=Path(r"C:\machines\optimill_f20_cpl.sc"))
        self.assertEqual(marker.read_text().strip(), r"C:\machines\optimill_f20_cpl.sc")

    def test_failure_reports_the_script_output(self) -> None:
        script = self.write_script("echo SolidCraft not found: X:\\nowhere.exe\nexit /b 2\n")
        with self.assertRaises(RuntimeError) as raised:
            run_start_script(27885, script)
        self.assertIn("SolidCraft not found: X:\\nowhere.exe", str(raised.exception))

    def test_missing_script(self) -> None:
        with self.assertRaises(RuntimeError) as raised:
            run_start_script(27885, self.folder / "start_solidcraft.bat")
        self.assertIn("was not found", str(raised.exception))


class JointLimitsTests(unittest.TestCase):
    def test_reads_the_slider_limits(self) -> None:
        inspection = {"joints": [{"name": "x-axis", "values": [
            {"name": "distance", "value": 12.0, "limits": [0.0, 480.0]}]}]}
        self.assertEqual(read_joint_limits(inspection, "x-axis", 0), (0.0, 480.0))

    def test_no_limits(self) -> None:
        for values in ([{"value": 1.0, "limits": None}], [{"value": 1.0}], []):
            with self.subTest(values=values):
                inspection = {"joints": [{"name": "z-axis", "values": values}]}
                self.assertIsNone(read_joint_limits(inspection, "z-axis", 0))
        self.assertIsNone(read_joint_limits({"joints": []}, "z-axis", 0))


class AxisPositionsTests(unittest.TestCase):
    def test_reads_all_axes_from_one_inspection(self) -> None:
        inspection = {"joints": [
            {"name": "z-column", "values": []},
            {"name": "x-axis", "values": [{"value": 214.2}]},
            {"name": "y-axis", "values": [{"value": 96.0617}]},
            {"name": "z-axis", "values": [{"value": -250.5}]},
        ]}
        index = {"X": 0, "Y": 0, "Z": 0}
        self.assertEqual(read_axis_positions(inspection, index), (214.2, 96.0617, -250.5))
        inspection["joints"].pop()
        self.assertIsNone(read_axis_positions(inspection, index))


class ListProgramsTests(unittest.TestCase):
    def test_own_files_first_then_subfolders(self) -> None:
        folder = Path(tempfile.mkdtemp())
        (folder / "parts").mkdir()
        for name in ("b.nc", "A.tap", "notes.txt", "parts/z.nc", "parts/c.ngc"):
            (folder / name).write_text("G0 X0\n")
        shown = [p.relative_to(folder).as_posix()
                 for p in list_nc_programs(folder, ("*.nc", "*.ngc", "*.tap"))]
        self.assertEqual(shown, ["A.tap", "b.nc", "parts/c.ngc", "parts/z.nc"])
        self.assertEqual(list_nc_programs(folder / "missing", ("*.nc",)), [])


class ProbeSummaryTests(unittest.TestCase):
    def test_touch_axis(self) -> None:
        self.assertEqual(probe_touch_axis((-60, 0, -5), (-40, 0, -5)), (0, 1))
        self.assertEqual(probe_touch_axis((0, 0, 5), (0, 0, -10)), (2, -1))
        self.assertIsNone(probe_touch_axis((0, 0, 0), (5, 5, 0)))

    def test_top_centre_and_width(self) -> None:
        touches = [(2, -1, (0, 0, 0.02)), (0, 1, (-52.1, 0, -5)), (0, -1, (51.9, 0, -5)),
                   (1, 1, (0, -47.0, -5)), (1, -1, (0, 47.0, -5))]
        text = probe_summary(touches, 2.0, (239.2, 101.0617, -230.216))
        self.assertIn("top Z+0.020", text)
        self.assertIn("X centre X-0.100 (machine X+239.100), width 100.000", text)
        self.assertIn("Y centre Y+0.000 (machine Y+101.062), width 90.000", text)

    def test_single_edges_and_nothing(self) -> None:
        self.assertIn("X low edge X-50.000", probe_summary([(0, 1, (-52, 0, 0))], 2.0, (0, 0, 0)))
        self.assertIn("Y high edge Y+45.000", probe_summary([(1, -1, (0, 47, 0))], 2.0, (0, 0, 0)))
        self.assertEqual(probe_summary([], 2.0, (0, 0, 0)), "")


class CreateToolTests(unittest.TestCase):
    HOLDER = HolderGeometry(139.8, 8.11, 282.72, "(32 mm) / 2", "45")

    def tool(self, **fields):
        from virtual_cnc.tool_table import ToolData
        values = dict(number=80, name="8 mm", diameter=8.0, total_length=60, free_length=30,
                      cutting_length=19, teeth=3, spindle_speed=0, feed_rate=0, feed_rate_z=0,
                      path=Path("T80.tol"))
        values.update(fields)
        return ToolData(**values)

    def test_reads_the_holder_feature(self) -> None:
        inspection = {"definition": {"axis": [0.0, 0.0, 1.0], "base": [139.8, 8.11, 282.72],
                                     "height": "45", "radius": "(32 mm) / 2"}}
        self.assertEqual(read_holder_geometry(inspection), self.HOLDER)
        with self.assertRaises(RuntimeError):
            read_holder_geometry({"definition": {"axis": [1, 0, 0], "base": [0, 0, 0],
                                                 "height": "1", "radius": "1"}})

    def test_commands_build_holder_cutter_joint(self) -> None:
        commands = tool_build_commands(80, self.tool(), self.HOLDER, "spindle:1")
        names = [c["command"] for c in commands]
        self.assertEqual(names, ["component.create", "solid.cylinder", "solid.cylinder",
                                 "component.activate", "joint.as_built", "browser.visibility"])
        cutter = commands[2]["params"]
        self.assertEqual((cutter["diameter"], cutter["height"], cutter["base"]),
                         ("8 mm", "30", [139.8, 8.11, 252.72]))
        self.assertEqual(commands[4]["params"]["b"], "T80:1")
        self.assertEqual(commands[4]["params"]["name"], "tool-holder T80")

    def test_cutter_length_fallbacks_and_no_diameter(self) -> None:
        commands = tool_build_commands(80, self.tool(free_length=0), self.HOLDER, "spindle:1")
        self.assertEqual(commands[2]["params"]["height"], "19")
        with self.assertRaises(ValueError):
            tool_build_commands(80, self.tool(diameter=0), self.HOLDER, "spindle:1")


class HomeMovesTests(unittest.TestCase):
    def test_z_up_first_then_xy(self) -> None:
        moves = home_moves((10, -5, 0), (0, 0, 50), 5000)
        self.assertEqual(
            [(m.start, m.end) for m in moves],
            [((10, -5, 0), (10, -5, 50)), ((10, -5, 50), (0, 0, 50))],
        )

    def test_xy_first_when_home_is_lower(self) -> None:
        moves = home_moves((10, -5, 40), (0, 0, 20), 5000)
        self.assertEqual([m.end for m in moves], [(0, 0, 40), (0, 0, 20)])

    def test_already_home_or_one_step(self) -> None:
        self.assertEqual(home_moves((0, 0, 50), (0, 0, 50), 5000), [])
        self.assertEqual(len(home_moves((3, 3, 50), (0, 0, 50), 5000)), 1)


class FindToolsTests(unittest.TestCase):
    def test_tool_bodies_and_visibility(self) -> None:
        design = {"bodies": [
            {"name": "spindle", "visible": True},
            {"name": "T120", "visible": True},
            {"name": "T60", "visible": False},
            {"name": "T60b", "visible": True},
        ]}
        self.assertEqual(find_tools(design), ({120: "T120", 60: "T60"}, [120]))


if __name__ == "__main__":
    unittest.main()
