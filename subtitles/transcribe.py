"""Распознавание речи локально через faster-whisper (Whisper) с таймингом каждого слова."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Callable

from app.paths import MODELS_DIR
from video_processing.ffmpeg import CancelledError

log = logging.getLogger(__name__)

_model_cache: dict[tuple, object] = {}
_lock = threading.Lock()


def _device(pref: str) -> tuple[str, str]:
    if pref == "cpu":
        return "cpu", "int8"
    try:
        import ctranslate2  # noqa: WPS433
        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    if pref == "cuda":
        log.warning("CUDA не найдена — распознавание пойдёт на процессоре")
    return "cpu", "int8"


def load_model(name: str, device_pref: str = "auto"):
    from faster_whisper import WhisperModel  # noqa: WPS433
    device, ctype = _device(device_pref)
    key = (name, device, ctype)
    with _lock:
        if key not in _model_cache:
            log.info("Загрузка модели Whisper %s (%s/%s)", name, device, ctype)
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            _model_cache.clear()
            _model_cache[key] = WhisperModel(name, device=device, compute_type=ctype,
                                             download_root=str(MODELS_DIR / "whisper"))
        return _model_cache[key]


class TranscribeError(RuntimeError):
    pass


def _explain(e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if any(k in low for k in ("huggingface", "connection", "timed out", "resolve", "max retries", "ssl")):
        return ("Не удалось скачать модель распознавания речи (сайт huggingface.co). Проверьте интернет; "
                "если включён VPN — попробуйте без него или наоборот. Затем нажмите «Обработать заново».")
    if "no space" in low or "errno 28" in low:
        return "Не хватает места на диске для модели распознавания речи."
    if "memory" in low or "bad_alloc" in low:
        return ("Не хватает оперативной памяти. В Настройках → Whisper выберите модель поменьше "
                "(base или tiny) и нажмите «Обработать заново».")
    return f"Ошибка распознавания речи: {msg[:400]}"


def transcribe(media: str | Path, out_json: str | Path, *, model: str = "small", device: str = "auto",
               language: str = "auto", duration: float = 0.0,
               progress: Callable[[float], None] | None = None,
               cancel: threading.Event | None = None) -> dict:
    """Возвращает {"language": "ru", "segments": [{start,end,text,words:[{w,s,e,p}]}]}

    Если видеокарта NVIDIA есть, но нужные библиотеки CUDA не установлены (частая ситуация на Windows),
    автоматически повторяем на процессоре.
    """
    try:
        return _transcribe(media, out_json, model, device, language, duration, progress, cancel)
    except CancelledError:
        raise
    except Exception as e:
        used, _ = _device(device)
        if used == "cuda":
            log.warning("Распознавание на видеокарте не удалось (%s) — повторяю на процессоре", e)
            with _lock:
                _model_cache.clear()
            try:
                return _transcribe(media, out_json, model, "cpu", language, duration, progress, cancel)
            except CancelledError:
                raise
            except Exception as e2:
                log.exception("Распознавание на процессоре тоже не удалось")
                raise TranscribeError(_explain(e2)) from e2
        log.exception("Ошибка распознавания речи")
        raise TranscribeError(_explain(e)) from e


SAMPLE_RATE = 16000


def load_audio(media: str | Path, cancel: threading.Event | None = None):
    """Звук видео → массив 16 кГц моно через FFmpeg (надёжнее, чем встроенный декодер Whisper)."""
    import subprocess  # noqa: WPS433

    import numpy as np  # noqa: WPS433

    from video_processing.ffmpeg import CREATE_NO_WINDOW, ffmpeg_bin  # noqa: WPS433
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-i", str(media), "-vn", "-ac", "1",
           "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    chunks = []
    try:
        while True:
            if cancel is not None and cancel.is_set():
                proc.kill()
                raise CancelledError()
            buf = proc.stdout.read(4 * SAMPLE_RATE * 30)  # type: ignore[union-attr]
            if not buf:
                break
            chunks.append(buf)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    data = b"".join(chunks)
    if len(data) < 4 * SAMPLE_RATE:
        raise TranscribeError("Не удалось извлечь звук из видео (звуковая дорожка пустая или повреждена)")
    return np.frombuffer(data[: len(data) // 4 * 4], dtype=np.float32).copy()


def _transcribe(media, out_json, model, device, language, duration, progress, cancel) -> dict:
    audio = load_audio(media, cancel)
    wm = load_model(model, device)
    segments_iter, info = wm.transcribe(
        audio,
        language=None if language in ("", "auto") else language,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        beam_size=5,
        condition_on_previous_text=False,
    )
    total = len(audio) / SAMPLE_RATE or duration or 1
    segments = []
    for seg in segments_iter:
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        words = [{"w": w.word.strip(), "s": round(w.start, 3), "e": round(w.end, 3),
                  "p": round(float(w.probability), 3)} for w in (seg.words or []) if w.word.strip()]
        segments.append({"start": round(seg.start, 3), "end": round(seg.end, 3),
                         "text": seg.text.strip(), "words": words})
        if progress:
            progress(min(0.999, seg.end / total))
    result = {"language": info.language, "language_probability": round(info.language_probability, 3),
              "model": model, "segments": segments}
    tmp = Path(out_json).with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out_json)
    return result


def load_transcript(path: str | Path) -> dict | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def words_between(transcript: dict, start: float, end: float) -> list[dict]:
    out = []
    for seg in transcript.get("segments", []):
        if seg["end"] < start or seg["start"] > end:
            continue
        for w in seg.get("words", []):
            mid = (w["s"] + w["e"]) / 2
            if start <= mid <= end:
                out.append(dict(w))
    return out
