# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

import reportlab
from PyInstaller.utils.hooks import collect_submodules


gui_dir = Path(SPECPATH).resolve()
source_dir = gui_dir.parent
repository_dir = source_dir.parent
reportlab_dir = Path(reportlab.__file__).resolve().parent

a = Analysis(
    [str(gui_dir / "ProxyPrintGUI.py")],
    pathex=[str(gui_dir)],
    binaries=[],
    datas=[
        (str(gui_dir / "en_sets.json"), "."),
        (str(gui_dir / "en_cardback.png"), "."),
        (str(repository_dir / "README.txt"), "."),
        (
            str(reportlab_dir / "fonts" / "Vera.ttf"),
            str(Path("reportlab") / "fonts")
        ),
        (
            str(reportlab_dir / "fonts" / "VeraBd.ttf"),
            str(Path("reportlab") / "fonts")
        ),
        (
            str(reportlab_dir / "fonts" / "VeraBI.ttf"),
            str(Path("reportlab") / "fonts")
        ),
        (
            str(reportlab_dir / "fonts" / "VeraIt.ttf"),
            str(Path("reportlab") / "fonts")
        ),
    ],
    hiddenimports=collect_submodules("pokemontcgsdk"),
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
    name='ProxyPrintGUI',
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
