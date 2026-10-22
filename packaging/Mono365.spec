# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Mono365 macOS .app bundle (onedir)."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent
ENTRY = str(ROOT / "run.py")
ICON = str(ROOT / "mono365" / "resources" / "icons" / "mono365.icns")

datas = [
    (str(ROOT / "mono365" / "deployment" / "bootstrap.ps1"), "mono365/deployment"),
    (str(ROOT / "mono365" / "exchange" / "worker.ps1"), "mono365/exchange"),
    (str(ROOT / "mono365" / "resources" / "icons" / "mono365.png"), "mono365/resources/icons"),
    (str(ROOT / "mono365" / "resources" / "icons" / "mono365.icns"), "mono365/resources/icons"),
    (str(ROOT / "mono365" / "resources" / "icons" / "mono365.ico"), "mono365/resources/icons"),
    (str(ROOT / "mono365" / "resources" / "icons" / "ui"), "mono365/resources/icons/ui"),
    (str(ROOT / "mono365" / "data" / "eff_large_wordlist.txt"), "mono365/data"),
]
binaries = []
hiddenimports = [
    "truststore",
    "msal",
    "requests",
    "urllib3",
    "certifi",
    "charset_normalizer",
    "idna",
    "PyQt6",
    "PyQt6.QtCore",
    "PyQt6.QtGui",
    "PyQt6.QtWidgets",
    "PyQt6.QtSvg",
    "PyQt6.sip",
]

for package in ("msal", "truststore", "requests", "certifi"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

a = Analysis(
    [ENTRY],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Mono365",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=True,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Mono365",
)

app = BUNDLE(
    coll,
    name="Mono365.app",
    icon=ICON,
    bundle_identifier="com.cloudbydefault.mono365",
    info_plist={
        "CFBundleName": "Mono365",
        "CFBundleDisplayName": "Mono365",
        "CFBundleShortVersionString": "0.26.0",
        "CFBundleVersion": "1",
        "CFBundleIdentifier": "com.cloudbydefault.mono365",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.business",
        "LSMinimumSystemVersion": "12.0",
        "NSPrincipalClass": "NSApplication",
    },
)
