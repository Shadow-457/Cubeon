# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_submodules

datas = [('assets', 'assets'), ('packaging/install_linux.sh', 'setup')]
binaries = []
hiddenimports = []
datas += collect_data_files('flet')
datas += collect_data_files('minecraft_launcher_lib')
datas += collect_data_files('flet_desktop')
binaries += collect_dynamic_libs('flet')
binaries += collect_dynamic_libs('minecraft_launcher_lib')
binaries += collect_dynamic_libs('flet_desktop')
hiddenimports += collect_submodules('flet')
hiddenimports += collect_submodules('minecraft_launcher_lib')
hiddenimports += collect_submodules('flet_desktop')
hiddenimports += collect_submodules('cubeon.lang')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
    name='Cubeon',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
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
    name='Cubeon',
)
