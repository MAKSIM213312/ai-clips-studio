"""Пути к папкам программы.

Код лежит рядом с main.py (или внутри EXE), а данные пользователя —
в отдельной папке, чтобы установщик мог обновлять программу, не трогая видео.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _code_dir() -> Path:
    if getattr(sys, "frozen", False):
        # PyInstaller распаковывает ресурсы в sys._MEIPASS
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def _data_dir() -> Path:
    env = os.environ.get("AICS_DATA_DIR")
    if env:
        return Path(env).expanduser()
    if getattr(sys, "frozen", False):
        return Path.home() / "Documents" / "AI_Clips_Studio"
    return _code_dir()


CODE_DIR = _code_dir()
DATA_DIR = _data_dir()
ASSETS_DIR = CODE_DIR / "assets"

VIDEOS_DIR = DATA_DIR / "videos"
ORIGINAL_DIR = VIDEOS_DIR / "original"
CLIPS_DIR = VIDEOS_DIR / "clips"
PUBLISHED_DIR = VIDEOS_DIR / "published"
DATABASE_DIR = DATA_DIR / "database"
LOGS_DIR = DATA_DIR / "logs"
CONFIG_DIR = DATA_DIR / "config"
TEMP_DIR = DATA_DIR / "temp"
MODELS_DIR = DATA_DIR / "models"
USER_MUSIC_DIR = DATA_DIR / "assets" / "music"
USER_FONTS_DIR = DATA_DIR / "assets" / "fonts"
TOOLS_DIR = DATA_DIR / "tools"

DB_PATH = DATABASE_DIR / "studio.db"
SETTINGS_PATH = CONFIG_DIR / "settings.json"
ENV_PATH = DATA_DIR / ".env"


def ensure_dirs() -> None:
    """Создаёт структуру папок при первом запуске."""
    for d in (ORIGINAL_DIR, CLIPS_DIR, PUBLISHED_DIR, DATABASE_DIR, LOGS_DIR,
              CONFIG_DIR, TEMP_DIR, MODELS_DIR, USER_MUSIC_DIR, USER_FONTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def music_dirs() -> list[Path]:
    dirs = [USER_MUSIC_DIR, ASSETS_DIR / "music"]
    seen, out = set(), []
    for d in dirs:
        r = d.resolve()
        if r not in seen and d.exists():
            seen.add(r)
            out.append(d)
    return out


def font_dirs() -> list[Path]:
    return [d for d in (USER_FONTS_DIR, ASSETS_DIR / "fonts") if d.exists()]
