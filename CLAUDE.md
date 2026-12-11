# CLAUDE.md

Virtual CNC: a MASSO G3 style CNC control screen (Python 3.11+, Tkinter, standard
library only) that drives the joints of a SolidCraft machine model (Optimill BF20,
3 axis and 5 axis) over SolidCraft's local control channel. It jogs, runs G-code,
changes tools and probes. `README.md` is the full user and developer reference, and
`CHANGELOG.md` has the history. Read the matching README section before you change
behaviour.

## Commands (PowerShell, from the project root)

```powershell
py -3.11 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e .   # once
.\.venv\Scripts\python.exe -m virtual_cnc                                # start the GUI
.\.venv\Scripts\python.exe -m virtual_cnc --data C:\Temp\cnc_test        # any app folder; work folder = <folder>\user
.\.venv\Scripts\python.exe -m unittest discover -s tests                 # all tests (~180, a few seconds)
.\.venv\Scripts\python.exe -m unittest tests.test_nc_interpreter         # one module
.\.venv\Scripts\python.exe -m unittest tests.test_cnc_control.SolidCraftProcessTests  # one class
powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1 [-NoZip] [-Force]
```

The tests use `unittest`, not pytest, and need no SolidCraft: `test_link.py` uses a
fake socket server. The release build runs the tests first, then PyInstaller
(`packaging\CNC_Control.spec`, entry point `packaging\run_cnc_control.py`), and
assembles `releases\CNC_Control_<version>\` with the exe, `CHANGELOG.md`, the manual
PDF from `docs\` and `defaults\`.

**Release steps:** raise `__version__` and `RELEASE_DATE` in
`src/virtual_cnc/__init__.py`, add a `CHANGELOG.md` entry, then build. If behaviour
changed, update `README.md` and the manual (`docs/CNC_Control_Manual_<ver>.pdf`) too.

## Layout

| Path | What |
|---|---|
| `src/virtual_cnc/` | the package (see below) |
| `tests/` | unittest modules, one per source module; `default.nc` is test data |
| `app_virtual_cnc/` | **the defaults a release ships** in `defaults\`: machines (`nc_machines/<machine>/` with `cnc_settings_<config>.ini` and the `.sc` models), `nc_programms/` (sic), `nc_tools/` (`*.tol` tool data and `T<n>.sc` tool models), `start_solidcraft.bat` |
| `packaging/` | `build_release.ps1`, `copy_defaults.ps1`, the PyInstaller spec, `new_test_vm.ps1` (Hyper-V test VM) |
| `docs/` | manual PDF, screenshot, `handover_laptop.md` (debug notes from 1.6.x) |
| `cad/`, `ref/`, `temp/`, `dev_install/`, `OLD/`, `build/` | git-ignored. `cad/` holds the CAD sources (the A axis assembly); `OLD/` is the archive |
| `releases/` | built releases (tracked, except `releases/old_versions`) |

## Architecture

- **`cnc_control.py`** (~4.4k lines): the whole GUI in one `CncControlApp` class,
  plus module-level pure helpers (process and exe discovery, tool-model building,
  joint parsing, home moves) that the tests call directly. Pages F1 SETUP, F2
  PROGRAM & MDI, F3 JOG & PROBING, F4 TOOLS & OFFSETS, F6 LOAD FILE. There are two
  fixed-size layouts (`side`, the default, and `landscape`); their size constants
  and the timeouts are at the top of the file.
- **Threading:** all SolidCraft I/O (connect, jog, program execution, probing,
  model polling, tool creation) runs in daemon `threading.Thread`s. Worker threads
  must never touch Tk directly: they call `self._ui(callback, *args)`, which queues
  the callback, and `_poll_ui_queue` runs it on the Tk thread every `UI_POLL_MS`.
- **SolidCraft link:** `joint_control.ControlClient` sends JSON lines with a token
  over TCP (ports 27878–27893, token from SolidCraft's control directory).
  `engine.execute` runs one command and `engine.batch` runs several in one frame. Axes
  are the joints `x-axis`/`y-axis`/`z-axis` (sliders, mm) and `a-axis`/`b-axis`
  (revolute, degrees; without them the machine is 3-axis). Travel comes from the
  joint limits. Probe touches come back as `stopped_by_contact` from `joint.drive`
  while the contact set `probe` is on. With a tool setter in the model (a part
  `tool_setter*.sc`) the control also keeps a set `tool setter` of the setter and the
  loaded tool (hidden bodies collide too) for F4 Auto Tool Zero. The rest of `joint_control.py` is the old
  single-axis test app; only its client and port helpers are still used.
- **`nc_interpreter.py`**: the MASSO G3 mill G/M-code set (its module docstring
  lists it). It compiles a whole program into steps (`Move`, `Arc`, `Probe`, `Jump`,
  `CenterProbe`, `Dwell`, `ToolChange`, `SetWorkOffset`, `SelectWorkOffset`,
  `SetTemporaryOffset`, `Pause`, `Message`, `ProgramEnd`) *before* anything moves.
  **Step positions are machine coordinates** (offsets, G92, G53, G28/G30 and G38.2
  are resolved at compile time). As on the MASSO, a line it can't run raises
  `NcError` and is **skipped whole** (state rolled back, reported in `skipped`);
  `NcAlarm` (soft limits, a tool missing from the model) stops the program.
  `expand_subprograms` inlines M98/M99 before compiling; the GUI maps flat lines back
  to editor lines (`line_origin`). After a G38 touch the caller compiles the rest
  again from the touch position (`first_line`, `initial_state`). Teach in Single
  Block does the same.
- **`probing.py`**: MASSO probing cycles (3×3 grid inside/outside, bore and boss)
  against a `ProbeMachine` protocol, so the tests run without SolidCraft.
  `G5x = surface + Offset − Position`.
- **`teach.py`**: Teach Position text edits on the program.
  **`tool_table.py`**: reads `.tol`/`.txt` tool files (T1–T100, T1 = probe).
- **`cnc_settings.py` / `ini_file.py`**: per-machine settings
  (`nc_machines/<machine>/cnc_settings_<config>.ini`: feeds, home, work offsets
  G54–G59 and G54.1 P1–P100, `[parking]` for G30, `[probing]`, model). G10 in a
  program is not saved (MASSO). Writes go through `set_ini_value`, which keeps the
  user's comments and line order. Never rewrite these files with configparser.
- **`app_paths.py`**: the folders, resolved **at import time**. The app folder
  (`HOME_DIR`) is the exe's folder, or `dev_install\` for a Python start. The work
  folder (`DATA_DIR`) is `%USERPROFILE%\VirtualCNC`, or `VirtualCNC_dev` for a Python
  start, or `<folder>\user` with `--data`. `use_data_from_command_line` must run
  before `cnc_control` is imported (see `__main__.py`).
- **`user_files.py`**: the defaults sync. At every start a Python start refreshes
  `dev_install\defaults\` from `app_virtual_cnc\`, then `sync_defaults` copies
  defaults into the work folder. Unchanged copies follow newer defaults; files the
  user changed or deleted are left alone (tracked in `defaults_installed.json`).
  This module also holds the migrations from older releases and Restore/Reset
  defaults (the old files go to `backup\<time>\`).

## Conventions and gotchas

- **No third-party runtime dependencies** (`dependencies = []`). Only PyInstaller
  is used, and only for the build.
- `app_virtual_cnc\` holds defaults only: change what users get there. Don't run
  live tests against it. SolidCraft should open the models from the work folder.
  Live GUI tests that zero or probe write G54 into the work folder's settings file:
  back it up and restore it afterwards.
- `.sc` files are zips (`document.json`, `blobs/`, `cache/`). Machine models link
  part files and `../../nc_tools/T<n>.sc` by relative path, so move linked files
  together. The `.sc.bak` files beside the models are tracked backups.
- Machine coordinates follow MASSO: home = machine 0, Z negative downwards (BF20:
  X 0..480, Y 0..175, Z −280..0). Programs, MDI and the DRO use work coordinates.
- Tools are bodies `T<n>` in the model, each with a rigid joint `tool-holder T<n>`.
  A tool change shows one tool and hides the others and moves no axis (programs put
  `G53 G0 Z0` before `M6`), unless Auto Tool Zero measures it on the tool setter.
  No G43: measured tools get a Z offset (length − `reference_length_mm`), passed to
  `compile_program` as `tool_offsets` and added in `effective_offset`.
- Docstrings, comments, README and CHANGELOG are written in plain, explanatory
  English with MASSO terms. Keep that style, and keep `README.md` in step with
  behaviour changes.
- Windows only: process discovery via ctypes Toolhelp32 (not `tasklist`, which is
  localised and can hang), `%USERPROFILE%` paths, PowerShell build scripts. The
  runtime log is `cnc_control.log` in the work folder.
- The user commits with SourceTree: don't commit or create branches unless asked.
  Archive files to `OLD\` instead of deleting them.
