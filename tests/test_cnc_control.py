import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from virtual_cnc.cnc_control import (
    CncControlApp,
    candidate_ports,
    find_running_solidcraft,
    find_occurrences,
    find_tool_setter,
    find_tools,
    tool_length_from_touch,
    HolderGeometry,
    find_slider_index,
    home_moves,
    list_nc_programs,
    probe_summary,
    probe_touch_axis,
    read_axis_positions,
    read_holder_geometry,
    tool_build_commands,
    linked_tool_commands,
    read_design_document,
    row_major,
    tool_design_document,
    write_tool_design,
    read_joint_limits,
    run_start_script,
)
from virtual_cnc.cnc_settings import CncSettings
from virtual_cnc.joint_control import PORT_RANGE
from virtual_cnc.nc_interpreter import Move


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
        self.assertEqual(read_axis_positions(inspection, index), (214.2, 96.0617, -250.5, 0.0, 0.0))
        inspection["joints"].append({"name": "a-axis", "values": [{"value": -50.0}]})
        inspection["joints"].append({"name": "b-axis", "values": [{"value": 120.0}]})
        self.assertEqual(read_axis_positions(inspection, dict(index, A=0, B=0)),
                         (214.2, 96.0617, -250.5, -50.0, 120.0))
        inspection["joints"] = inspection["joints"][:3]
        self.assertIsNone(read_axis_positions(inspection, index))

    def test_revolute_angle_index(self) -> None:
        inspection = {"joints": [{"name": "a-axis", "type": "revolute", "values": [
            {"name": "angle", "unit": "deg", "value": 0.0, "limits": [-120.0, 120.0]}]}]}
        self.assertEqual(find_slider_index(inspection, "a-axis", rotary=True), 0)
        with self.assertRaises(RuntimeError):
            find_slider_index(inspection, "a-axis")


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


class ToolFileTests(unittest.TestCase):
    """Tools as files of their own (nc_tools/T<n>.sc), origin at the gauge line."""
    tool = CreateToolTests.tool

    def test_design_holder_from_the_template_cutter_from_the_tool_file(self) -> None:
        template = {"format": "solidcraft/77", "features": [
            {"name": "T60 holder", "type": "cylinder", "radius": "20 mm", "height": "50"}]}
        document = tool_design_document(80, self.tool(), template)
        holder, cutter = document["features"]
        self.assertEqual((document["name"], document["format"]), ("T80", "solidcraft/77"))
        self.assertEqual((holder["radius"], holder["height"], holder["base"], holder["body_names"]),
                         ("20 mm", "50", [0.0, 0.0, -50.0], ["T80"]))
        self.assertEqual((cutter["radius"], cutter["height"], cutter["base"], cutter["participants"]),
                         ("4 mm", "30", [0.0, 0.0, -80.0], ["T80"]))
        default = tool_design_document(80, self.tool(), None)["features"][0]
        self.assertEqual((default["radius"], default["height"]), ("16 mm", "45"))
        with self.assertRaises(ValueError):
            tool_design_document(80, self.tool(diameter=0))

    def test_written_file_reads_back(self) -> None:
        path = Path(tempfile.mkdtemp()) / "T80.sc"
        document = tool_design_document(80, self.tool())
        write_tool_design(path, document)
        self.assertEqual(read_design_document(path), document)
        self.assertIsNone(read_design_document(path.with_name("missing.sc")))

    def test_link_at_the_gauge_pose_of_another_tool(self) -> None:
        listed = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0],
                  [-0.2, 137.05, 315.48, 1.0]]
        gauge = row_major(listed)
        self.assertEqual(gauge, [1.0, 0.0, 0.0, -0.2, 0.0, 1.0, 0.0, 137.05, 0.0, 0.0, 1.0, 315.48,
                                 0.0, 0.0, 0.0, 1.0])
        commands = linked_tool_commands(80, Path("C:/w/nc_tools/T80.sc"), gauge, "spindle_light:1")
        insert, joint = commands[1]["params"], commands[2]["params"]
        self.assertEqual((insert["name"], insert["to_matrix"]), ("T80", gauge))
        self.assertEqual((joint["a"], joint["b"], joint["name"]),
                         ("spindle_light:1", "T80:1", "tool-holder T80"))
        self.assertEqual(joint["at"]["frame"], {"origin": [-0.2, 137.05, 315.48],
                                                "x": [1.0, 0.0, 0.0], "z": [0.0, 0.0, 1.0]})
        with self.assertRaises(ValueError):
            row_major([[1, 0, 0]])

    def test_shipped_tool_files_match_their_tool_data(self) -> None:
        tools = Path(__file__).resolve().parents[1] / "app_virtual_cnc" / "nc_tools"
        for number in (1, 2, 3, 4, 5):
            document = read_design_document(tools / f"T{number}.sc")
            self.assertIsNotNone(document, number)
            self.assertEqual(document["features"][0]["name"], f"T{number} holder")
            self.assertEqual(document["features"][0]["base"], [0.0, 0.0, -45.0])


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

    def test_rotary_axes_turn_at_the_top(self) -> None:
        moves = home_moves((10, -5, 0, -50, 120), (0, 0, 50, 0, 0), 5000)
        self.assertEqual([m.end for m in moves],
                         [(10, -5, 50, -50, 120), (10, -5, 50, 0, 0), (0, 0, 50, 0, 0)])
        # A home without A/B keeps them
        self.assertEqual([m.end for m in home_moves((10, -5, 0, -50, 0), (0, 0, 50), 5000)],
                         [(10, -5, 50, -50, 0), (0, 0, 50, -50, 0)])

    def test_already_home_or_one_step(self) -> None:
        self.assertEqual(home_moves((0, 0, 50), (0, 0, 50), 5000), [])
        self.assertEqual(len(home_moves((3, 3, 50), (0, 0, 50), 5000)), 1)


