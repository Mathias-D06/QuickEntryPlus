# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for dist\QuickEntryPlus.exe (one file, no console). packaging\build.ps1 runs it.
# Same as the old command line, plus a trim of what QtWebEngine (Duck.ai in Guest mode) drags in
# but a widgets app never uses: Qt Quick/QML modules, Chromium's debug and devtools resources,
# and its interface languages other than English.
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.dirname(SPECPATH)  # noqa: F821 (PyInstaller defines it)

datas = collect_data_files("faster_whisper")
binaries = collect_dynamic_libs("ctranslate2")
hiddenimports = collect_submodules("comtypes.gen") + [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets"]  # (imported on first use)

UNUSED = (  # matched against each bundled file's path inside the exe
    "PySide6/qml/", "Qt63D", "Qt6Quick3D", "Qt6QuickControls2", "Qt6QuickDialogs2",
    "Qt6QuickTemplates2", "Qt6QuickLayouts", "Qt6QuickParticles", "Qt6QuickShapes",
    "Qt6QuickTimeline", "Qt6QuickVectorImage", "Qt6QuickEffects", "Qt6Labs", "Qt6Charts",
    "Qt6DataVisualization", "Qt6Graphs", "Qt6Location", "Qt6Multimedia", "Qt6SpatialAudio",
    "Qt6Sensors", "Qt6Scxml", "Qt6StateMachine", "Qt6RemoteObjects", "Qt6TextToSpeech",
    "Qt6VirtualKeyboard", "Qt6WebEngineQuick", "Qt6Pdf", "Qt5Compat", "Qt6ShaderTools",
    ".debug.pak", ".debug.bin", "qtwebengine_devtools_resources",
)  # (opengl32sw.dll stays: software drawing for Remote Desktop, VMs and broken GPU drivers)
KEEP_LOCALES = ("en-US.pak", "en-GB.pak")


def needed(dest: str) -> bool:
    path = dest.replace("\\", "/")
    if any(part in path for part in UNUSED):
        return False
    if "/qtwebengine_locales/" in path:
        return path.rsplit("/", 1)[-1] in KEEP_LOCALES
    return True


a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
    optimize=0,
)
a.binaries = [b for b in a.binaries if needed(b[0])]
a.datas = [d for d in a.datas if needed(d[0])]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="QuickEntryPlus",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # never compress Chromium's DLLs (it can break them, and trips antivirus)
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=os.path.join(ROOT, "packaging", "version_info.txt"),
    icon=[os.path.join(ROOT, "assets", "icon.ico")],
)
