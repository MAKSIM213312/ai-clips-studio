"""Сборка готового вертикального клипа 1080x1920 одной командой FFmpeg.

Кадрирование со слежением за лицом, удаление пауз, динамический зум на склейках,
улучшение звука, цветокоррекция, затухания, фоновая музыка и субтитры.
"""
from __future__ import annotations

import hashlib
import logging
import random
import shutil
import threading
from bisect import bisect_right
from pathlib import Path
from typing import Callable

from app.paths import TEMP_DIR, font_dirs, music_dirs
from subtitles.ass import banner_window, build_ass
from video_processing.ffmpeg import CancelledError, MediaInfo, audio_energy, extract_frame, run_ffmpeg
from video_processing.presets import COLOR_FILTERS, preset as get_preset
from video_processing.reframe import crop_x_expr, track_subject

log = logging.getLogger(__name__)

OUT_W, OUT_H, FPS = 1080, 1920, 30
MUSIC_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".aac", ".flac"}


def keep_intervals(words: list[dict], duration: float, gap: float, energy: list[float] | None = None,
                   step: float = 0.1) -> list[tuple[float, float]]:
    """Отрезки, которые оставляем: речь без длинных пауз.

    Пауза между словами вырезается, только если в ней действительно тихо: смех, аплодисменты
    и другие реакции (громкие места без слов) остаются в клипе.
    """
    if not words:
        return [(0.0, duration)]
    loud_level = None
    if energy:
        speech = sorted(energy[int(w["s"] / step)] for w in words if int(w["s"] / step) < len(energy))
        if speech:
            loud_level = speech[len(speech) // 2] * 0.45

    def loud(a: float, b: float) -> bool:
        if loud_level is None or not energy:
            return False
        chunk = energy[int(a / step):max(int(a / step) + 1, int(b / step))]
        return bool(chunk) and sum(chunk) / len(chunk) > loud_level

    segs: list[list[float]] = []
    for w in words:
        s, e = max(0.0, w["s"] - 0.08), min(duration, w["e"] + 0.12)
        if segs and (s - segs[-1][1] <= gap or loud(segs[-1][1], s)):
            segs[-1][1] = max(segs[-1][1], e)
        else:
            segs.append([s, e])
    if segs[0][0] < 1.0:
        segs[0][0] = 0.0
    if duration - segs[-1][1] < 0.8 or loud(segs[-1][1], duration):
        segs[-1][1] = duration
    segs = [s for s in segs if s[1] - s[0] >= 0.25]
    if not segs or sum(b - a for a, b in segs) < 3.0:
        return [(0.0, duration)]
    return [(round(a, 3), round(b, 3)) for a, b in segs]


class TimeMap:
    """Пересчёт времени исходного фрагмента во время готового клипа (после вырезания пауз)."""

    def __init__(self, segs: list[tuple[float, float]]):
        self.segs = segs
        self.starts = [a for a, _ in segs]
        self.offsets = []
        acc = 0.0
        for a, b in segs:
            self.offsets.append(acc)
            acc += b - a
        self.total = acc

    def __call__(self, t: float) -> float:
        i = max(0, bisect_right(self.starts, t) - 1)
        a, b = self.segs[i]
        return self.offsets[i] + max(0.0, min(t, b) - a)

    def inside(self, t: float) -> bool:
        return any(a - 0.05 <= t <= b + 0.05 for a, b in self.segs)


def _pick_music(seed: int) -> Path | None:
    files = [p for d in music_dirs() for p in d.iterdir() if p.suffix.lower() in MUSIC_EXT]
    if not files:
        return None
    return random.Random(seed).choice(sorted(files))


def _image_size(path: Path) -> tuple[int, int] | None:
    try:
        import cv2  # noqa: WPS433
        import numpy as np  # noqa: WPS433
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if img is None:
            return None
        return int(img.shape[1]), int(img.shape[0])
    except Exception:
        log.warning("Не удалось прочитать картинку баннера %s", path, exc_info=True)
        return None


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def render_clip(*, src: Path, info: MediaInfo, start: float, end: float, words_abs: list[dict],
                keywords: list[str], out_path: Path, options: dict, sub_style: dict, clip_id: int,
                base: dict | None = None, banner_cfg: dict | None = None,
                dub_audio: Path | None = None, orig_volume: float = 0.12,
                progress: Callable[[float], None] | None = None,
                cancel: threading.Event | None = None) -> dict:
    """Рендерит клип. words_abs — слова с абсолютным временем исходного видео.

    Приоритет настроек: общие настройки редактора (base) < пресет < настройки клипа (options).
    """
    pr = get_preset(options.get("preset") or (base or {}).get("preset") or "dynamic")
    opt = {**(base or {}), **pr, **{k: v for k, v in options.items() if v is not None}}
    dur = max(0.5, end - start)
    work = TEMP_DIR / f"clip_{clip_id}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    def step(a: float, b: float):
        return (lambda p: progress(a + (b - a) * p)) if progress else None

    # 1. слова относительно начала клипа
    words = [{"w": w["w"], "s": max(0.0, w["s"] - start), "e": min(dur, w["e"] - start)}
             for w in words_abs if w["e"] > start and w["s"] < end]

    # 2. вырезаем паузы
    segs = [(0.0, dur)]
    if opt.get("remove_silence") and info.has_audio:
        try:
            energy = audio_energy(src, start, dur, step=0.1, cancel=cancel)
        except CancelledError:
            raise
        except Exception:
            log.warning("Не удалось измерить громкость клипа", exc_info=True)
            energy = None
        segs = keep_intervals(words, dur, float(opt.get("silence_gap", 0.45)), energy)
    tm = TimeMap(segs)
    out_dur = tm.total
    out_words = [{"w": w["w"], "s": tm(w["s"]), "e": tm(w["e"])} for w in words if tm.inside((w["s"] + w["e"]) / 2)]

    # 3. слежение за лицом / объектом
    landscape = info.width >= info.height
    layout = opt.get("layout", "auto")
    track = {"points": [], "faces": 0.0}
    if landscape and layout != "blur" and opt.get("face_tracking", True):
        if progress:
            progress(0.02)
        track = track_subject(src, start, end, cancel=cancel)
    if landscape and layout == "auto":
        layout = "crop" if (track["faces"] >= 0.15 or not opt.get("face_tracking", True)) else "blur"
    if not landscape:
        layout = "fill"

    # 4. видеофильтры
    multi = len(segs) > 1
    sel = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in segs)
    v = [f"[0:v]fps={FPS}"]
    if multi:
        v.append(f"select='{sel}',setpts=N/{FPS}/TB")
    chain_end = "[vbase]"
    graph: list[str] = []
    if layout == "crop":
        cw = int(info.height * 9 / 16) // 2 * 2
        cw = min(cw, info.width // 2 * 2)
        xexpr = crop_x_expr(track["points"], info.width, cw, time_map=tm if multi else None)
        v.append(f"crop={cw}:{info.height // 2 * 2}:'{xexpr}':0")
        v.append(f"scale={OUT_W}:{OUT_H}:flags=lanczos,setsar=1")
        graph.append(",".join(v) + chain_end)
    elif layout == "blur":
        graph.append(",".join(v) + ",split=2[bgsrc][fgsrc]")
        graph.append(f"[bgsrc]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
                     f"boxblur=luma_radius=30:luma_power=2,eq=brightness=-0.08[bg]")
        graph.append(f"[fgsrc]scale={OUT_W}:-2:flags=lanczos[fg]")
        graph.append(f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{chain_end}")
    else:  # вертикальное видео
        v.append(f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase:flags=lanczos,crop={OUT_W}:{OUT_H},setsar=1")
        graph.append(",".join(v) + chain_end)

    # баннер: картинка и/или текстовая плашка
    banner = dict(banner_cfg or {})
    use_banner = bool(opt.get("banner", banner.get("enabled"))) and (
        (banner.get("image") and Path(banner["image"]).exists()) or banner.get("text", "").strip())
    inputs = ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src)]
    music = _pick_music(clip_id) if opt.get("music") else None
    music_idx = None
    if music:
        music_idx = inputs.count("-i")
        inputs += ["-stream_loop", "-1", "-i", str(music)]
    banner_idx = None
    banner_img_h = 0
    if use_banner and banner.get("image") and Path(banner["image"]).exists():
        size = _image_size(Path(banner["image"]))
        if size:
            bw = int(OUT_W * float(banner.get("image_width", 0.45))) // 2 * 2
            banner_img_h = int(bw * size[1] / max(1, size[0])) // 2 * 2
            banner_idx = inputs.count("-i")
            inputs += ["-loop", "1", "-framerate", str(FPS), "-i", str(banner["image"])]

    pre: list[str] = []
    zoom = float(opt.get("zoom_amount", 1.08))
    if opt.get("dynamic_zoom") and zoom > 1.001:
        # зум-«пробивка» на каждой второй склейке; если склеек нет — медленный наезд
        if multi:
            parts = []
            for k, (a, b) in enumerate(segs):
                if k % 2 == 1:
                    s0, s1 = tm(a), tm(b)
                    parts.append(f"between(in,{int(s0 * FPS)},{int(s1 * FPS)})")
            zexpr = f"if({'+'.join(parts)},{zoom:.3f},1)" if parts else "1"
        else:
            frames = max(1, int(out_dur * FPS))
            zexpr = f"1+{zoom - 1:.4f}*in/{frames}"
        pre.append(f"zoompan=z='{zexpr}':x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*0.42':d=1:s={OUT_W}x{OUT_H}:fps={FPS}")
    color = COLOR_FILTERS.get(opt.get("color", "vivid") if opt.get("color_grade", True) else "none", "")
    if color:
        pre.append(color)
    cur = "[vbase]"
    if pre:
        graph.append(cur + ",".join(pre) + "[vcol]")
        cur = "[vcol]"
    pos = float(banner.get("position", 0.12))
    if banner_idx is not None:
        a, b = banner_window(banner, out_dur)
        y_top = max(0, int(OUT_H * pos - banner_img_h / 2))
        bchain = [f"[{banner_idx}:v]scale={bw}:{banner_img_h}:flags=lanczos,format=rgba",
                  f"colorchannelmixer=aa={float(banner.get('opacity', 1.0)):.2f}"]
        if banner.get("show") != "always":
            bchain.append(f"fade=t=in:st={a:.2f}:d=0.3:alpha=1,fade=t=out:st={max(a, b - 0.3):.2f}:d=0.3:alpha=1")
        graph.append(",".join(bchain) + "[bn]")
        graph.append(f"{cur}[bn]overlay=x=(W-w)/2:y={y_top}:shortest=1:enable='between(t,{a:.2f},{b:.2f})'[vban]")
        cur = "[vban]"
    post: list[str] = []
    if opt.get("transitions", True):
        post.append(f"fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.0, out_dur - 0.35):.2f}:d=0.35")
    want_subs = sub_style.get("enabled", True) and out_words
    banner_text = use_banner and banner.get("text", "").strip()
    if want_subs or banner_text:
        style = dict(sub_style)
        style["animation"] = opt.get("sub_animation", style.get("animation", "pop"))
        text_y = pos + ((banner_img_h / 2 + 70) / OUT_H if banner_idx is not None else 0)
        build_ass(out_words if want_subs else [], work / "subs.ass", style, keywords, out_dur,
                  banner=banner if banner_text else None, banner_y=min(0.95, text_y))
        fonts = work / "fonts"
        fonts.mkdir(exist_ok=True)
        for d in font_dirs():
            for f in d.iterdir():
                if f.suffix.lower() in (".ttf", ".otf"):
                    shutil.copy2(f, fonts / f.name)
        post.append("ass=subs.ass:fontsdir=fonts")
    post.append("format=yuv420p")
    graph.append(cur + ",".join(post) + "[vout]")

    # 5. звук (с озвучкой: оригинал тихим фоном + новая дорожка)
    src_a = "[0:a]aresample=48000"
    if dub_audio is not None:
        dub_idx = inputs.count("-i")
        inputs += ["-i", str(dub_audio)]
        if info.has_audio:
            graph.append(f"[0:a]aresample=48000,volume={orig_volume:.3f}[orig]")
            graph.append(f"[{dub_idx}:a]aresample=48000,apad[dubp]")
            graph.append("[orig][dubp]amix=inputs=2:duration=first:normalize=0[amixed]")
            src_a = "[amixed]anull"
        else:
            src_a = f"[{dub_idx}:a]aresample=48000"
    if info.has_audio or dub_audio is not None:
        a = [src_a]
        if multi:
            a.append(f"aselect='{sel}',asetpts=N/SR/TB")
        if opt.get("enhance_audio", True):
            a.append("highpass=f=80,afftdn=nf=-25,acompressor=threshold=-20dB:ratio=3:attack=5:release=150,"
                     "loudnorm=I=-14:TP=-1.5:LRA=11")
        if opt.get("transitions", True):
            a.append(f"afade=t=in:st=0:d=0.15,afade=t=out:st={max(0.0, out_dur - 0.3):.2f}:d=0.3")
        voice = ",".join(a)
    else:
        voice = f"anullsrc=r=48000:cl=stereo,atrim=0:{out_dur:.3f}"
    if music:
        vol = float(opt.get("music_volume", 0.10))
        graph.append(voice + ",asplit=2[voice][sc]")
        graph.append(f"[{music_idx}:a]aresample=48000,volume={vol:.3f},atrim=0:{out_dur:.3f},"
                     f"afade=t=out:st={max(0.0, out_dur - 1.0):.2f}:d=1[mus]")
        graph.append("[mus][sc]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=350[duck]")
        graph.append("[voice][duck]amix=inputs=2:duration=first:normalize=0[aout]")
    else:
        graph.append(voice + "[aout]")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = work / "out.mp4"
    args = [*inputs, "-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]",
            "-t", f"{out_dur:.3f}", "-r", str(FPS),
            "-c:v", "libx264", "-preset", str(opt.get("encoder_preset", "medium")), "-crf", str(opt.get("crf", 20)),
            "-profile:v", "high", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", "out.mp4"]
    run_ffmpeg(args, duration=out_dur, progress=step(0.1, 0.97), cancel=cancel, cwd=work)
    shutil.move(str(tmp_out), out_path)
    thumb = out_path.with_suffix(".jpg")
    extract_frame(out_path, min(1.0, out_dur / 3), thumb)
    shutil.rmtree(work, ignore_errors=True)
    if progress:
        progress(1.0)
    return {"duration": out_dur, "layout": layout, "faces": track["faces"], "segments": len(segs),
            "thumb": str(thumb) if thumb.exists() else "", "hash": file_hash(out_path),
            "music": music.name if music else ""}
