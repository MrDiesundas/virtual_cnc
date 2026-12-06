# Handover: continue on the laptop (2026-12-06)

For Claude Code on the laptop. Read this first, then the memory files the user copied
over (see "Memory" below).

## The open problem
Release 1.6.0 (`C:\Arbeitsplatz\CNC_Control_1.6.0` on the laptop, Windows 11, user `joe`,
German Windows) does not start SolidCraft: clicking **Start / Connect SolidCraft** hangs.
The laptop's `C:\Users\joe\VirtualCNC\cnc_control.log` showed, twice:

```
INFO connect: looking for a running SolidCraft
INFO closed            <- 1.5 and 5.7 min later, nothing in between
```

So `_launch_and_connect` never reached `log.info("starting SolidCraft ...")`: it hung or
died silently (windowed exe, no console) inside `find_running_solidcraft()` or
`solidcraft_running()`. The latter ran `tasklist` (added in the 1.6.0 rebuild), whose output
is localized and which can hang. A SolidCraft started by double-clicking
`defaults\start_solidcraft.bat` (port 27878) was found after restarting the GUI.
The "Sicherheitswarnung" on double-click is just the Mark of the Web from the zip
(unblock the zip before extracting); the GUI runs the bat with `cmd /c`, which does not
prompt.

## Fixes made, not yet released (uncommitted on the desktop PC when written)
In `src/virtual_cnc/cnc_control.py`:
1. `process_names()` (Toolhelp32 snapshot via ctypes) replaces `tasklist` in
   `solidcraft_running()`.
2. `setup_log` sets `threading.excepthook` (thread errors go to the log);
   `_launch_and_connect` also catches any `Exception` (log.exception + `_connection_failed`)
   so the GUI is never stuck "connecting".
3. More log lines: "no SolidCraft answers; a SolidCraft process runs/does not run",
   "start_solidcraft.bat returned after n s", "control channel on port n answered".
4. `_wait_for_control_channel` looks for any running SolidCraft every
   `OTHER_SOLIDCRAFT_LOOK_S` (3 s) and takes it (then treated as reused).
Tests: `SolidCraftProcessTests`, `WaitForControlChannelTests` in
`tests/test_cnc_control.py`; 123 tests OK.

## Release 1.6.1 (built 2026-12-06, at the user's request, for the laptop test)
Also starts `solidcraft.exe` directly (`find_solidcraft_exe`, `start_solidcraft`): path
from `[solidcraft] exe` in `cnc_control.ini`, else `SOLIDCRAFT_EXE` in
`start_solidcraft.bat`, else the install folders; the bat only when none is found.
F1 shows the exe used. CHANGELOG 1.6.1 written. Direct start verified live on the
desktop PC (bat not called, connected, SolidCraft stays open after the GUI closes).

## Next steps
1. Run 1.6.1 on the laptop, click Start / Connect SolidCraft.
2. If it still fails, read `C:\Users\joe\VirtualCNC\cnc_control.log`: the new lines
   ("no SolidCraft answers; ...", "starting ...solidcraft.exe (...)", errors with
   traceback) show where it stops.

## Setup on the laptop
- Python 3.11, then in the project: `py -3.11 -m venv .venv`,
  `.venv\Scripts\python.exe -m pip install -e .` (see `pyproject.toml`; PyInstaller only
  for builds), tests: `.venv\Scripts\python.exe -m unittest discover -s tests`.
- Run: `.venv\Scripts\python.exe -m virtual_cnc` (work folder `%USERPROFILE%\VirtualCNC_dev`).
- SolidCraft path is in `app_virtual_cnc\start_solidcraft.bat`.

## Memory
The desktop's memory files (`MEMORY.md` and the `*.md` beside it) hold the project
history and the user's working rules. Put them into this machine's memory folder for the
project and keep them up to date. Key rules: never switch the user's SolidCraft tabs;
back up and restore `cnc_settings*.ini` around live tests; move files to `OLD\` instead of
deleting; the user commits on their own (SourceTree): do not commit; no release before the user
tested in Python; never attach a GPU partition to a Hyper-V VM.
