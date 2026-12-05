# Virtual CNC

A MASSO G3 style control screen (Python, Tkinter) that drives the slider joints of
a SolidCraft machine model: jog, run NC programs, tool change, probing.

## Folders

```
src/virtual_cnc/     the Python package (cnc_control.py = GUI, nc_interpreter.py,
                     cnc_settings.py, tool_table.py, app_paths.py, joint_control.py)
tests/               unit tests (+ default.nc as test data)
app_virtual_cnc/     the app folder: exactly what a release contains, minus the exe
  cnc_settings.ini, optimill_f20_cpl.sc, start_solidcraft.bat,
  nc_programms/      NC programs (subfolders too)
  nc_tools/          tool files of the tools in the model (*.tol, *.txt)
machine_cad/         CAD sources, never shipped (BF20 obj/FCStd, spindle, and
  cnc_cpl/           the small test machine: cnc_cpl.sc with its linked part files)
packaging/           CNC_Control.spec, build_release.ps1, cnc_settings.default.ini
releases/            built releases (CNC_Control_<version>\ and .zip)
build/               PyInstaller work files
OLD/                 archive
```

## Development

Create the virtual environment once and install the package in editable mode
(standard library only, no other dependencies):

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Start the GUI and run the tests:

```powershell
.\.venv\Scripts\python.exe -m virtual_cnc
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

During development the app uses the files in `app_virtual_cnc\` (it looks for that
folder above the code). Probing and the ZERO buttons write into
`app_virtual_cnc\cnc_settings.ini`; releases get `packaging\cnc_settings.default.ini`
instead, so your test offsets are not shipped. Change defaults for users there.

SolidCraft must be installed at `C:\Program Files\SolidCraft\solidcraft.exe`
(set in `start_solidcraft.bat`).

## Release

1. Raise `__version__` and `RELEASE_DATE` in `src\virtual_cnc\__init__.py`
   (shown in the window title and on the Setup page).
2. Add the changes under a new version heading in `CHANGELOG.md` (it is copied into
   the release).
3. Build:

   ```powershell
   powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1
   ```

   It runs the tests, builds `CNC_Control.exe`, copies `app_virtual_cnc\` to
   `releases\CNC_Control_<version>\` with the exe and the default settings, and zips
   it. `-NoZip` skips the zip, `-Force` replaces an existing release folder.

The exe uses its own folder (it lies next to `nc_programms\`). SolidCraft must be
installed on the target PC.

## Virtual CNC control

`cnc_control.py` connects to a SolidCraft already running in remote mode (or
starts one if none answers), jogs the X, Y and Z axes, and runs an NC program block
by block, driving the `x-axis`, `y-axis` and `z-axis` slider joints in real time at
the programmed feed rate.

**App folder:** `cnc_settings.ini`, the SolidCraft model, `start_solidcraft.bat`,
the NC programs in `nc_programms\` (subfolders too; listed on the Program page, and
the folder the open and save dialogs start in) and the tool files in `nc_tools\`
(`*.tol`, `*.txt`; not subfolders).

`joint_control.py` is the first single-axis test app (X only, small test machine);
it is no longer used by the GUI except for its control-channel client.

The interpreter (`nc_interpreter.py`) follows RS-274/NGC G-code for X, Y and Z
(a block with several axes moves in a straight line at the path feed):
G0 (rapid), G1 with F in units per minute, G2/G3 arcs (I/J centre offsets,
full circles when the end point equals the start; XY plane; a Z word makes
a helix and P sets the number of turns), G38.2/G38.3 (probe), G4 P (seconds),
G20/G21, G90/G91, M2/M30, comments, `%` and `/` block delete. The whole program
is checked first: errors and moves outside the travel stop it before it starts.

The screen is laid out like a MASSO G3 control: F1 SETUP (connect, settings),
F2 PROGRAM & MDI (2D toolpath view, DRO, feed/tool, spindle and machine boxes,
active G codes, G-code list with feed override 20-150 %, Cycle Start / Feedhold /
Rewind / Single Block / Jump to Line / Go to Work Origin / MDI), F3 JOG & PROBING (same
screen with the jog panel: Step mode 1/0.5/0.1/0.01 mm or Continuous mode while a button
is held, jog feed 1-100 % of G00, X/Y/Z +/- buttons, HOME held 3 s, probe lamp and
probing cycles), F4 TOOLS & OFFSETS (tool table from `tools\` and the CAD
model; load a tool), F5 (not simulated) and F6 LOAD FILE (file list and editor).
Two screen layouts, switched on F1 SETUP (saved as `[screen] orientation` in
`cnc_settings.ini`):
- **side** (default): a fixed 600 x 784 px panel (750 x 980 screen pixels at 125 %)
  in the top left corner of the screen, so the SolidCraft window fits beside it. Made for 1920 x 1080 at 125 %
  scaling (Tk works in 1536 x 864 there): the DRO over the full width, below it the
  toolpath view left and feed, spindle / machine, note and the program or jog panel
  right; fonts at 85 %, short tab names, F4 shows the essential tool columns, F6 the
  file list above the editor.
  An old `portrait` value reads as side.
- **landscape**: a fixed 1024 x 768 px window like the MASSO G3, also in the top left
  corner.

The window cannot be resized; the sizes are constants at the top of `cnc_control.py`.

Both keep the MASSO arrangement: status buttons and DRO at the top, the toolpath
view left, the G code (or jog panel) with its buttons right.
Axis Zero: the X/Y/Z ZERO buttons beside the DRO make the current position the work zero
(G54); clicking a DRO value sets the work position to a typed value. The DRO shows work
coordinates, the MACHINE box machine coordinates; programs and MDI run in work
coordinates. The offset is saved in `[work_offset]` of `cnc_settings.ini`.
Keys: F1-F6, Ctrl+S Cycle Start (Save while typing in the editor), Esc Feedhold,
Ctrl+R Rewind, Ctrl+M MDI.

The NC program is edited on F6 (New, Save, Save As); Cycle Start uses
the editor's current text. **Home** moves to the home position at rapid speed: Z up first, then X/Y
(or X/Y first when the Z home is lower).

**Machine axes (MASSO style):** the column stands behind the table, the spindle arm
points to the front, the operator stands in front (−Y). X runs left/right along the
table, Y towards/away from the operator, Z up/down. The table moves under a fixed
spindle, so the joints are set up for the *tool's* motion relative to the work:
X+ moves the tool right (the table goes left), Y+ moves the tool away from the operator
(the table comes forward), Z+ lifts the spindle. Machine zero is the home position;
the joint values in the model are the machine coordinates (BF20: X 0..480, Y 0..175,
Z −280..0, Z0 at the top). Programs run in work coordinates (G54, set with the ZERO
buttons or the probing cycles); the default work zero is the top centre of the work
piece (100 × 90 × 80 mm) with T120, machine X239.2 Y101.062 Z−230.216.

**Machine model:** `[machine] model` in `cnc_settings.ini` names the SolidCraft
design in the app folder: `optimill_f20_cpl.sc` (Optimill BF20). The small test
machine `machine_cad\cnc_cpl\cnc_cpl.sc` (X 0..100, Y 0..80, Z −100..0, G54
X48 Y24.877 Z−36) can be used by copying it with its linked part files into the app
folder. The GUI reads the travel from the slider limits of the `x-axis`, `y-axis`
and `z-axis` joints when it connects (Setup page, "Travel"). While the machine is
idle the GUI reads the joints back five times a second, so the DRO follows axes you
drag with the mouse in SolidCraft. Restart the GUI after changing the model; close
SolidCraft first if it already has the other design open.

`cnc_settings.ini` holds the G00 rapid feed (5000 mm/min), the G01 default
feed used until a program sets F (250 mm/min), the home position (machine
X, Y and Z in mm; default 0, 0, 0), the screen orientation and the G54 work offset.
It is read when the GUI starts.

**Tool change:** tools are bodies named `T<number>` in the model (now `T120`,
Ø12 × 72 mm with 30 mm stick-out, and `T60`, Ø6 × 57 mm with 25 mm stick-out, sizes
from `nc_tools\`), each fixed rigidly to the spindle. `T60 M6` first rapids Z up to
the home Z (the tool change height), then shows `T60` and hides every other tool;
`T0 M6` empties the spindle. A T number that has no body in the model stops the
program before it starts. There is no tool length compensation yet: Z is the
spindle position, so a shorter tool's tip is higher. `tool_change.nc` is a test
program (square with T120, circle with T60, back to T120).

**New tool in CAD:** on F4, a tool that has a file in `nc_tools\` but no body yet
(not yellow) can be built with **Create selected tool in CAD**. Z first goes to 0 (the
pose the tools were built in); then the GUI copies the holder (Ø32 × 45 mm) and the
spindle position from an existing tool's "T<n> holder" feature and adds a component
`T<n>`: the holder and a cutter cylinder (Ø = FluteDiameter, length = FreeLength,
else CuttingLength) as one body, a rigid joint "tool-holder T<n>" to the spindle,
hidden. It is one step in SolidCraft (all or nothing). Save the model in SolidCraft
to keep the new tool.

**Probing:** `T99` in the model is a 3D touch probe (ball Ø4 mm on a Ø3 stylus,
tip 30 mm below the spindle like T120, data in `nc_tools\T99 (3D-Taster 4,00 mm).tol`).
The design has a contact set `probe` (T99 and the work piece). The GUI switches the
design's contact sets on while T99 is in the spindle and off for every other tool, so
a joint drive stops where the ball touches the work piece. SolidCraft reports the
touch (`stopped_by_contact`) and the position where the joint stopped: that is the
probe signal.
- Jogging (F3) with T99 stops at the touch, the probe icon lights green and the status
  line shows the position; jog back off the surface to clear it.
- Click the probe icon on F3 for the probing cycles: Z- top surface, X+/X-/Y+/Y- edge
  and centre of a boss. Jog the probe close to the surface first (for an edge: below
  the top; for a boss: above its middle). Each touch is fast (300 mm/min), then backs
  off 1 mm and touches again slowly (30 mm/min); the result (with the ball radius for
  edges) becomes the work zero G54 of that axis. Search distance, boss size and edge
  depth are set in the dialog. In the simulation a touch is found within about 0.01 mm.
- `G38.2` / `G38.3` in programs and MDI: straight probe move at F towards X/Y/Z,
  stopping at the touch (G38.2 aborts the program when nothing is touched). The rest
  of the program continues from where the probe stopped. They need T99 in the spindle.
  At the end of the run the status line and the probing dialog show what was probed
  (work coordinates): the top, and for touches from both sides of X or Y the centre
  (also in machine coordinates) and the width; G54 is not changed (there are no
  variables or G10). `probe_test.nc` probes the top and left edge, `probing_center.nc`
  the top and the X and Y centre of the 100 × 90 × 80 mm work piece.
- With T99 in the spindle, any other move that touches the work piece stops the program
  as a collision.

`tests\default.nc` is a sample helix like a thread around the current position:
radius 10 mm, 4 clockwise turns, 2 mm down per turn (8 mm), F800; then back to
the centre and up to the starting height (incremental G91 program).

When no SolidCraft is running, **Start / Connect** runs `start_solidcraft.bat`
(next to the program) with the control port as its argument. The SolidCraft path
is set in that batch file, so it can be adapted per PC without rebuilding.

**Link to SolidCraft:** checked every 2 s; the top bar shows OFFLINE, STARTING n s,
LOADING n s (SolidCraft answers but the model is not loaded yet), ON :port or
NO ANSWER n s (SolidCraft busy). Without a connection the GUI looks for a running
SolidCraft and connects to it by itself; when SolidCraft is closed or restarted it
goes OFFLINE and connects again when SolidCraft is back. Waits are long for slow
PCs: 3 min for the control channel, 5 min for the model, 10 s per request
(constants at the top of `cnc_control.py`).

**Log:** `cnc_control.log` in the app folder records the start (version, Windows
version, screen), each connection step with its time, link changes and errors
(500 kB, one older file kept as `cnc_control.log.1`). It is not part of a release.
Ask for it when the GUI does not work on another PC.
