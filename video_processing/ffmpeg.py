"""Работа с FFmpeg: поиск программы, проверка видео, запуск с прогрессом и отменой."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.paths import CODE_DIR, TOOLS_DIR

log = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class CancelledError(Exception):
    """Задача остановлена пользователем."""


class FFmpegError(RuntimeError):
    pass


def _candidates(name: str) -> list[Path]:
    exe = name + (".exe" if sys.platform == "win32" else "")
    return [
        TOOLS_DIR / "ffmpeg" / "bin" / exe,
        CODE_DIR / "tools" / "ffmpeg" / "bin" / exe,
        CODE_DIR / exe,
    ]


_cache: dict[str, str | None] = {}


def find_tool(name: str) -> str | None:
    if name in _cache:
        return _cache[name]
    found = None
    env = os.environ.get(f"AICS_{name.upper()}")
    if env and Path(env).exists():
        found = env
    if not found:
        for c in _candidates(name):
            if c.exists():
                found = str(c)
                break
    if not found:
        found = shutil.which(name)
    if not found and name == "ffmpeg":
        try:
            import imageio_ffmpeg  # noqa: WPS433
            found = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    _cache[name] = found
    return found


def ffmpeg_bin() -> str:
    p = find_tool("ffmpeg")
    if not p:
        raise FFmpegError("FFmpeg не найден. Запустите install.bat или укажите путь в Настройках.")
    return p


def ffmpeg_capabilities() -> dict:
    """Какие нужные фильтры есть в установленном FFmpeg."""
    p = find_tool("ffmpeg")
    if not p:
        return {"found": False}
    try:
        out = subprocess.run([p, "-hide_banner", "-filters"], capture_output=True, text=True,
                             timeout=20, creationflags=CREATE_NO_WINDOW).stdout
    except Exception:
        return {"found": True, "path": p}
    names = {line.split()[1] for line in out.splitlines() if len(line.split()) > 2 and line.startswith(" ")}
    need = ["ass", "zoompan", "loudnorm", "afftdn", "sidechaincompress", "boxblur"]
    return {"found": True, "path": p, "filters": {n: (n in names) for n in need}}


@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    size: int
    vcodec: str = ""
    rotation: int = 0


def probe(path: str | Path) -> MediaInfo:
    """Читает параметры видео. Бросает FFmpegError, если файл повреждён."""
    path = Path(path)
    if not path.exists() or path.stat().st_size < 1024:
        raise FFmpegError("Файл не найден или пустой")
    ffprobe = find_tool("ffprobe")
    if ffprobe:
        try:
            r = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW, encoding="utf-8",
                errors="replace")
            if r.returncode != 0:
                raise FFmpegError(f"Видео повреждено или формат не поддерживается: {r.stderr.strip()[:300]}")
            data = json.loads(r.stdout or "{}")
            return _info_from_ffprobe(data, path)
        except (json.JSONDecodeError, subprocess.TimeoutExpired) as e:
            raise FFmpegError(f"Не удалось прочитать видео: {e}") from e
    return _probe_with_av(path)


def _info_from_ffprobe(data: dict, path: Path) -> MediaInfo:
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise FFmpegError("В файле нет видеодорожки")
    dur = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    if dur <= 0.5:
        raise FFmpegError("Не удалось определить длительность — файл, вероятно, повреждён")
    num, _, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = int(v.get("tags", {}).get("rotate", rot) or rot)
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    if abs(rot) in (90, 270):
        w, h = h, w
    return MediaInfo(dur, w, h, fps or 30.0, a is not None, path.stat().st_size, v.get("codec_name", ""), rot)


def _probe_with_av(path: Path) -> MediaInfo:
    try:
        import av  # noqa: WPS433
        with av.open(str(path)) as c:
            vs = next((s for s in c.streams if s.type == "video"), None)
            if vs is None:
                raise FFmpegError("В файле нет видеодорожки")
            has_a = any(s.type == "audio" for s in c.streams)
            dur = (c.duration or 0) / 1_000_000
            fps = float(vs.average_rate or 30)
            return MediaInfo(dur, vs.codec_context.width, vs.codec_context.height, fps, has_a, path.stat().st_size,
                             vs.codec_context.name)
    except FFmpegError:
        raise
    except Exception as e:
        raise FFmpegError(f"Видео повреждено или формат не поддерживается: {e}") from e


def run_ffmpeg(args: list[str], *, duration: float | None = None, progress: Callable[[float], None] | None = None,
               cancel: threading.Event | None = None, cwd: str | Path | None = None) -> None:
    """Запускает ffmpeg. progress(0..1) вызывается по ходу, cancel — остановка."""
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    log.info("ffmpeg %s", " ".join(a if len(a) < 300 else a[:300] + "…" for a in args))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd,
                            creationflags=CREATE_NO_WINDOW, text=True, encoding="utf-8", errors="replace")
    err_tail: list[str] = []

    def _read_err():
        for line in proc.stderr:  # type: ignore[union-attr]
            err_tail.append(line)
            if len(err_tail) > 60:
                del err_tail[:20]

    t = threading.Thread(target=_read_err, daemon=True)
    t.start()
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise CancelledError()
            if progress and duration and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    progress(max(0.0, min(1.0, us / 1_000_000 / duration)))
                except ValueError:
                    pass
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    t.join(timeout=2)
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    if proc.returncode != 0:
        tail = "".join(err_tail[-15:]).strip()
        log.error("ffmpeg ошибка:\n%s", tail)
        raise FFmpegError(f"FFmpeg завершился с ошибкой: {tail[-600:]}")


def extract_frame(src: str | Path, t: float, out: str | Path, width: int = 360) -> bool:
    try:
        subprocess.run([ffmpeg_bin(), "-hide_banner", "-y", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
                        "-vf", f"scale={width}:-2", "-q:v", "4", str(out)],
                       capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
        return Path(out).exists()
    except Exception:
        log.exception("Не удалось сделать превью")
        return False


def audio_energy(src: str | Path, start: float = 0.0, duration: float | None = None, step: float = 0.5,
                 cancel: threading.Event | None = None) -> list[float]:
    """Громкость (RMS, 0..1) с шагом step секунд — для поиска эмоциональных пиков (смех, крик, аплодисменты)."""
    import numpy as np  # noqa: WPS433
    sr = 8000
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-ss", str(start), "-i", str(src)]
    if duration:
        cmd += ["-t", str(duration)]
    cmd += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    chunk = int(sr * step) * 2
    out: list[float] = []
    try:
        while True:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise CancelledError()
            buf = proc.stdout.read(chunk)  # type: ignore[union-attr]
            if not buf:
                break
            a = np.frombuffer(buf[: len(buf) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
            out.append(float(np.sqrt(np.mean(a * a))) if a.size else 0.0)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    return out
