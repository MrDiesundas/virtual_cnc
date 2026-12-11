# Changelog

Virtual CNC Control: a MASSO G3 style control screen that drives the Optimill BF20
model in SolidCraft. The version and release date are shown in the window title and
on the F1 SETUP page.

## 1.8.0 (2026-12-11)

The manual `CNC_Control_Manual_1.8.pdf` (in the release folder) shows the tool setter,
Auto Tool Zero on F4, Opt Stop in the top bar and the new feed override range.

### G-codes and M-codes as on the MASSO G3
- The interpreter was rewritten after the MASSO documentation ("Supported G-codes",
  "Supported M-codes"), so programs behave as on the real control. New: G17/G18/G19
  planes, R arcs, G28, G30 parking, G38.6 digitizing (`MASSO Probe data.txt`), G38.7
  centre probe, G40/G41/G42 cutter compensation, G53, G54.1 P1..P100, G68/G69
  rotation, G73/G81/G82/G83 drilling cycles with G80/G98/G99, G92/G92.1, G93/G94/G95,
  U V W, M00/M01 (Opt Stop: Ctrl+O or the top bar), M06.1, M07..M11, M62..M66,
  M85/M86, M98/M99 sub-programs, M30 L repeats, MSG messages, G10 L2.1/L20/L20.1.
- **A line the MASSO cannot run is skipped**, as the MASSO does: unknown codes and
  words, `;` comments, `/`, nested comments, A/B on a 3-axis machine and so on. The
  status line names the skipped lines. Soft limits and tools missing from the model
  still stop the program before it starts.
- Changed to match the MASSO (check your own programs):
  - `G4 P` is in milliseconds (was seconds).
  - `G38.2` targets are machine coordinates; `G38.3` is not a MASSO code and is skipped.
  - `M6` no longer lifts Z: put `G53 G0 Z0` before it. `M6` with the same tool is ignored.
  - `G10` changes a work offset only until the next start; it is not saved.
- The example programs use machine targets for G38.2 and `G53 G0 Z0` before each
  tool change. New `3axis_probe_and_drill.nc`: probes the top, left and front edge of
  the 100 x 90 x 80 mm part, sets G54 with `G10 L2.1` and drills the centre with T4,
  so each part of a series is probed.
- F4 shows G54.1 P1..P100 and the G30 parking position (`[parking]` in the settings
  file).

### Tool setter and Auto Tool Zero
- The 3-axis model has a tool setter on the middle T-slot (`tool_setter.sc`: Ø55 base,
  Ø20 pad 63 mm high, cable to the back). Touching its top stops the drive, as the
  MASSO tool setter input does: the control keeps a contact set "tool setter" of the
  setter and the tool in the spindle.
- F4 **Auto Tool Zero** measures the selected tool's length on it (spindle nose to tip)
  and saves it in `[tool_lengths]`; the new column Measured shows it. Settings in
  `[tool_setter]` of `cnc_settings_3axis.ini` (X Y position, safe Z, feed, gauge Z).
- Tool lengths are applied as on the MASSO (no G43): a measured tool moves Z by its
  length minus `reference_length_mm` (75 mm, the probe T1 and T2). With
  `auto_tool_zero = yes` every M06 measures the new tool on the setter (not T1) and the
  program goes on with its length. `3axis_probe_and_drill.nc` no longer adds T4's extra
  30 mm itself (`G10 L2.1 P1 Z20` removed).
- The 5-axis model has the tool setter too, right of the trunnion (235 mm right of the
  table centre). Its G54 and the 5-axis programs now give the A/B pivot for the 75 mm
  reference tool (Z-225.216) instead of per tool (T4 Z-195.216, T5 Z-215.216): M06
  measures T4 and T5 and adds their length.
- New example `3axis_boss_probe_mill_hole.nc`: probes the four sides and the top with
  T1, sets G54, T2 M6 (measured), helix-mills a 20 mm hole 5 mm deep.

### Teach Position at the end of the travel
- Teach Position after Go to Work Origin: the taught Z (the top of the travel,
  machine Z0) could come out a few ten-thousandths of a mm above the travel and stopped
  the program ("outside the travel"). A move or G38.2 target up to 0.001 mm (0.001°)
  beyond a travel end now ends on it.

