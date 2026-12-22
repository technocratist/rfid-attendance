# -*- mode: python ; coding: utf-8 -*-
# Build on Windows. Deliberately bundle schema SQL only, never database/config/logs.
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

root = Path(SPECPATH).resolve()
a = Analysis(
    [str(root / "cli_entry.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / "app/database/schema_v1.sql"), "app/database")] + collect_data_files("rich"),
    hiddenimports=collect_submodules("rich") + ["winsound"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "_tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="cli",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="cli")
