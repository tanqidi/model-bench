# -*- coding: utf-8 -*-
import sys
import os

if sys.version_info < (3, 8):
    raise SystemExit("need python >= 3.8")

script = os.path.abspath("model_bench.py")
a = Analysis(
    ["model_bench.py"],
    pathex=[os.path.abspath(".")],
    binaries=[],
    datas=[("i18n_en.json", "."), ("i18n_zh.json", ".")],
    hiddenimports=[
        "h2", "h2.connection", "h2.config", "h2.events",
        "hpack", "hpack.hpack", "hpack.struct", "hpack.table",
        "hyperframe", "hyperframe.frame",
        # 请求重放器
        "replayer", "replayer_ui",
        # 网络错误可读化（在 try/except 里 import，扫描器看不到，必须显式列）
        "neterr",
        # API 格式适配（同上）
        "apiformat",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "numpy", "pandas", "PIL", "PyQt5", "PySide6", "scipy", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="model-bench",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlement_file=None,
)