### Feed override up to 5000 %
- The F2 feed override goes from 10 % to 5000 %, with quick buttons x10 and x50, so
  long programs can be watched quickly (rapids keep the G00 rate).

## 1.7.0 (2026-12-06)

The manual `CNC_Control_Manual_1.7.pdf` (in the release folder) shows the new probing
window, the work offsets, Teach Position and the F4 page.

### No "Linked files in other folders" question at the start
- SolidCraft asked "This design uses files from ...\nc_tools. Load them?" when the
  control started it with the model (e.g. after Reset all to defaults). The control now
  starts SolidCraft without a model and opens the model itself through the control
  channel, which loads the linked tools without asking. Only the model's tab is open.
- The browser of both machine models no longer marks the tools T1 .. T5 as changed
  links (orange mark): the models were saved again after the tool files were renumbered.

### Tool numbers T1 to T100 as on the MASSO, T1 = probe
- The tools were renumbered: T1 3D probe (was T99), T2 12 mm end mill (T120), T3 6 mm
  end mill (T60), T4 9.5 mm drill (T95), T5 4 mm ball end mill (T40), T6 50 mm face
  mill (T5555). Tool files, the tool models `nc_tools\T<n>.sc`, both machine models
  and the example programs use the new numbers.
- T words outside T1 .. T100 are an error (T0 = empty spindle); tool files and bodies
  with other numbers are left out.
