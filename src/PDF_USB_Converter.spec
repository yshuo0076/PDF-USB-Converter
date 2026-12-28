# -*- mode: python ; coding: utf-8 -*-


from pathlib import Path
from PyInstaller.utils.hooks import collect_all

source_root = Path(SPECPATH)
pdfium_data, pdfium_binaries, pdfium_imports = collect_all('pypdfium2_raw')

a = Analysis(
    [str(source_root / 'pdf_usb_app.py')],
    pathex=[str(source_root)],
    binaries=pdfium_binaries,
    datas=pdfium_data,
    hiddenimports=pdfium_imports,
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
    [],
    exclude_binaries=True,
    name='PDF_USB_Converter',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='PDF_USB_Converter',
)