class FindToolsTests(unittest.TestCase):
    def test_tool_bodies_and_visibility(self) -> None:
        design = {"bodies": [
            {"name": "spindle", "visible": True},
            {"name": "T2", "visible": True},
            {"name": "T3", "visible": False},
            {"name": "T3b", "visible": True},
            {"name": "T120", "visible": True},  # outside the MASSO range T1 .. T100
        ]}
        self.assertEqual(find_tools(design), ({2: "T2", 3: "T3"}, [2]))


if __name__ == "__main__":
    unittest.main()

class ToolSetterTests(unittest.TestCase):
    INSPECTION = {"joints": [
        {"name": "tool-holder T2",
         "a": {"component_name": "spindle_light", "occurrence_name": "spindle_light:1"},
         "b": {"component_name": "T2", "occurrence_name": "T2:1"}},
        {"name": "tool-setter-mount",
         "a": {"component_name": "tool_setter", "occurrence_name": "tool_setter:1"},
         "b": {"component_name": "x_sled_light", "occurrence_name": "x_sled_light:1"}},
        {"name": "broken", "a": None},
    ]}

    def test_occurrences_and_the_tool_setter(self) -> None:
        occurrences = find_occurrences(self.INSPECTION)
        self.assertEqual(occurrences["T2"], "T2:1")
        self.assertEqual(find_tool_setter(occurrences), "tool_setter:1")
        self.assertIsNone(find_tool_setter({"T2": "T2:1"}))
        self.assertEqual(find_occurrences(None), {})

    def test_tool_length(self) -> None:
        # the T1 probe of the BF20 model (75 mm, nose to tip) touches at Z-247.2086
        self.assertEqual(tool_length_from_touch(-247.2086, -322.2086), 75.0)


class ToolpathViewTests(unittest.TestCase):
    def test_tiny_canvas_draws_without_endless_redraw(self) -> None:
        # A canvas not laid out yet (hidden page, withdrawn window) is 1 px wide: the
        # view must still fit the tool in, not redraw itself for ever.
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        root.withdraw()
        try:
            view = object.__new__(CncControlApp)
            view.view = tk.Canvas(root)
            view.preview_steps = [Move(1, (0, 0, 0, 0, 0), (300, 0, 0, 0, 0), 300, False)]
            view.trail = []
            view.tool_data = {}
            view.current_tool = 0
            view.running = False
            view._work = lambda position=None: (-50.0, 5.0, 0.0, 0.0, 0.0)  # wide, flat view
            view._work_limits = lambda: ((-350, 130), (-75, 100), (-280, 0))
            view.work_offsets = [(0.0,) * 5]
            view.active_offset = 0
            view.temporary_offset = (0.0,) * 5
            view.settings = CncSettings()
            view._draw_view()
            self.assertGreater(view.transform[0], 0)
            x, y = view._to_canvas(-50.0, 5.0)
            self.assertTrue(0 <= x <= view.transform[3] and 0 <= y <= view.transform[4])
        finally:
            root.destroy()

