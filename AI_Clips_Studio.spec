# -*- mode: python ; coding: utf-8 -*-
# Сборка: build.bat  (или: python -m PyInstaller AI_Clips_Studio.spec --noconfirm)
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = [("assets", "assets")]
binaries = [
    ("tools/ffmpeg/bin/ffmpeg.exe", "tools/ffmpeg/bin"),
    ("tools/ffmpeg/bin/ffprobe.exe", "tools/ffmpeg/bin"),
]
hiddenimports = ["keyring.backends.Windows"]
for pkg in ("faster_whisper", "ctranslate2", "av", "tokenizers", "onnxruntime", "deno", "yt_dlp_ejs"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("tzdata")
datas += collect_data_files("cv2", subdir="data")
hiddenimports += collect_submodules("yt_dlp.extractor")
hiddenimports += collect_submodules("backend") + collect_submodules("frontend")

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
              "PySide6.Qt3DCore", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization",
              "PySide6.QtPdf", "tkinter", "matplotlib", "torch"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="AI_Clips_Studio",
    icon="assets/icon.ico",
    console=False,
    upx=False,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="AI_Clips_Studio")