- At the first start the old tool files of the work folder that you never changed move
  to `backup\<time>_old_tools\`; changed ones are kept (and named in the status line).
  Programs of your own with the old numbers must be changed (e.g. T99 -> T1).

### Probing window like the MASSO probing screen
- The probe icon on F3 opens a new Probing window instead of the six cycle buttons:
  Inside/Outside, Probe Diameter, Probing Feedrate, X/Y/Z Offset, Save Settings, the
  G54 to G59 row, X/Y/Z Position, a circle (bore or boss centre) and
  a 3 × 3 grid of the work piece. Its centre probes the top surface, its edges one side
  and its corners two sides; outside corners go round the corner by the distances
  around the grid.
- The found surface gets the X/Y/Z Position as its work coordinate (work offset =
  surface + Offset - Position). Between touches the probe returns to its start, like MASSO.
- Save Settings keeps the values in `[probing]` of the machine's settings file.

### Work offsets G54 to G59
- Six work offsets instead of G54 alone, each saved in the settings file
  (`g55_x_mm` ..), and the active one (`active = G54`), shown in the top bar.
- G54 .. G59 in programs and MDI select the work offset; the following blocks are in
  its coordinates. G10 L2 P1 .. P6 sets G54 .. G59, P0 the active one.
- The G54 .. G59 buttons of the Probing window choose the offset the probing result
  goes to (it becomes the active one). ZERO and the DRO values set the active one.

### Teach Position on F2
- The free button on F2 is now Teach Position: the current work position goes into the
  program. With no program it creates one and adds a G01 line per Teach (teach a
  program by moving the machine in CAD, Teach, moving, Teach...). In a program loaded
  from a file it replaces the coordinates of the current line (click a line in the
  G-code view to select it). F3 JOG has the same button (jog, Teach, jog, Teach...).
  In Single Block mode it works in the pause between two
  blocks: the highlighted line gets the current position and Cycle Start goes on
  from there.

### Clear on F6 FILES
- New button Clear after Save As...: unloads the current program without saving and
  without asking (the file on disk stays as it was).

### F4 TOOLS & OFFSETS like the MASSO
- Above: "Current tool in use" and the tool table. Below: the work offsets G54 .. G59
  (Work Offset Name, X, Y, Z, and A, B on a 5-axis machine) and Home; the active offset
  is highlighted.
- Double-click a value or a name to change it (Enter saves, Esc cancels); saved in the
  settings file (`g55_name`, `[home]`). Buttons: Make selected active, Set selected
  X Y Z to here.

## 1.6.2 (2026-12-06)

### Light machine models (much faster, also on laptops)
- New models in `nc_machines\optimill_bf20\` (work folder and `defaults\`; one
  subfolder per machine, ready for more machines), rebuilt from simple
  SolidCraft solids instead of the imported meshes: `_optimill_bf20_3axis_cpl.sc`
  (3 axis) and `_optimill_bf20_5axis_cpl.sc` (with the A/B trunnion and work_piece_2).
  Both use the same part files (`y_bed_light.sc`, `y_sled_light.sc`,
  `x_sled_light.sc`, `z_bed_light.sc`, `z_sled_light.sc`, `spindle_light.sc`) and
  `work_piece_2.step`; keep the folder together. Moving an axis is about 20 times
  faster, and the release is much smaller (2 MB of models instead of 105 MB).
- Same joints, travel, tools and machine coordinates as before: G54, home and the
  example programs are unchanged.
- The old mesh models `optimill_f20_cpl.sc` and `optimill_f20_5axis_cpl.sc` are no
  longer shipped (your copies in the work folder stay).

### Machines in nc_machines, ready for more
- Each machine has its folder `nc_machines\<machine>\` with its models and one
  settings file per configuration: `nc_machines\optimill_bf20\cnc_settings_3axis.ini`
  and `cnc_settings_5axis.ini`. `[machine] model` is relative to that folder
  (`model = _optimill_bf20_3axis_cpl.sc`).
- F1 SETUP **Machine** shows a button for every settings file in `nc_machines\`
  ("optimill_bf20 / 3 axis", "optimill_bf20 / 5 axis"). A new machine is a new folder
  with a settings file and its model. `cnc_control.ini` stores `[machine] name` and
  `config` (a `type` line of 1.6.1 is still understood).
- Your settings move along at the first start: `cnc_settings_3axis.ini` and
  `cnc_settings_5axis.ini` of the work folder go to `nc_machines\optimill_bf20\`. If
  you changed them (e.g. your G54), your values are kept and the model line switches to
  the light model (a model of your own keeps pointing at its file); unchanged ones go
  to `backup\` and the new defaults take their place.

### Tools as files of their own, for all machines
- Every tool is a file in `nc_tools\`: `T40.sc`, `T60.sc`, `T95.sc`, `T99.sc`,
  `T120.sc`, next to the tool data (`*.tol`). The machine models link them
  (`../../nc_tools/T<n>.sc`), so every machine uses the same tools. A tool file's origin
  is the gauge line (spindle nose) on the tool axis.
- F4 **Create selected tool in CAD** writes `nc_tools\T<n>.sc` from the tool data
  (unless it exists) and links it into the model at the spindle; Z no longer has to go
  to 0 first. Older models with built-in tools work as before.

## 1.6.1 (2026-12-06)

### Starting SolidCraft
- **Start / Connect SolidCraft** starts `solidcraft.exe` directly, without
  `start_solidcraft.bat`, so no Windows security question can stop it. The path
  comes from `[solidcraft] exe = <path>` in `cnc_control.ini` (work folder), else
  from the `SOLIDCRAFT_EXE` line of `start_solidcraft.bat`, else from the usual
  install folders. F1 SETUP shows which `solidcraft.exe` is used. The batch file is
  used only when no `solidcraft.exe` is found; double-clicking it still works.
- While the control waits for the SolidCraft it started, it also connects to any
  other SolidCraft that answers (e.g. one started by hand), instead of waiting until
  its time runs out.
- Fixed: on some PCs **Start / Connect** hung at "Looking for a running SolidCraft"
  and did nothing. The check whether SolidCraft runs no longer uses the Windows
  `tasklist` command, and an error while connecting no longer leaves the control
  stuck: it is shown on the note line and written to `cnc_control.log`.
- Since 1.6.0 (rebuilt): the control does not start a second SolidCraft while one
  is running but busy, and switching 3 axis / 5 axis restarts the exe cleanly
  ("Failed to remove temporary directory" fixed).
- `cnc_control.log` records more of the connection steps.

## 1.6.0 (2026-12-05)

### Your files in a fixed work folder, safe from upgrades
- Your files live in **`%USERPROFILE%\VirtualCNC`** (`C:\Users\<name>\VirtualCNC`):
  both settings files, the models, `start_solidcraft.bat`, NC programs, tool files,
  the log and `cnc_control.ini` (the machine and screen layout chosen on F1). Every
  version uses this folder; it is visible in Explorer, needs no admin rights and is
  not synced by OneDrive.
- At the first start the folder is created. The files 1.5.0 kept next to the exe
  (in the new release's folder, if unzipped over 1.5.0, or in a `CNC_Control_1.5.0`
  folder beside it) (`cnc_settings.ini` with your G54, the model, `start_solidcraft.bat`, NC programs,
  tool files) are copied into it, never moved; `cnc_settings.ini` becomes
  `cnc_settings_3axis.ini`. Then the defaults fill in what is missing.
- A release brings its files in a `defaults\` folder next to the exe. At every start
  new defaults are copied into the work folder, files you did not change follow newer
  defaults, and files you changed or deleted are left alone. The status line says
  when a newer default exists for a file you changed.
- To upgrade, unzip a new release anywhere (beside or over the old one): it brings
  only the program, the changelog and `defaults\`; your work folder is not touched.
- F1 SETUP shows the work folder with three buttons:
  - **Open** shows it in Windows Explorer.
  - **Restore defaults...** lists the files that differ from the defaults or are
    missing; tick the ones to restore and confirm the warning.
  - **Reset all to defaults...** puts every changed or missing default file back,
    after a warning (default answer No).
  Your versions are moved to `backup\<date_time>\` in the work folder first, your own
  extra files (e.g. your NC programs) stay, and the control restarts. Models open in
  SolidCraft are not restored (close them there first).
- `--data <folder>` starts the app with another app folder and `<folder>\user` as
  work folder (for tests).
- Settings files saved with a byte order mark (Notepad, PowerShell) are read.

### 3 axis / 5 axis
- F1 SETUP has a Machine toggle: **3 axis (X Y Z)** or **5 axis (X Y Z A B)**. Each
  has its own settings file, `cnc_settings_3axis.ini` and `cnc_settings_5axis.ini`,
  with its own G54, home and model (`optimill_f20_cpl.sc` /
  `optimill_f20_5axis_cpl.sc`). Switching restarts the control.
- The control works with the machine's model: in a running SolidCraft it shows the
  model's tab, or opens the model in a new tab; a SolidCraft it starts opens it.

### A and B axis (4th and 5th axis)
- F2 PROGRAM and F3 JOG show A and B like the MASSO: readouts in degrees with ZERO
  above feed and tool, A and B rows in the MACHINE box, and A-/A+ and B-/B+ jog
  buttons on F3.
- They drive the trunnion table of the new 5-axis model `optimill_f20_5axis_cpl.sc`
  (joints `a-axis`, A ±120°, and `b-axis`, B endless). With the 3-axis model they
  stay dimmed.
- NC programs and MDI take A and B words in degrees (G0 / G1). A move of A/B alone
  runs at F degrees per minute (G0: the rapid feed). Not in arcs or probe moves.
- HOME turns A and B to 0 at the top, Go to Work Origin leaves them. A and B have a
  work zero too (ZERO, or click the readout).
- New G10 L2 P1 X.. Y.. Z.. A.. B..: a program sets the G54 work zero itself; it is
  saved like Axis Zero.
- New example `5axis_drill_6_holes.nc`: the 6 inclined holes of the 5-axis work
  piece, drilled with the new tool T95 (9.5 mm drill) at A-50 and B 0..300.
- New example `5axis_wave_groove.nc`, simultaneous 5-axis: the work piece's flange
  has an R8 fillet on its outer top edge now, and the new tool T40 (4 mm ball end
  mill, 40 mm stick-out) engraves a groove 0.5 mm deep into it, once round the part
  and 4 times up and down the fillet. The tool stands on the surface tilted 15°
  forward (lead angle), so X, Y, Z, A and B move together in every block (about
  100 s). The control has no tool centre point control (RTCP): the program holds
  machine positions, written by `cad\nc_generators\wave_groove_5axis.py`.
- To make room: the note line is two lines high and the jog buttons are a little
  flatter in landscape too.

### Screen
- In Feedhold the DRO follows the machine dragged with the mouse in CAD (it did only
  when no program was running). Cycle Start then first goes back to where Feedhold
  stopped, at rapid: Z up first, A/B, X/Y, then Z down (as Home), and the program
  goes on from there.
- F6 FILES reads `nc_programms\` again every time it is shown, so programs added,
  renamed or deleted in Explorer appear at once; the selected file stays selected.
- Fixed: loading a program while the toolpath view was not laid out yet (another
  page shown, or the window hidden) could freeze the control (the view redrew itself
  endlessly).
- The side panel has the landscape arrangement too: status buttons and X/Y/Z left,
  A/B with feed and tool right, then the 2D view left and the rest right. The X/Y/Z
  readouts and status buttons are narrower there.

## 1.5.0 (2026-12-05)

### Connection to SolidCraft
- The link is checked every 2 s and shown in the top bar and on the status button:
  OFFLINE, STARTING n s (SolidCraft starting), LOADING n s (model loading),
  ON :port, NO ANSWER n s (SolidCraft busy).
- After starting SolidCraft the GUI waits until the model has loaded (up to 5 min)
  instead of failing at once when the control channel answers before the model is
  open. It waits up to 3 min for the control channel (was 1 min), and a single
  request may take 10 s (was 3 s). This is for slow PCs.
- The GUI connects by itself to a SolidCraft that is running or has just started,
  also after a failed attempt. If SolidCraft is closed or restarted, the GUI
  notices it and connects again when SolidCraft is back.
- New log file `cnc_control.log` in the app folder: start, PC and Windows version,
  screen, every connection step with its time, and errors. Send it when the GUI
  does not work on a PC.

## 1.4.0 (2026-12-05)

### Screen
- F2 PROGRAM and F3 JOG keep the MASSO G3 arrangement in both layouts: status buttons
  and DRO at the top, the 2D toolpath view on the left, and on the right the spindle
  and machine boxes, the note line and the G code with its buttons (F3: the jog panel).
  - Landscape: DRO top left, feed and tool top right, as on the MASSO.
  - Side panel: the DRO spans the full width; feed and tool head the right column.
- The window opens in the top left corner of the screen.
- The window has a fixed size and can no longer be resized or maximised:
  side panel 600 x 784, landscape 1024 x 768 (at 125 % scaling: 750 x 980 and
  1280 x 960 screen pixels).

### Fixes
- F3 JOG: the green lamps of STEP MODE / CONTINUOUS MODE and of the step sizes stay lit.
  Before, they went out when the mouse moved over the button or clicked it.
- F3 JOG: "CONTINUOUS MODE" is no longer covered by its lamp.
- Side panel: all active G codes are shown under the 2D view (three per row);
  "G94 Units/Min" was cut off.
- Side panel: the legend in the 2D view wraps instead of being cut off.

## 1.3.0 (2026-12-05)

### Screen
- New default layout **side panel**: a narrow window made for a 1920 x 1080 display at
  125 % scaling, so the SolidCraft window fits beside it. Smaller fonts, one-line tab
  names, F4 shows the essential tool columns, F6 shows the file list above the editor.
- The landscape layout (1024 x 768, like the MASSO G3) is still available: switch on
  F1 SETUP ("Side panel" / "Landscape 1024 x 768"). The choice is saved as
  `[screen] orientation` in `cnc_settings.ini`; an old `portrait` value reads as side.
- The on-screen keyboard was removed.

### Probing
- The probing dialog starts with a boss size of 100 mm (was 40 mm), matching the
  100 x 90 x 80 mm work piece.

## 1.2.0 (2026-12-04)

First release.

- Drives the Optimill BF20 model (`optimill_f20_cpl.sc`, reduced to 49 MB) through
  SolidCraft's control channel: X, Y and Z slider joints in real time at the
  programmed feed. X/Y moves are sent together, so arcs stay round.
- The DRO follows axes dragged with the mouse in SolidCraft.
- NC programs (RS-274/NGC subset): G0, G1, G2/G3 (arcs, full circles, helix), G4,
  G20/G21, G90/G91, G38.2/G38.3 probing, M2/M30, T.. M6 tool change. The program is
  checked completely before it starts.
- Jogging in step or continuous mode, HOME, Go to Work Origin, ZERO buttons and
  editable DRO values for the G54 work offset.
- Probing with the 3D touch probe T99: cycles for top, edges and the centre of a boss;
  after a program with G38 touches the status line shows the top, centre and width.
- F4 TOOLS & OFFSETS: tools from the tool files in `nc_tools\`; a tool that has a file
  but no body in the model can be created in CAD.
- Example programs in `nc_programms\`: `tool_change.nc`, `probe_test.nc`,
  `probing_center.nc`.
- Version and release date in the window title and on F1 SETUP.

Earlier versions (1.1.0 and before) were internal test builds.