class FileListTests(unittest.TestCase):
    def test_f6_reads_the_program_folder_again(self) -> None:
        import tkinter as tk
        from virtual_cnc import cnc_control
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        root.withdraw()
        folder = Path(tempfile.mkdtemp())
        (folder / "a.nc").write_text("G0 X0", encoding="utf-8")
        (folder / "b.nc").write_text("G0 X0", encoding="utf-8")
        try:
            with mock.patch.object(cnc_control, "PROGRAMS_DIR", folder):
                app = object.__new__(CncControlApp)
                app.file_list = tk.Listbox(root)
                app.pages = {"F6": tk.Frame(root)}
                app.tab_buttons = {}
                app._refresh_file_list()
                self.assertEqual(app.file_list.get(0, tk.END), ("a.nc", "b.nc"))
                app.file_list.selection_set(1)  # b.nc
                # changed in Explorer while another page was shown
                (folder / "a.nc").unlink()
                (folder / "0_new.nc").write_text("G0 X0", encoding="utf-8")
                (folder / "sub").mkdir()
                (folder / "sub" / "c.nc").write_text("G0 X0", encoding="utf-8")
                app.show_page("F6")
                self.assertEqual(app.file_list.get(0, tk.END), ("0_new.nc", "b.nc", "sub/c.nc"))
                self.assertEqual(app.file_list.curselection(), (1,))  # still b.nc
        finally:
            root.destroy()

class FeedholdReturnTests(unittest.TestCase):
    def make(self, dragged):
        import threading as th
        from types import SimpleNamespace
        app = object.__new__(CncControlApp)
        app.position = (100.0, 50.0, -120.0, -50.0, 0.0)
        app.settings = SimpleNamespace(rapid_feed=5000)
        app.stop_event = th.Event()
        app._ui = lambda *args, **kwargs: None
        app.status = SimpleNamespace(set=lambda text: None)
        app._show_position = lambda position: None
        app._model_position_now = lambda: dragged
        app.moves = []

        def execute(move, offset):
            app.moves.append(move)
            app.position = move.end

        app._execute_move = execute
        return app

    def test_not_moved_goes_straight_on(self) -> None:
        app = self.make((100.0, 50.0, -120.0, -50.0, 0.0))
        app._return_to_hold_position((100.0, 50.0, -120.0, -50.0, 0.0))
        self.assertEqual(app.moves, [])

    def test_dragged_down_comes_back_z_last(self) -> None:
        # dragged 25 mm down and 10 mm right in CAD: X/Y back at the low Z would
        # cross the part, so Z goes up first (as Home), then X/Y
        app = self.make((110.0, 50.0, -145.0, -50.0, 0.0))
        held = (100.0, 50.0, -120.0, -50.0, 0.0)
        app._return_to_hold_position(held)
        self.assertEqual([m.end for m in app.moves],
                         [(110.0, 50.0, -120.0, -50.0, 0.0), held])
        self.assertTrue(all(m.rapid for m in app.moves))
        self.assertEqual(app.position, held)

    def test_dragged_up_comes_back_z_down_last(self) -> None:
        app = self.make((90.0, 60.0, -100.0, -40.0, 10.0))
        held = (100.0, 50.0, -120.0, -50.0, 0.0)
        app._return_to_hold_position(held)
        self.assertEqual([m.end for m in app.moves],
                         [(90.0, 60.0, -100.0, -50.0, 0.0), (100.0, 50.0, -100.0, -50.0, 0.0), held])

class RestartCommandTests(unittest.TestCase):
    def test_release_exe_gets_its_own_temporary_folder(self) -> None:
        import sys
        from virtual_cnc.cnc_control import restart_command
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", r"C:\cnc\CNC_Control.exe"), \
                mock.patch.object(sys, "argv", [r"C:\cnc\CNC_Control.exe", "--data", "x"]):
            command, env = restart_command()
        self.assertEqual(command, [r"C:\cnc\CNC_Control.exe", "--data", "x"])
        self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_python_start(self) -> None:
        import sys
        from virtual_cnc.cnc_control import restart_command
        with mock.patch.object(sys, "argv", ["x"]):
            command, env = restart_command()
        self.assertEqual(command[1:], ["-m", "virtual_cnc"])
        self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", env)


