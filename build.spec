# -*- mode: python ; coding: utf-8 -*-
import os

_base = os.path.dirname(os.path.abspath(SPEC))
_icon = os.path.join(_base, 'com.xiaomi.smarthome.png')

a = Analysis(
    ['main_window.py'],
    pathex=[_base],
    binaries=[],
    datas=[('static/index.html', 'static'), ('com.xiaomi.smarthome.png', '.')],
    hiddenimports=[
        'Crypto', 'Crypto.Cipher.AES', 'Crypto.Util.Padding',
        'PyQt5', 'PyQt5.QtCore', 'PyQt5.QtGui', 'PyQt5.QtWidgets',
        'PyQt5.QtWebEngineWidgets', 'PyQt5.QtWebChannel', 'PyQt5.QtNetwork',
        'flask', 'flask_cors', 'jinja2', 'markupsafe', 'werkzeug', 'itsdangerous',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'numpy', 'pandas', 'scipy', 'PIL', 'tkinter'],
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
    name='米家插座控制台',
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
    icon=_icon if os.path.exists(_icon) else None,
)
