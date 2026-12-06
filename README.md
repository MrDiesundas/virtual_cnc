# Virtual CNC

A MASSO G3 style control screen (Python, Tkinter) that drives the slider joints of
a SolidCraft machine model: jog, run NC programs, tool change, probing.

![screenshot](docs/virutal_cnc_screenshot.png "Screenshot")

## Folders

```
src/virtual_cnc/     the Python package (cnc_control.py = GUI, nc_interpreter.py,
                     cnc_settings.py, tool_table.py, app_paths.py, joint_control.py)
tests/               unit tests (+ default.nc as test data)
app_virtual_cnc/     the defaults: exactly what a release ships in defaults\ (edit
  start_solidcraft.bat                              defaults for users here)
  nc_machines/       one subfolder per machine: models, part files, settings
    optimill_bf20/   Optimill BF20: cnc_settings_3axis.ini, cnc_settings_5axis.ini,
                     _optimill_bf20_3axis_cpl.sc, _optimill_bf20_5axis_cpl.sc, ...
  nc_programms/      NC programs (subfolders too)
  nc_tools/          tool data (*.tol, *.txt) and tool models (T<n>.sc), for all machines
dev_install/         not in git: a Python start uses it like an unzipped release
  defaults/          refreshed from app_virtual_cnc at every start
machine_cad/         CAD sources, never shipped (BF20 obj/FCStd, spindle, and
  cnc_cpl/           the small test machine: cnc_cpl.sc with its linked part files)
packaging/           CNC_Control.spec, build_release.ps1, copy_defaults.ps1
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

A Python start behaves like the released exe. The app folder is `dev_install\` in
the project (not in git). At every start its `defaults\` is refreshed from
`app_virtual_cnc\` (new and changed files copied, removed ones removed), as if a new
release had been unzipped over it. Then the same rules as in a release bring the
defaults into the work folder, which for Python starts is
`%USERPROFILE%\VirtualCNC_dev` (a release uses `%USERPROFILE%\VirtualCNC`, so tests
never touch an installed release's files). So:

- `app_virtual_cnc\` holds only defaults: change what users get there (settings,
  programs, tools, models). Never work in it; SolidCraft should open the models
  from the work folder.
- Your test settings (G54 from probing and ZERO) are in the work folder and are
  never shipped.
- The machine models are edited in place, in `app_virtual_cnc\nc_machines\optimill_bf20\`
  (`_optimill_bf20_3axis_cpl.sc`, `_optimill_bf20_5axis_cpl.sc`, the `*_light.sc` part
  files and `work_piece_2.step`); the tools they link are `app_virtual_cnc\nc_tools\T<n>.sc`
  (`../../nc_tools/T<n>.sc` from the model).

The control starts `solidcraft.exe` itself. It takes the path from
`[solidcraft] exe = ...` in `cnc_control.ini` (work folder), else from
`SOLIDCRAFT_EXE` in `start_solidcraft.bat`, else from the install folders
`%ProgramFiles%\SolidCraft`, `%ProgramFiles(x86)%\SolidCraft` and
`%LOCALAPPDATA%\Programs\SolidCraft`. F1 SETUP shows which one it uses.

## Release

1. Raise `__version__` and `RELEASE_DATE` in `src\virtual_cnc\__init__.py`
   (shown in the window title and on the Setup page).
2. Add the changes under a new version heading in `CHANGELOG.md` (it is copied into
   the release).
3. Build:

   ```powershell
   powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1
   ```

   It runs the tests, builds `CNC_Control.exe`, puts the files of `app_virtual_cnc\`
   with the default settings into `releases\CNC_Control_<version>\defaults\` (see
   `packaging\copy_defaults.ps1`), adds the exe and `CHANGELOG.md`, and zips it.
   `-NoZip` skips the zip, `-Force` replaces an existing release folder.

The exe uses its own folder as the app folder. SolidCraft must be installed on the
target PC.

## App folder, work folder, machine

- **App folder**: where the exe lies (development: `dev_install\`). It holds only
  what a release brings: the exe, `CHANGELOG.md` and `defaults\`. An update may
  replace it as a whole.
- **Work folder**, fixed: `%USERPROFILE%\VirtualCNC` (`C:\Users\<name>\VirtualCNC`;
  Python starts: `VirtualCNC_dev`). The user's files: `nc_machines\` (per machine its
  models and settings files), `start_solidcraft.bat`, `nc_programms\`, `nc_tools\`,
  `cnc_control.log`, `defaults_installed.json`, `backup\` and `cnc_control.ini` (the
  F1 choices: `[machine] name` and `config`, e.g. `optimill_bf20` and `3axis`, and
  `[screen] orientation`; 1.6.1 and before had only `[machine] type`, which is read
  as the configuration of `optimill_bf20`). Visible in Explorer,
  writable without admin rights, per Windows user, not synced by OneDrive. F1 SETUP
  shows it; **Open** shows it in Windows Explorer.
- **First start** (the work folder does not exist): it is created, the files a
  release up to 1.5.0 kept next to the exe (`cnc_settings*.ini`, `*.sc`,
  `start_solidcraft.bat`, `nc_programms\`, `nc_tools\`) are copied into it (never
  moved, never overwriting), and then the defaults fill in the rest. An older
  `cnc_settings.ini` becomes `cnc_settings_3axis.ini`, so the user's G54 is kept.
- **Machines** (`nc_machines\<machine>\`): each machine has a folder with its models
  and one settings file per configuration, `cnc_settings_<config>.ini` (Optimill BF20:
  `cnc_settings_3axis.ini`, `cnc_settings_5axis.ini`), each with its own G54, home,
  feeds and `[machine] model` (relative to the settings file, e.g.
  `_optimill_bf20_3axis_cpl.sc`). F1 SETUP shows a button for every settings file it
  finds there ("optimill_bf20 / 3 axis", ...); a new machine is a new folder with a
  settings file and its model, no code change. Switching restarts the control.
  The settings of 1.6.1 and before (in the work folder itself) move into
  `nc_machines\optimill_bf20\` at the first start of 1.6.2: changed ones keep their
  G54 and get the light model (a model of your own keeps its file), unchanged ones go
  to `backup\` and the new defaults take their place. When it connects to a running SolidCraft, it shows the
  machine's model if it is open there (it compares the file path), else opens it in
  a new tab; a SolidCraft it starts opens that model.

## Defaults and upgrades

A release contains only `CNC_Control.exe`, `CHANGELOG.md` and `defaults\`. At every
start the app copies the files of `defaults\` (settings, start script, models, NC
programs, tool files) into the work folder, where the user works with them
(`src\virtual_cnc\user_files.py`):

| The user's file | What happens |
|---|---|
| missing, never copied | copied from `defaults\` |
| unchanged, and `defaults\` has a newer one | replaced by the newer default |
| changed by the user | kept; the status line says once that a newer default exists, F1 lists all files that differ from `defaults\` |
| deleted by the user | stays deleted |

**Restore defaults** (F1 SETUP): lists the files of the work folder that differ from
`defaults\` or are missing. Nothing is ticked; the user ticks files and must confirm
a warning (default answer No). Each chosen file's current version is moved to
`backup\<date_time>\` in the work folder, then the default is copied in, and the
control restarts. Restored files follow newer defaults again. A model that is open in
SolidCraft (its `.~<name>.lock` file exists) is not restored: close it there first.

**Reset all to defaults** (F1 SETUP): the same for every changed or missing default
file at once, after a warning that lists them (default answer No). The user's own
extra files (e.g. their NC programs) stay. A completely fresh start: close the
control, rename or delete the work folder, start again.

`defaults_installed.json` in the work folder records what was copied. To upgrade,
unzip the new release over the old folder (or into a new one): it only brings the
exe, the changelog, the manual (`CNC_Control_Manual_1.7.pdf`) and `defaults\`; the work folder is not touched. Files from a release before 1.6.0 (no `defaults\` yet) count as
changed by the user, so nothing is overwritten. Settings that a newer version adds
use their built-in default while the user's settings file lacks them.

Try it in Python without building a release:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\copy_defaults.ps1 -Target C:\Temp\cnc_test
.\.venv\Scripts\python.exe -m virtual_cnc --data C:\Temp\cnc_test
```

