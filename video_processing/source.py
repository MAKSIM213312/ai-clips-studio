"""Получение исходного видео: файл с компьютера или ссылка.

Ссылки скачиваются через yt-dlp — только открытые видео, к которым у вас есть доступ.
Защищённое DRM-контентом видео и закрытые/платные материалы не скачиваются
(программа не обходит ограничения доступа). Используйте видео, на которые у вас есть права.
"""
from __future__ import annotations

import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Callable

from app.paths import ORIGINAL_DIR
from video_processing.ffmpeg import CancelledError, find_tool

log = logging.getLogger(__name__)

SUPPORTED_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


class SourceError(RuntimeError):
    pass


def video_dir(video_id: int) -> Path:
    d = ORIGINAL_DIR / f"{video_id:05d}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def check_free_space(folder: Path, need_bytes: int, min_free_gb: float) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free
    if free - need_bytes < min_free_gb * 1024 ** 3:
        raise SourceError(
            f"Мало места на диске: свободно {free / 1024 ** 3:.1f} ГБ, нужно ещё ~{need_bytes / 1024 ** 3:.1f} ГБ "
            f"и запас {min_free_gb} ГБ. Освободите место или удалите старые видео.")


def import_file(src: str | Path, video_id: int, progress: Callable[[float], None] | None = None,
                cancel: threading.Event | None = None) -> Path:
    src = Path(src)
    if src.suffix.lower() not in SUPPORTED_EXT:
        raise SourceError(f"Формат {src.suffix} не поддерживается. Нужны: MP4, MOV, MKV, WEBM")
    if not src.exists():
        raise SourceError("Файл не найден")
    dst = video_dir(video_id) / ("source" + src.suffix.lower())
    total = src.stat().st_size
    copied = 0
    with src.open("rb") as fi, dst.open("wb") as fo:
        while True:
            if cancel is not None and cancel.is_set():
                fo.close()
                dst.unlink(missing_ok=True)
                raise CancelledError()
            buf = fi.read(8 * 1024 * 1024)
            if not buf:
                break
            fo.write(buf)
            copied += len(buf)
            if progress and total:
                progress(copied / total)
    return dst


URL_RE = re.compile(r"^https?://", re.I)


def is_url(text: str) -> bool:
    return bool(URL_RE.match(text.strip()))


def url_info(url: str) -> dict:
    """Название и длительность по ссылке без скачивания."""
    import yt_dlp  # noqa: WPS433
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    return {"title": info.get("title") or url, "duration": info.get("duration") or 0,
            "width": info.get("width") or 0, "height": info.get("height") or 0,
            "filesize": info.get("filesize") or info.get("filesize_approx") or 0}


def download_url(url: str, video_id: int, progress: Callable[[float], None] | None = None,
                 cancel: threading.Event | None = None) -> tuple[Path, dict]:
    try:
        import yt_dlp  # noqa: WPS433
    except ImportError as e:
        raise SourceError("Не установлен yt-dlp (запустите install.bat)") from e

    out_dir = video_dir(video_id)

    def hook(d):
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        if d.get("status") == "downloading" and progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress(min(0.99, d.get("downloaded_bytes", 0) / total))

    opts = {
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
        "retries": 5,
        "continuedl": True,           # продолжение после перезапуска
        "allow_unplayable_formats": False,  # никогда не трогаем DRM
    }
    ff = find_tool("ffmpeg")
    if ff:
        opts["ffmpeg_location"] = str(Path(ff).parent)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except CancelledError:
        raise
    except Exception as e:  # yt_dlp.utils.DownloadError и др.
        msg = str(e)
        if "DRM" in msg:
            msg = "Видео защищено DRM — скачивание невозможно и не поддерживается."
        elif "Private" in msg or "Sign in" in msg or "login" in msg.lower():
            msg = "Видео закрыто или требует входа — используйте открытое видео или загрузите файл."
        raise SourceError(f"Не удалось получить видео по ссылке: {msg[:400]}") from e
    files = sorted(out_dir.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
    files = [f for f in files if f.suffix.lower() in SUPPORTED_EXT]
    if not files:
        raise SourceError("Видео скачалось без видеофайла — попробуйте другую ссылку")
    return files[0], {"title": info.get("title") or url}