class SolidCraftProcessTests(unittest.TestCase):
    def test_process_names_lists_this_python(self) -> None:
        import sys
        from virtual_cnc.cnc_control import process_names
        names = [name.lower() for name in process_names()]
        self.assertIn(Path(sys.executable).name.lower(), names)

    def test_solidcraft_running_by_name(self) -> None:
        from virtual_cnc import cnc_control
        with mock.patch.object(cnc_control, "process_names", return_value=["System", "SolidCraft.exe"]):
            self.assertTrue(cnc_control.solidcraft_running())
        with mock.patch.object(cnc_control, "process_names", return_value=["System"]):
            self.assertFalse(cnc_control.solidcraft_running())
        with mock.patch.object(cnc_control, "process_names", side_effect=OSError(5, "denied")):
            self.assertFalse(cnc_control.solidcraft_running())


class WaitForControlChannelTests(unittest.TestCase):
    def test_takes_a_solidcraft_started_another_way(self) -> None:
        from virtual_cnc import cnc_control
        app = CncControlApp.__new__(CncControlApp)
        app._ui = lambda *a, **k: None
        other = mock.Mock(port=27878)
        with mock.patch.object(cnc_control, "OTHER_SOLIDCRAFT_LOOK_S", 0.0), \
                mock.patch.object(cnc_control, "read_control_token", side_effect=RuntimeError("none")), \
                mock.patch.object(cnc_control, "find_running_solidcraft", return_value=other):
            self.assertIs(app._wait_for_control_channel(27879), other)


class SolidCraftExeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.exe = self.folder / "SolidCraft" / "solidcraft.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"MZ")
        self.config = self.folder / "cnc_control.ini"
        self.script = self.folder / "start_solidcraft.bat"

    def find(self):
        from virtual_cnc import cnc_control
        with mock.patch.object(cnc_control, "SOLIDCRAFT_INSTALL_DIRS", (str(self.folder / "nowhere"),)):
            return cnc_control.find_solidcraft_exe(self.config, self.script)

    def test_from_the_settings(self) -> None:
        self.config.write_text(f"[machine]\ntype = 3axis\n[solidcraft]\nexe = \"{self.exe}\"\n",
                               encoding="utf-8")
        self.assertEqual(self.find(), (self.exe, "[solidcraft] exe in cnc_control.ini"))

    def test_from_the_start_script(self) -> None:
        self.script.write_text(f'@echo off\r\nset "SOLIDCRAFT_EXE={self.exe}"\r\n', encoding="utf-8")
        self.assertEqual(self.find(), (self.exe, "SOLIDCRAFT_EXE in start_solidcraft.bat"))

    def test_from_an_install_folder(self) -> None:
        from virtual_cnc import cnc_control
        with mock.patch.object(cnc_control, "SOLIDCRAFT_INSTALL_DIRS", (str(self.exe.parent),)):
            self.assertEqual(cnc_control.find_solidcraft_exe(self.config, self.script),
                             (self.exe, "install folder"))

    def test_not_found_names_the_places(self) -> None:
        self.script.write_text('set "SOLIDCRAFT_EXE=X:\\nowhere\\solidcraft.exe"\r\n',
                               encoding="utf-8")
        exe, looked = self.find()
        self.assertIsNone(exe)
        self.assertIn("X:\\nowhere\\solidcraft.exe", looked)

    def test_start_passes_port_without_the_model_and_the_exe_variables(self) -> None:
        from virtual_cnc import cnc_control
        model = self.folder / "optimill_f20_cpl.sc"
        with mock.patch.object(cnc_control.subprocess, "Popen") as popen, \
                mock.patch.dict(os.environ, {"TCL_LIBRARY": "x", "_PYI_ARCHIVE_FILE": "y"}):
            cnc_control.start_solidcraft(self.exe, 27885, model)
        args, kwargs = popen.call_args
        # no model on the command line: SolidCraft would ask about the linked tools;
        # the control opens it through the control channel
        self.assertEqual(args[0], [str(self.exe), "--control", "27885"])
        self.assertEqual(kwargs["cwd"], str(self.folder))
        self.assertNotIn("TCL_LIBRARY", kwargs["env"])
        self.assertNotIn("_PYI_ARCHIVE_FILE", kwargs["env"])
        self.assertIn("PATH", {key.upper() for key in kwargs["env"]})

    def test_start_failure_is_reported(self) -> None:
        from virtual_cnc import cnc_control
        with self.assertRaises(RuntimeError):
            cnc_control.start_solidcraft(self.folder / "missing.exe", 27885, self.folder / "m.sc")
