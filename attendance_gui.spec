# -*- mode: python ; coding: utf-8 -*-
# Windows, one-directory, GUI subsystem. No attendance DB/config/log/backup data.
from pathlib import Path

root = Path(SPECPATH).resolve()
a = Analysis(
    [str(root / "attendance_gui_entry.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / "app/database/schema_v1.sql"), "app/database")],
    hiddenimports=["tkinter", "tkinter.font", "_tkinter", "winsound"],
    hookspath=[],
    runtime_hooks=[],
    # Tkinter's standard PyInstaller hook copies Tcl/Tk runtime resources.
    # Rich is CLI-only; the shared GUI never invokes the legacy CLI entry.
    excludes=["rich", "attendance_cli"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="attendance_gui",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="attendance_gui")