`--data <folder>` makes any folder the app folder and `<folder>\user` the work
folder (the exe takes it too); its `defaults\` is then left as it is, so you can
simulate an older or a newer release: change files in `C:\Temp\cnc_test\user` or
in `C:\Temp\cnc_test\defaults` and start again. To simulate an upgrade from 1.5.0,
put 1.5.0 files (`cnc_settings.ini`, `nc_programms\`, ...) into `C:\Temp\cnc_test`
and delete `user\`. Without `--data`, a Python start uses `dev_install\` and
`%USERPROFILE%\VirtualCNC_dev` (see Development).

## Virtual CNC control

`cnc_control.py` connects to a SolidCraft already running in remote mode (or
starts one if none answers), jogs the X, Y and Z axes, and runs an NC program block
by block, driving the `x-axis`, `y-axis` and `z-axis` slider joints in real time at
the programmed feed rate.

**Work folder:** the settings files, the SolidCraft models, `start_solidcraft.bat`,
the NC programs in `nc_programms\` (subfolders too; listed on the Program page, and
the folder the open and save dialogs start in) and the tool files in `nc_tools\`
(`*.tol`, `*.txt`; not subfolders).

`joint_control.py` is the first single-axis test app (X only, small test machine);
it is no longer used by the GUI except for its control-channel client.

The interpreter (`nc_interpreter.py`) follows RS-274/NGC G-code for X, Y and Z and
the rotary axes A and B (a block with several axes moves in a straight line at the
path feed): G0 (rapid), G1 with F in units per minute, G2/G3 arcs (I/J centre offsets,
full circles when the end point equals the start; XY plane; a Z word makes
a helix and P sets the number of turns), G38.2/G38.3 (probe), G4 P (seconds),
G54..G59 (work offsets), G10 L2 P0..P6 (set a work offset; P0 = the active one),
G20/G21, G90/G91, M2/M30, comments, `%` and `/` block delete.
A and B are in degrees: with X/Y/Z in the same block F is the speed along the X/Y/Z
path and A/B follow; a move of A/B alone runs at F (G0: the rapid feed) in degrees per
minute. They are not allowed in G2/G3 or G38 blocks. The whole program
is checked first: errors and moves outside the travel stop it before it starts.

The screen is laid out like a MASSO G3 control: F1 SETUP (connect, settings),
F2 PROGRAM & MDI (2D toolpath view, DRO, feed/tool, spindle and machine boxes,
active G codes, G-code list with feed override 20-150 %, Cycle Start / Feedhold /
Rewind / Single Block / Jump to Line / Go to Work Origin / Teach Position / MDI), F3 JOG & PROBING (same
screen with the jog panel: Step mode 1/0.5/0.1/0.01 mm or Continuous mode while a button
is held, jog feed 1-100 % of G00, X/Y/Z +/- buttons, HOME held 3 s, probe lamp and
probing cycles), F4 TOOLS & OFFSETS (above: the tool
table from `nc_tools\` and the CAD model, load or create a tool; below: the work offsets
G54..G59 with name, X Y Z (A B) and Home, double-click to edit, make one active or set
it to the current position), F5 (not simulated) and F6 LOAD FILE (file list and editor; New, Save, Save As..., Clear = unload the
program without saving).
Two screen layouts, switched on F1 SETUP (saved as `[screen] orientation` in
`cnc_control.ini`; an older settings file's value is used until then):
- **side** (default): a fixed 600 x 784 px panel (750 x 980 screen pixels at 125 %)
  in the top left corner of the screen, so the SolidCraft window fits beside it. Made for 1920 x 1080 at 125 %
  scaling (Tk works in 1536 x 864 there): the same arrangement as landscape in two
  equal columns, with a narrower DRO and status buttons; fonts at 85 %, short tab
  names, F4 shows the essential tool columns, F6 the file list above the editor.
  An old `portrait` value reads as side.
- **landscape**: a fixed 1024 x 768 px window like the MASSO G3, also in the top left
  corner.

The window cannot be resized; the sizes are constants at the top of `cnc_control.py`.

Both keep the MASSO arrangement: status buttons and DRO at the top, the toolpath
view left, the G code (or jog panel) with its buttons right.
**A and B axis:** F2 and F3 also show a 4th and 5th axis (A and B, degrees) like the
MASSO: readouts with ZERO above feed and tool, rows in the MACHINE box and A-/A+,
B-/B+ jog buttons (steps and jog feed in degrees). They drive the revolute joints
`a-axis` and `b-axis` of the 5-axis model (`_optimill_bf20_5axis_cpl.sc`); a model without
them is a 3-axis machine: A and B are dimmed and A/B words in a program are an error.
Their limits come from the joints (A ±120°, B endless). HOME turns A and B to 0;
Go to Work Origin leaves them. G54 has A and B too (`g54_a_deg`, `g54_b_deg`).
`nc_programms\5axis_drill_6_holes.nc` drills the 6 inclined holes of the 5-axis
work piece with T4 (3+2: A-50, B in 60° steps); it sets its own G54 with G10 L2 P1.
`nc_programms\5axis_wave_groove.nc` is simultaneous 5-axis: T5 (Ø4 ball end mill)
engraves a wavy groove into the R8 fillet on the flange's outer top edge, with a 15°
lead angle, so X, Y, Z, A and B move in every block. The control has no tool centre
point control: `cad\nc_generators\wave_groove_5axis.py` computes the machine
positions from the model's kinematics (G54 = the A/B pivot, A right-handed about +Y,
B about the part axis) and checks the depth error between blocks; run it again after
changing the groove or the model (it writes into `app_virtual_cnc\nc_programms\`).
Axis Zero: the X/Y/Z ZERO buttons beside the DRO make the current position the work zero
(G54); clicking a DRO value sets the work position to a typed value. The DRO shows work
coordinates, the MACHINE box machine coordinates; programs and MDI run in work
coordinates. The offset is saved in `[work_offset]` of the machine's settings file.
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
Z −280..0, Z0 at the top). Programs run in work coordinates of the active work offset
(G54..G59: selected in a program, MDI or the Probing window, shown in the top bar; set
with the ZERO buttons, the probing cycles or G10 L2); the default work zero is the top centre of the work
piece (100 × 90 × 80 mm) with T2, machine X239.2 Y101.062 Z−230.216.

**Machine model:** `[machine] model` in the settings file names the SolidCraft
design, relative to the settings file's folder: `_optimill_bf20_3axis_cpl.sc`
(Optimill BF20, 3 axis) or `_optimill_bf20_5axis_cpl.sc` (with the A/B trunnion
table, 5 axis) in `nc_machines\optimill_bf20\`. Both use the same light part files in
that folder (linked, rigid). Without a `model` line `_<machine>_<config>_cpl.sc` is
used. The small test machine `machine_cad\cnc_cpl\cnc_cpl.sc` (X 0..100, Y 0..80,
Z −100..0, G54 X48 Y24.877 Z−36) can be used as a machine of its own: copy it with
its linked part files into `nc_machines\cnc_cpl\` and add a `cnc_settings_3axis.ini`
with `model = cnc_cpl.sc`. The GUI reads the travel from the slider limits of the `x-axis`, `y-axis`
and `z-axis` joints when it connects (Setup page, "Travel"). While the machine is
idle or in Feedhold the GUI reads the joints back five times a second, so the DRO
follows axes you drag with the mouse in SolidCraft. After a drag in Feedhold, Cycle
Start first returns to where the program stopped (rapid, Z up first, as Home).
Restart the GUI after changing the model by hand.

Each settings file holds the G00 rapid feed (5000 mm/min), the G01 default
feed used until a program sets F (250 mm/min), the home position (machine
X, Y and Z in mm; default 0, 0, 0), the work offsets G54..G59 (`[work_offset]`
`g54_x_mm`..`g59_b_deg`, missing ones are 0) with the active one (`active = G54`), and
the model.
It is read when the GUI starts.

**Tool change:** tools are bodies named `T<number>` in the model, each fixed rigidly to
the spindle by a joint "tool-holder T<number>". Since 1.6.2 every tool is a file of its
own, `nc_tools\T<number>.sc` (T1 .. T5), linked into the machine models,
so all machines use the same tools. A tool file's origin is the gauge line (the spindle
nose) on the tool axis, Z up: the holder (Ø32 × 45 mm) from Z−45 to Z0, the cutter
below it. A machine model places each tool with its origin on the spindle nose. `T3 M6` first rapids Z up to
the home Z (the tool change height), then shows `T3` and hides every other tool;
`T0 M6` empties the spindle. A T number that has no body in the model stops the
program before it starts. There is no tool length compensation yet: Z is the
spindle position, so a shorter tool's tip is higher. `3axis_tool_change.nc` is a test
program (square with T2, circle with T3, back to T2).

**New tool in CAD:** on F4, a tool that has a file in `nc_tools\` but no body yet
(not yellow) can be added with **Create selected tool in CAD**. The GUI writes
`nc_tools\T<n>.sc` unless it exists: the holder of an existing tool file (Ø32 × 45 mm)
and a cutter cylinder (Ø = FluteDiameter, length = FreeLength, else CuttingLength) as
one body `T<n>`. It then links that file into the model where an existing tool sits,
with a rigid joint "tool-holder T<n>" to the spindle, hidden, as one step in SolidCraft
(all or nothing). Save the model in SolidCraft to keep the new tool; the tool file can
be linked into the other machines too. In an older model whose tools are built in it
(no tool files), Z first goes to 0 and the tool is built in the model as before.

**Teach Position (F2, and on F3 JOG: below Go to Work Origin in the side layout,
"Teach" under the probe icon in landscape):** writes the current work position (X Y Z, and A B on a 5-axis
machine; active work offset) into the program, so a program can be taught by moving
the machine in CAD (drag it or jog), Teach, moving, Teach...
- No program (empty editor): the first Teach creates one: `(Taught program)`,
  `G90 G21 G5x` (the active offset), `T<n> M6` (the tool in the spindle), the first
  `G01 X.. Y.. Z.. F<default feed>` and `M30`. Each further Teach adds a `G01` line
  after the current line (before `M30`).
- A program loaded from a file: click a line in the G-code view on F2 (or Jump to Line)
  to make it the current line; Teach replaces its X Y Z (A B) and keeps its other words
  and comments. A line without coordinates (e.g. `M3 S1000`) gets a new `G01` line
  after it.
- In Single Block mode Teach works in the pause between two blocks: the highlighted
  line (the one just run) gets the current position, e.g. after dragging the machine
  in CAD. Cycle Start then goes on from there with the next line (the rest of the
  program is compiled again from the taught position; the machine does not go back
  to where it paused).
- The program is not saved by Teach: save it on F6 (once saved, it counts as loaded
  from a file and Teach replaces the current line).

**Tool numbers:** T1 to T100 as on the MASSO (T0 = empty spindle); T1 is the probe.
Shipped: T1 3D probe Ø4, T2 12 mm end mill, T3 6 mm end mill, T4 9.5 mm drill,
T5 4 mm ball end mill, T6 50 mm face mill (tool file only, create it on F4). Tool files
or bodies with other numbers are left out. Before 1.7.0 they were T99, T120, T60, T95,
T40 and T5555: at the first start the unchanged old tool files of the work folder move to
`backup\<time>_old_tools\`.

**Probing:** `T1` in the model is a 3D touch probe (ball Ø4 mm on a Ø3 stylus,
tip 30 mm below the spindle like T2, data in `nc_tools\T1 (3D-Taster 4,00 mm).tol`).
The design has a contact set `probe` (T1 and the work piece). The GUI switches the
design's contact sets on while T1 is in the spindle and off for every other tool, so
a joint drive stops where the ball touches the work piece. SolidCraft reports the
touch (`stopped_by_contact`) and the position where the joint stopped: that is the
probe signal.
- Jogging (F3) with T1 stops at the touch, the probe icon lights green and the status
  line shows the position; jog back off the surface to clear it.
- Click the probe icon on F3 for the Probing window, laid out like the MASSO probing
  screen (logic in `src\virtual_cnc\probing.py`):
  - **Inside/Outside** switches between a pocket (probed from inside) and a part
    (probed from outside). The 3 × 3 grid shows it from above (X right, Y up); click a
    cell to start its cycle from where the probe is. Hover over a cell to see what it does
    and where to start:
    - the centre cell probes the top surface (Z down) and sets Z;
    - an edge cell probes one side and sets X or Y. Inside, the probe touches towards the
      pocket wall. Outside, it starts beside the part, below its top;
    - a corner cell probes two sides and sets X and Y. Outside, the probe touches the
      first side, goes round the corner clockwise by that corner's X and Y distances
      (the fields around the grid), then touches the second side.
  - The **circle** finds the centre of a bore (inside: -X, +X, -Y, +Y) or of a boss
    (outside, start above its middle: top, then both sides at Probe Depth, Boss Size
    is its estimated size).
  - Between touches the probe returns to its start at rapid. Each touch is fast
    (300 mm/min), backs off 1 mm and touches again at the **Probing Feedrate**. A touch
    looks up to 50 mm for the surface. Probe Diameter (default from the T1 tool file)
    adds the ball radius to edges.
  - The found surface gets the work coordinate in **X/Y/Z Position**:
    work offset = surface + Offset - Position. **Offset** is a correction, for example a
    touch plate's thickness. **G54 .. G59** choose the work offset the result goes to
    (as on MASSO, only that one is updated); the chosen one becomes the active offset.
  - **Save Settings** writes the values into `[probing]` of the machine's settings file.
    A cycle always uses the values in the window.
  - Click any cycle while one runs to stop it.
  - With 100 mm/min the cycles find the work piece's edges within about 0.07 mm.
- `G38.2` / `G38.3` in programs and MDI: straight probe move at F towards X/Y/Z,
  stopping at the touch (G38.2 aborts the program when nothing is touched). The rest
  of the program continues from where the probe stopped. They need T1 in the spindle.
  At the end of the run the status line and the probing dialog show what was probed
  (work coordinates): the top, and for touches from both sides of X or Y the centre
  (also in machine coordinates) and the width; G54 is not changed (there are no
  variables). `3axis_probe_test.nc` probes the top and left edge, `3axis_probing_center.nc`
  the top and the X and Y centre of the 100 × 90 × 80 mm work piece.
- With T1 in the spindle, any other move that touches the work piece stops the program
  as a collision.

`tests\default.nc` is a sample helix like a thread around the current position:
radius 10 mm, 4 clockwise turns, 2 mm down per turn (8 mm), F800; then back to
the centre and up to the starting height (incremental G91 program).

When no SolidCraft is running, **Start / Connect** starts `solidcraft.exe
--control <port> <model>` directly (no batch file, so no Windows security prompt).
Only when no `solidcraft.exe` is found it runs `start_solidcraft.bat` as before.
While it waits for its SolidCraft it also takes any other SolidCraft that answers
(e.g. one started by double-clicking `start_solidcraft.bat`).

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
