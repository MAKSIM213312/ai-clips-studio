"""Перевод и озвучка клипа на другом языке (по умолчанию — английский для YouTube США).

1. Фразы клипа переводит Claude (коротко, разговорно, под длину оригинала).
2. Каждую фразу озвучивает ElevenLabs стандартным голосом из библиотеки
   (голос автора видео не клонируется).
3. Фразы ставятся на место оригинальных; если перевод длиннее — слегка ускоряется.
4. Оригинальный звук остаётся тихим фоном, субтитры строятся по таймингу озвучки.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import subprocess
import threading
import wave
from pathlib import Path

import requests

from ai.sentences import build_sentences
from ai.translate import translate_lines
from app.config import get_secret, settings
from video_processing.ffmpeg import CREATE_NO_WINDOW, CancelledError, ffmpeg_bin

log = logging.getLogger(__name__)

EL_API = "https://api.elevenlabs.io/v1"
SR = 48000


class DubError(RuntimeError):
    pass


def _key() -> str:
    k = get_secret("elevenlabs_api_key")
    if not k:
        raise DubError("Для озвучки нужен ключ ElevenLabs (Настройки → Озвучка)")
    return k


def list_voices() -> list[dict]:
    r = requests.get(f"{EL_API}/voices", headers={"xi-api-key": _key()}, timeout=30)
    if r.status_code == 401:
        raise DubError("Неверный ключ ElevenLabs")
    r.raise_for_status()
    out = []
    for v in r.json().get("voices", []):
        labels = v.get("labels") or {}
        desc = ", ".join(x for x in (labels.get("gender"), labels.get("accent"), labels.get("age")) if x)
        out.append({"id": v["voice_id"], "name": v.get("name", v["voice_id"]), "desc": desc,
                    "category": v.get("category", "")})
    return out


def tts(text: str, cache_dir: Path) -> tuple[Path, dict]:
    """Озвучка фразы с таймингом каждого символа. Результат кэшируется."""
    voice = settings.get("dub", "voice_id")
    model = settings.get("dub", "tts_model")
    h = hashlib.sha1(f"{voice}|{model}|{text}".encode()).hexdigest()[:16]
    mp3, meta = cache_dir / f"{h}.mp3", cache_dir / f"{h}.json"
    if mp3.exists() and meta.exists():
        return mp3, json.loads(meta.read_text(encoding="utf-8"))
    try:
        r = requests.post(f"{EL_API}/text-to-speech/{voice}/with-timestamps",
                          params={"output_format": "mp3_44100_128"},
                          headers={"xi-api-key": _key(), "Content-Type": "application/json"},
                          json={"text": text, "model_id": model,
                                "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.35,
                                                   "use_speaker_boost": True}},
                          timeout=120)
    except requests.RequestException as e:
        raise DubError("Нет связи с ElevenLabs — проверьте интернет") from e
    if r.status_code == 401:
        raise DubError("Неверный ключ ElevenLabs (Настройки → Озвучка)")
    if r.status_code == 402 or "quota" in r.text.lower():
        raise DubError("На ElevenLabs закончились символы тарифа — пополните или смените тариф")
    if r.status_code >= 400:
        raise DubError(f"ElevenLabs ответил {r.status_code}: {r.text[:200]}")
    data = r.json()
    cache_dir.mkdir(parents=True, exist_ok=True)
    mp3.write_bytes(base64.b64decode(data["audio_base64"]))
    al = data.get("alignment") or data.get("normalized_alignment") or {}
    meta.write_text(json.dumps(al), encoding="utf-8")
    return mp3, al


def _decode(path: Path, tempo: float = 1.0):
    import numpy as np  # noqa: WPS433
    af = f"atempo={tempo:.4f}," if abs(tempo - 1.0) > 0.01 else ""
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-i", str(path), "-af", f"{af}aresample={SR}",
           "-ac", "1", "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=120).stdout
    return np.frombuffer(out[: len(out) // 4 * 4], dtype=np.float32)


def _align_words(text: str, al: dict) -> list[tuple[str, float, float]]:
    """Слова и их время из посимвольного тайминга ElevenLabs."""
    chars = al.get("characters") or []
    st = al.get("character_start_times_seconds") or []
    en = al.get("character_end_times_seconds") or []
    words, cur, ws, we = [], "", None, None
    for ch, a, b in zip(chars, st, en):
        if ch.isspace():
            if cur:
                words.append((cur, ws, we))
            cur, ws = "", None
            continue
        if ws is None:
            ws = a
        cur += ch
        we = b
    if cur:
        words.append((cur, ws, we))
    if not words:  # нет тайминга — распределяем равномерно
        toks = text.split()
        dur = (en[-1] if en else len(text) * 0.06)
        step = dur / max(1, len(toks))
        words = [(t, i * step, (i + 1) * step) for i, t in enumerate(toks)]
    return words


def _even_words(text: str, s: float, e: float) -> list[dict]:
    toks = text.split()
    total = sum(len(t) + 1 for t in toks) or 1
    out, cur = [], s
    for t in toks:
        d = (e - s) * (len(t) + 1) / total
        out.append({"w": t, "s": round(cur, 3), "e": round(cur + d * 0.9, 3)})
        cur += d
    return out


def build(mode: str, *, words_abs: list[dict], start: float, end: float, work: Path, title: str,
          cancel: threading.Event | None = None, progress=None) -> tuple[Path | None, list[dict]]:
    """mode: 'voice' (озвучка + субтитры) или 'subs' (только переведённые субтитры).

    Возвращает (путь к дорожке озвучки или None, слова перевода с абсолютным временем).
    """
    import numpy as np  # noqa: WPS433
    target = settings.get("dub", "target") or "en"
    work.mkdir(parents=True, exist_ok=True)
    dur = max(0.5, end - start)
    rel = [{"w": w["w"], "s": w["s"] - start, "e": w["e"] - start} for w in words_abs
           if w["e"] > start and w["s"] < end]
    lines = build_sentences({"segments": [{"words": rel}]}, max_len=9.0, gap_split=0.7)
    if not lines:
        raise DubError("В клипе нет речи — нечего переводить")
    # перевод (кэш по тексту клипа)
    key = hashlib.sha1(json.dumps([target, [l["text"] for l in lines]], ensure_ascii=False).encode()).hexdigest()[:12]
    tfile = work / f"translation_{key}.json"
    if tfile.exists():
        texts = json.loads(tfile.read_text(encoding="utf-8"))
    else:
        texts = translate_lines(lines, target, context=title)
        tfile.write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
    if progress:
        progress(0.15)
    if mode == "subs":
        out = []
        for l, t in zip(lines, texts):
            if t:
                out += [{**w, "s": w["s"] + start, "e": w["e"] + start} for w in _even_words(t, l["start"], l["end"])]
        return None, out

    track = np.zeros(int(dur * SR) + SR, dtype=np.float32)
    max_speed = float(settings.get("dub", "max_speedup"))
    out_words: list[dict] = []
    cursor = 0.0
    for i, (l, t) in enumerate(zip(lines, texts)):
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        if not t:
            continue
        mp3, al = tts(t, work / "tts")
        raw = _decode(mp3)
        d = len(raw) / SR
        nxt = lines[i + 1]["start"] if i + 1 < len(lines) else dur
        place = max(l["start"], cursor + 0.05)
        available = max(0.3, nxt - place)
        tempo = min(max_speed, max(1.0, d / available))
        audio = _decode(mp3, tempo) if tempo > 1.01 else raw
        a = int(place * SR)
        b = min(len(track), a + len(audio))
        if b > a:
            track[a:b] += audio[: b - a]
        for w, ws, we in _align_words(t, al):
            s_abs = place + ws / tempo
            if s_abs >= dur:
                break
            out_words.append({"w": w, "s": round(start + s_abs, 3), "e": round(start + min(dur, place + we / tempo), 3)})
        cursor = place + len(audio) / SR
        if progress:
            progress(0.15 + 0.85 * (i + 1) / len(lines))
    track = np.clip(track[: int(dur * SR)], -1.0, 1.0)
    wav = work / "dub.wav"
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes((track * 32767).astype("<i2").tobytes())
    return wav, out_words
