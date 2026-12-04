# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for CNC_Control.exe. Run through build_release.ps1, which puts the
# exe into a copy of app_virtual_cnc (the exe finds its files in its own folder).
import os

ROOT = os.path.dirname(SPECPATH)  # the project folder

a = Analysis(
    [os.path.join(SPECPATH, 'run_cnc_control.py')],
    pathex=[os.path.join(ROOT, 'src')],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CNC_Control',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
