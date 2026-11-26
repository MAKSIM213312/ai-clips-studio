"""Обслуживание: очистка временных файлов, проверка места, проверка компонентов."""
from __future__ import annotations

import logging
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import secure_storage_available, settings
from app.paths import DATA_DIR, TEMP_DIR
from database.db import db

log = logging.getLogger(__name__)


def cleanup_temp(force: bool = False) -> int:
    """Удаляет временные файлы старше N часов (или все, если force). Возвращает освобождённые байты."""
    hours = float(settings.get("storage", "keep_temp_hours"))
    limit = time.time() - (0 if force else hours * 3600)
    freed = 0
    if not TEMP_DIR.exists():
        return 0
    running = {j["ref_id"] for j in db.query("SELECT ref_id FROM jobs WHERE status='running' AND kind='render_clip'")}
    for p in TEMP_DIR.iterdir():
        try:
            if p.name.startswith("clip_") and p.name[5:].isdigit() and int(p.name[5:]) in running:
                continue
            if p.stat().st_mtime < limit:
                size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
                freed += size
        except OSError:
            pass
    if freed:
        log.info("Очищено временных файлов: %.1f МБ", freed / 1024 ** 2)
    return freed


def cleanup_old_originals() -> None:
    days = int(settings.get("storage", "delete_original_after_days") or 0)
    if days <= 0:
        return
    border = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    for v in db.query("SELECT * FROM videos WHERE status='done' AND created_at<? AND path IS NOT NULL", (border,)):
        if v["path"] and Path(v["path"]).exists():
            Path(v["path"]).unlink(missing_ok=True)
            log.info("Удалён старый исходник видео #%s", v["id"])


def disk_free_gb() -> float:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(DATA_DIR).free / 1024 ** 3


def system_status() -> dict:
    from ai.analyzer import claude_available  # noqa: WPS433
    from video_processing.ffmpeg import find_tool  # noqa: WPS433
    from tiktok.oauth import client_key  # noqa: WPS433
    try:
        import faster_whisper  # noqa: F401, WPS433
        whisper_ok = True
    except Exception:
        whisper_ok = False
    return {
        "ffmpeg": bool(find_tool("ffmpeg")),
        "whisper": whisper_ok,
        "claude": claude_available(),
        "tiktok_app": bool(client_key()),
        "accounts": db.scalar("SELECT COUNT(*) FROM accounts WHERE connected=1") or 0,
        "disk_gb": disk_free_gb(),
        "min_free_gb": float(settings.get("storage", "min_free_gb")),
        "secure_storage": secure_storage_available(),
    }
