# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['webview.platforms.winforms', 'webview.platforms.edgechromium', 'webview.platforms.win32', 'clr']
hiddenimports += collect_submodules('webview')
hiddenimports += collect_submodules('pythonnet')
# Tarayıcı & Sekme Kontrolü için Windows UI Automation ve COM köprüsü
for _pkg in ('uiautomation', 'comtypes'):
    try:
        hiddenimports += collect_submodules(_pkg)
    except Exception:
        pass


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets'), ('web', 'web')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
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
    name='EFKPulse',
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
    version='packaging/version_info.txt',
    icon=['assets/efkpulse.ico'],
)
