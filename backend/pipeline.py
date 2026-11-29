"""Полный цикл обработки: получение видео → распознавание речи → AI-анализ → нарезка и монтаж.

Каждый этап сохраняет результат на диск, поэтому после перезапуска
обработка продолжается с того места, где остановилась.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path

from ai.analyzer import analyze
from app.config import settings
from app.paths import CLIPS_DIR
from backend.jobs import JobContext, jobs
from database.db import db
from subtitles.transcribe import load_transcript, transcribe, words_between
from video_processing.ffmpeg import CancelledError, FFmpegError, MediaInfo, audio_energy, probe
from video_processing.source import (SourceError, check_free_space, download_url, import_file, url_info,
                                     video_dir)

log = logging.getLogger(__name__)


def _slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^\w\s-]", "", text or "", flags=re.U).strip().lower()
    s = re.sub(r"[\s_-]+", "_", s)
    return s[:n] or "clip"


def transcript_path(video_id: int) -> Path:
    return video_dir(video_id) / "transcript.json"


def energy_path(video_id: int) -> Path:
    return video_dir(video_id) / "energy.json"


def media_info(v: dict) -> MediaInfo:
    return MediaInfo(v["duration"], v["width"], v["height"], v["fps"] or 30, bool(v["has_audio"]), v["size"])


def add_video(source: str, options: dict) -> int:
    """Регистрирует новое видео и ставит обработку в очередь."""
    from video_processing.source import is_url  # noqa: WPS433
    if is_url(source):
        vid = db.add_video(title=source, source_type="url", source_url=source.strip(), status="queued",
                           stage="", options=options)
    else:
        p = Path(source)
        vid = db.add_video(title=p.stem, source_type="file", source_url=str(p), status="queued", stage="",
                           size=p.stat().st_size if p.exists() else 0, options=options)
    jobs.enqueue("process_video", vid)
    return vid


def _set(vid: int, ctx: JobContext, status: str, p: float, msg: str) -> None:
    db.update_video(vid, status=status, progress=p)
    ctx.progress(p, msg)


def process_video(ctx: JobContext) -> None:
    vid = ctx.ref_id
    v = db.get("videos", vid)
    if not v:
        return
    opts = v.get("options") or {}
    st = settings
    try:
        # ---------- 1. получение ----------
        if not v["path"] or not Path(v["path"]).exists():
            min_free = float(st.get("storage", "min_free_gb"))
            if v["source_type"] == "url":
                _set(vid, ctx, "downloading", 0.01, "Получаю информацию о видео…")
                try:
                    meta = url_info(v["source_url"])
                    db.update_video(vid, title=meta["title"])
                    check_free_space(video_dir(vid), int(meta.get("filesize") or 0), min_free)
                except SourceError:
                    raise
                except Exception:
                    log.warning("Не удалось получить метаданные ссылки", exc_info=True)
                _set(vid, ctx, "downloading", 0.02, "Скачиваю видео…")
                path, meta = download_url(v["source_url"], vid,
                                          progress=lambda p: _set(vid, ctx, "downloading", 0.02 + 0.08 * p,
                                                                  f"Скачивание {int(p * 100)}%"),
                                          cancel=ctx.cancel)
                db.update_video(vid, path=str(path), title=meta["title"])
            else:
                src = Path(v["source_url"])
                check_free_space(video_dir(vid), src.stat().st_size if src.exists() else 0, min_free)
                _set(vid, ctx, "importing", 0.01, "Копирую файл…")
                path = import_file(src, vid, progress=lambda p: ctx.progress(0.01 + 0.07 * p, "Копирование файла…"),
                                   cancel=ctx.cancel)
                db.update_video(vid, path=str(path))
            v = db.get("videos", vid)

        # ---------- 2. проверка файла ----------
        ctx.check()
        _set(vid, ctx, "checking", 0.1, "Проверяю видео…")
        info = probe(v["path"])
        db.update_video(vid, duration=info.duration, width=info.width, height=info.height, fps=info.fps,
                        size=info.size, has_audio=int(info.has_audio))
        if not info.has_audio:
            raise FFmpegError("В видео нет звука — AI-нарезка работает по речи. Выберите видео со звуком.")
        v = db.get("videos", vid)

        # ---------- 3. громкость (эмоциональные пики) ----------
        ep = energy_path(vid)
        if not ep.exists():
            ctx.progress(0.11, "Анализ громкости…")
            energy = audio_energy(v["path"], cancel=ctx.cancel)
            ep.write_text(json.dumps(energy), encoding="utf-8")
        energy = json.loads(ep.read_text(encoding="utf-8"))

        # ---------- 4. распознавание речи ----------
        tp = transcript_path(vid)
        tr = load_transcript(tp)
        if tr is None:
            ws = st.section("whisper")
            lang = opts.get("language") or ws.get("language", "auto")
            _set(vid, ctx, "transcribing", 0.12, f"Распознаю речь (Whisper {ws['model']})… "
                                                 f"При первом запуске скачивается модель")
            tr = transcribe(v["path"], tp, model=ws["model"], device=ws["device"], language=lang,
                            duration=info.duration,
                            progress=lambda p: _set(vid, ctx, "transcribing", 0.12 + 0.43 * p,
                                                    f"Распознавание речи {int(p * 100)}%"),
                            cancel=ctx.cancel)
        db.update_video(vid, language=tr.get("language"))

        # ---------- 5. AI-анализ ----------
        existing = db.clips_for_video(vid)
        if not existing or ctx.params.get("reanalyze"):
            run_analysis(vid, ctx, energy=energy, transcript=tr)

        # ---------- 6. нарезка и монтаж ----------
        if opts.get("auto_render", st.get("clips", "auto_render")):
            render_all(vid, ctx, 0.62, 1.0)
        db.update_video(vid, status="done", progress=1.0, error=None, stage="done")
        db.notify("success", f"Видео «{db.get('videos', vid)['title'][:60]}» обработано")
    except CancelledError:
        db.update_video(vid, status="queued" if jobs.shutting_down else "cancelled")
        raise
    except Exception as e:
        db.update_video(vid, status="error", error=str(e)[:1000])
        db.notify("error", f"Ошибка обработки видео #{vid}: {str(e)[:200]}")
        raise


def run_analysis(vid: int, ctx: JobContext, energy=None, transcript=None) -> None:
    v = db.get("videos", vid)
    opts = v.get("options") or {}
    tr = transcript or load_transcript(transcript_path(vid))
    if tr is None:
        raise RuntimeError("Нет расшифровки — сначала обработайте видео")
    if energy is None and energy_path(vid).exists():
        energy = json.loads(energy_path(vid).read_text(encoding="utf-8"))
    target = int(opts.get("duration") or settings.get("clips", "target_duration"))
    max_clips = int(opts.get("max_clips") or settings.get("ai", "max_clips"))
    _set(vid, ctx, "analyzing", 0.56, "AI ищет самые интересные моменты…")
    ideas, mode = analyze(tr, title=v["title"], target=target, max_clips=max_clips,
                          min_score=int(settings.get("ai", "min_score")), energy=energy,
                          use_ai=settings.get("ai", "provider") == "claude", video_duration=v["duration"],
                          lang_override=(settings.get("dub", "target") or "en") if opts.get("dub", "off") != "off" else None,
                          cancel=ctx.cancel)
    # удаляем старые неопубликованные клипы этого видео
    for c in db.clips_for_video(vid):
        if not db.one("SELECT id FROM posts WHERE clip_id=? AND status IN ('published','inbox','uploading','processing')",
                      (c["id"],)):
            if c.get("path"):
                Path(c["path"]).unlink(missing_ok=True)
                Path(c["path"]).with_suffix(".jpg").unlink(missing_ok=True)
            db.delete("clips", c["id"])
    preset = opts.get("preset") or settings.get("clips", "preset")
    for idea in ideas:
        db.add_clip(video_id=vid, start=idea.start, end=idea.end, score=idea.score, title=idea.title,
                    description=idea.description, hashtags=idea.hashtags, keywords=idea.keywords, reason=idea.reason,
                    category=idea.category, hook=idea.hook, preset=preset, status="pending",
                    options={"analysis": mode})
    db.update_video(vid, stage="analyzed")
    if mode == "heuristic":
        db.notify("warning", "Анализ выполнен в быстром режиме без AI (нет ключа Claude). "
                             "Для лучшего качества добавьте ключ в Настройках.")
    if not ideas:
        db.notify("warning", f"В видео #{vid} не найдено подходящих моментов")


def render_all(vid: int, ctx: JobContext, p0: float, p1: float) -> None:
    clips = [c for c in db.clips_for_video(vid) if c["selected"] and c["status"] != "rendered"]
    for i, c in enumerate(clips):
        ctx.check()
        a = p0 + (p1 - p0) * i / max(1, len(clips))
        b = p0 + (p1 - p0) * (i + 1) / max(1, len(clips))
        db.update_video(vid, status="rendering")
        try:
            render_one(c["id"], ctx, a, b, label=f"Монтаж клипа {i + 1} из {len(clips)}")
        except CancelledError:
            raise
        except Exception as e:
            log.exception("Клип %s не собран", c["id"])
            db.update_clip(c["id"], status="failed", error=str(e)[:800])


def dub_mode_for(clip: dict, video: dict) -> str:
    """'off' | 'voice' (озвучка на английском) | 'subs' (английские субтитры)."""
    m = (clip.get("options") or {}).get("dub")
    if m is None:
        m = (video.get("options") or {}).get("dub", "off")
    return m or "off"


def render_one(clip_id: int, ctx: JobContext, p0: float = 0.0, p1: float = 1.0, label: str = "Монтаж клипа") -> None:
    c = db.get("clips", clip_id)
    v = db.get("videos", c["video_id"])
    if not v or not v.get("path") or not Path(v["path"]).exists():
        raise SourceError("Исходное видео не найдено — добавьте его заново")
    tr = load_transcript(transcript_path(v["id"])) or {"segments": []}
    words = c.get("words_override") or words_between(tr, c["start"], c["end"])
    out_dir = CLIPS_DIR / f"{v['id']:05d}"
    check_free_space(out_dir, 300 * 1024 * 1024, float(settings.get("storage", "min_free_gb")) / 2)
    out = out_dir / f"{clip_id:05d}_{_slug(c['title'])}.mp4"
    old = c.get("path")
    db.update_clip(clip_id, status="rendering", error=None)
    clip_opts = dict(c.get("options") or {})
    clip_opts.pop("analysis", None)
    clip_opts["preset"] = c.get("preset") or settings.get("clips", "preset")
    ctx.progress(p0, label)
    res = None
    dub_mode = dub_mode_for(c, v)
    dub_audio = None
    try:
        if dub_mode in ("voice", "subs"):
            from video_processing.dub import build as build_dub  # noqa: WPS433
            orig_words = words_between(tr, c["start"], c["end"])  # перевод — с распознанного оригинала
            dub_audio, words = build_dub(dub_mode, words_abs=orig_words, start=c["start"], end=c["end"],
                                         work=out_dir / f"dub_{clip_id:05d}", title=c.get("title") or v["title"],
                                         cancel=ctx.cancel,
                                         progress=lambda p: ctx.progress(p0 + (p1 - p0) * 0.3 * p,
                                                                         "Перевод и озвучка…"))
            p0 = p0 + (p1 - p0) * 0.3
        from video_processing.render import render_clip  # noqa: WPS433
        res = render_clip(src=Path(v["path"]), info=media_info(v), start=c["start"], end=c["end"], words_abs=words,
                          dub_audio=dub_audio, orig_volume=float(settings.get("dub", "original_volume")),
                          keywords=c.get("keywords") or [], out_path=out, options=clip_opts,
                          base=settings.section("editor"), sub_style=settings.section("subtitles"), clip_id=clip_id,
                          banner_cfg=settings.section("banner"),
                          progress=lambda p: ctx.progress(p0 + (p1 - p0) * p, label), cancel=ctx.cancel)
    except CancelledError:
        db.update_clip(clip_id, status="pending" if not old else "rendered")
        raise
    except Exception as e:
        db.update_clip(clip_id, status="failed", error=str(e)[:800])
        raise
    if old and old != str(out):
        Path(old).unlink(missing_ok=True)
        Path(old).with_suffix(".jpg").unlink(missing_ok=True)
    db.update_clip(clip_id, status="rendered", path=str(out), thumb=res["thumb"], rendered_duration=res["duration"],
                   file_hash=res["hash"], error=None)
    if (v.get("options") or {}).get("auto_queue", settings.get("clips", "auto_queue")):
        from backend.publisher import auto_assign  # noqa: WPS433
        auto_assign(clip_id)


# ---------- обработчики задач ----------

def job_render_clip(ctx: JobContext) -> None:
    render_one(ctx.ref_id, ctx)


def job_analyze_video(ctx: JobContext) -> None:
    run_analysis(ctx.ref_id, ctx)
    if ctx.params.get("render", True):
        render_all(ctx.ref_id, ctx, 0.62, 1.0)
    db.update_video(ctx.ref_id, status="done", progress=1.0)


def delete_video(vid: int, keep_clips: bool = False) -> None:
    jobs.cancel_for("process_video", vid)
    v = db.get("videos", vid)
    if not v:
        return
    if not keep_clips:
        shutil.rmtree(CLIPS_DIR / f"{vid:05d}", ignore_errors=True)
    shutil.rmtree(video_dir(vid), ignore_errors=True)
    db.delete("videos", vid)


jobs.register("process_video", process_video)
jobs.register("render_clip", job_render_clip)
jobs.register("analyze_video", job_analyze_video)
