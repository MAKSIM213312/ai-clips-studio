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


def _js_runtime() -> dict:
    """YouTube требует JavaScript-движок (Deno) — берём установленный через pip, если есть."""
    try:
        import deno  # noqa: WPS433
        path = deno.find_deno_bin()
        if path and Path(path).exists():
            return {"js_runtimes": {"deno": {"path": str(path)}}}
    except Exception:
        log.warning("Deno не найден — скачивание с YouTube может не работать", exc_info=True)
    return {}


def _explain(msg: str) -> str:
    """Понятное объяснение частых ошибок скачивания."""
    low = msg.lower()
    if "drm" in low:
        return "Видео защищено DRM — такое скачивание не поддерживается."
    if "not a bot" in low or "confirm you" in low:
        return ("YouTube временно заблокировал автоматическое скачивание («подтвердите, что вы не робот»). "
                "Попробуйте позже или скачайте видео обычным способом и добавьте его как файл.")
    if "private" in low or "members-only" in low or "sign in" in low or "login" in low or "age" in low:
        return "Видео закрыто, только для подписчиков или с ограничением по возрасту — добавьте его как файл."
    if "unavailable" in low or "removed" in low:
        return "Видео недоступно (удалено или заблокировано в вашей стране)."
    if "live" in low and "stream" in low:
        return "Это прямой эфир — дождитесь окончания трансляции."
    if any(k in low for k in ("signature", "n challenge", "nsig", "javascript", "js runtime", "only images",
                              "format is not available", "http error 403")):
        return ("YouTube изменил сайт, а загрузчик устарел. Закройте программу и запустите install.bat ещё раз — "
                "он обновит загрузчик. Если не поможет — добавьте видео как файл.")
    if "timed out" in low or "connection" in low or "network" in low:
        return "Проблема с интернетом — проверьте подключение и нажмите «Обработать заново»."
    return f"Подробности: {msg[:300]}"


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
    opts.update(_js_runtime())
    try:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except CancelledError:
            raise
        except Exception as e:
            if "format is not available" not in str(e):
                raise
            log.warning("Нужный формат недоступен, пробую лучший доступный: %s", e)
            opts["format"] = "b/bv*+ba"
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
    except CancelledError:
        raise
    except Exception as e:  # yt_dlp.utils.DownloadError и др.
        log.error("Ошибка скачивания %s: %s", url, e)
        raise SourceError(f"Не удалось получить видео по ссылке. {_explain(str(e))}") from e
    files = sorted(out_dir.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
    files = [f for f in files if f.suffix.lower() in SUPPORTED_EXT]
    if not files:
        raise SourceError("Видео скачалось без видеофайла — попробуйте другую ссылку")
    return files[0], {"title": info.get("title") or url}
