# Changelog

Virtual CNC Control: a MASSO G3 style control screen that drives the Optimill BF20
model in SolidCraft. The version and release date are shown in the window title and
on the F1 SETUP page.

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
