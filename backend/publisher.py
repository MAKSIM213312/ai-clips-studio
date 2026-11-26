"""Публикация в TikTok и планировщик автопубликации для четырёх аккаунтов."""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import settings
from app.paths import PUBLISHED_DIR
from backend.jobs import JobContext, jobs
from database.db import db, now_iso
from tiktok.api import TikTokClient, TikTokError, load_tokens, refresh_account

log = logging.getLogger(__name__)

_last_init: dict[int, float] = {}
SLOT_GRACE = timedelta(hours=2)   # пропущенный слот публикуется, если программа включилась в течение 2 часов


def caption_for(clip: dict) -> str:
    tags = " ".join("#" + t for t in (clip.get("hashtags") or []))
    parts = [clip.get("title") or "", clip.get("description") or "", tags]
    return "\n\n".join(p for p in parts if p).strip()[:2200]


def account_status(acc: dict) -> dict:
    try:
        return json.loads(acc.get("status") or "{}")
    except Exception:
        return {}


def schedule_slots(acc: dict, day_local: datetime) -> list[datetime]:
    """Время публикаций аккаунта на заданный день (в его часовом поясе)."""
    tz = ZoneInfo(acc.get("timezone") or "Europe/Kyiv")
    times = [t for t in (acc.get("times") or []) if isinstance(t, str) and ":" in t]
    per_day = max(0, int(acc.get("per_day") or 0))
    interval = max(10, int(acc.get("min_interval") or 120))
    base = day_local.replace(tzinfo=tz, second=0, microsecond=0)
    slots = []
    for t in sorted(times):
        h, m = (int(x) for x in t.split(":")[:2])
        slots.append(base.replace(hour=h, minute=m))
    while len(slots) < per_day:
        nxt = (slots[-1] + timedelta(minutes=interval)) if slots else base.replace(hour=10, minute=0)
        if nxt.date() != base.date():
            break
        slots.append(nxt)
    return slots[:per_day]


def _published_hashes(account_id: int) -> set[str]:
    rows = db.query("""SELECT c.file_hash FROM posts p JOIN clips c ON c.id=p.clip_id
                       WHERE p.account_id=? AND p.status IN ('published','inbox','uploading','processing')""",
                    (account_id,))
    return {r["file_hash"] for r in rows if r["file_hash"]}


def _pick_clip(account_id: int) -> dict | None:
    """Лучший готовый клип, который ещё нигде не публиковался и не стоит в очереди."""
    return db.one("""SELECT * FROM clips c WHERE c.status='rendered' AND c.path IS NOT NULL
                     AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.clip_id=c.id AND p.status!='cancelled')
                     ORDER BY c.score DESC, c.id LIMIT 1""")


def create_post(clip_id: int, account_id: int, *, scheduled_at: datetime | None = None, slot_key: str | None = None,
                approve: bool | None = None) -> int:
    acc = db.get("accounts", account_id)
    clip = db.get("clips", clip_id)
    status = "queued" if (approve if approve is not None else acc.get("mode") == "auto") else "awaiting_approval"
    return db.insert("posts", {
        "clip_id": clip_id, "account_id": account_id, "status": status,
        "scheduled_at": scheduled_at.astimezone(timezone.utc).isoformat() if scheduled_at else None,
        "slot_key": slot_key, "caption": caption_for(clip),
        "privacy": acc.get("privacy") or settings.get("tiktok", "default_privacy"),
        "created_at": now_iso()})


def auto_assign(clip_id: int) -> None:
    """Сразу после рендера: клип ставится в очередь аккаунта с самой короткой очередью."""
    accs = db.query("SELECT * FROM accounts WHERE connected=1 AND autopost=1")
    if not accs:
        return
    if db.one("SELECT id FROM posts WHERE clip_id=? AND status!='cancelled'", (clip_id,)):
        return
    counts = {a["id"]: db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status IN "
                                 "('queued','awaiting_approval') AND scheduled_at IS NULL", (a["id"],)) for a in accs}
    acc_id = min(counts, key=counts.get)
    create_post(clip_id, acc_id)


def scheduler_tick() -> None:
    """Вызывается раз в 30 секунд: заполняет слоты расписания и запускает публикации."""
    now_utc = datetime.now(timezone.utc)
    for acc in db.query("SELECT * FROM accounts WHERE connected=1 AND autopost=1"):
        try:
            tz = ZoneInfo(acc.get("timezone") or "Europe/Kyiv")
        except Exception:
            tz = ZoneInfo("UTC")
        now_local = now_utc.astimezone(tz)
        if now_local.weekday() not in (acc.get("days") or []):
            continue
        for slot in schedule_slots(acc, now_local.replace(tzinfo=None)):
            if not (slot <= now_local < slot + SLOT_GRACE):
                continue
            key = slot.strftime("%Y-%m-%d_%H:%M")
            if db.one("SELECT id FROM posts WHERE account_id=? AND slot_key=?", (acc["id"], key)):
                continue
            # 1) ручная очередь аккаунта без конкретного времени
            post = db.one("""SELECT * FROM posts WHERE account_id=? AND scheduled_at IS NULL AND slot_key IS NULL
                             AND status IN ('queued','awaiting_approval') ORDER BY id LIMIT 1""", (acc["id"],))
            if post:
                db.update("posts", post["id"], {"slot_key": key, "scheduled_at": slot.astimezone(timezone.utc).isoformat()})
                continue
            # 2) автоматически — лучший свободный клип
            clip = _pick_clip(acc["id"])
            if clip is None:
                db.notify("warning", f"{acc.get('display_name') or acc['label']}: нет готовых клипов для слота {key[-5:]}")
                db.insert("posts", {"clip_id": None, "account_id": acc["id"], "status": "cancelled", "slot_key": key,
                                    "error": "Нет готовых клипов", "created_at": now_iso()})
                continue
            create_post(clip["id"], acc["id"], scheduled_at=slot, slot_key=key)
    # запуск публикаций, время которых пришло
    for p in db.query("""SELECT p.* FROM posts p JOIN accounts a ON a.id=p.account_id
                         WHERE p.status='queued' AND a.connected=1
                         AND (p.scheduled_at IS NULL OR p.scheduled_at<=?)""", (now_utc.isoformat(),)):
        if p["scheduled_at"] is None and not p.get("slot_key"):
            continue  # ждёт слота расписания (или кнопки «Опубликовать сейчас»)
        jobs.enqueue("publish_post", p["id"])
    # статистика раз в 6 часов
    last = db.scalar("SELECT MAX(fetched_at) FROM stats")
    if db.scalar("SELECT COUNT(*) FROM posts WHERE status='published' AND post_id IS NOT NULL") and \
            (not last or datetime.fromisoformat(last) < now_utc - timedelta(hours=6)):
        jobs.enqueue("fetch_stats", 0)


def publish_now(post_id: int) -> int:
    db.update("posts", post_id, {"status": "queued", "scheduled_at": now_iso(), "error": None})
    return jobs.enqueue("publish_post", post_id)


def job_publish_post(ctx: JobContext) -> None:
    post = db.get("posts", ctx.ref_id)
    if not post or post["status"] not in ("queued", "failed"):
        return
    acc = db.get("accounts", post["account_id"])
    clip = db.get("clips", post["clip_id"])
    if not clip or not clip.get("path") or not Path(clip["path"]).exists():
        db.update("posts", post["id"], {"status": "failed", "error": "Файл клипа не найден"})
        return
    if not acc or not acc["connected"] or not load_tokens(acc["id"]):
        db.update("posts", post["id"], {"status": "failed", "error": "Аккаунт не подключён"})
        return
    if clip.get("file_hash") and clip["file_hash"] in _published_hashes(acc["id"]) - {None}:
        db.update("posts", post["id"], {"status": "failed", "error": "Дубликат: этот ролик уже опубликован в аккаунте"})
        return
    name = acc.get("display_name") or acc["label"]
    client = TikTokClient(acc["id"])
    db.update("posts", post["id"], {"status": "uploading", "attempts": (post.get("attempts") or 0) + 1, "error": None})
    try:
        ctx.progress(0.02, f"{name}: проверка аккаунта…")
        mode = acc.get("post_mode") or settings.get("tiktok", "mode")
        privacy = post.get("privacy") or acc.get("privacy") or "SELF_ONLY"
        if mode != "inbox":
            ci = client.creator_info()
            opts = ci.get("privacy_level_options") or []
            if opts and privacy not in opts:
                raise TikTokError("privacy_level_option_mismatch",
                                  f"Приватность {privacy} недоступна. Доступно: {', '.join(opts)}")
            maxd = ci.get("max_video_post_duration_sec")
            if maxd and (clip.get("rendered_duration") or 0) > maxd:
                raise TikTokError("duration", f"Ролик длиннее разрешённого аккаунту ({maxd} с)")
        # не больше 6 запросов в минуту на аккаунт
        wait = 12 - (time.monotonic() - _last_init.get(acc["id"], 0))
        if wait > 0:
            time.sleep(wait)
        _last_init[acc["id"]] = time.monotonic()
        ctx.progress(0.05, f"{name}: загрузка видео…")
        init = client.init_upload(Path(clip["path"]), mode=mode, caption=post.get("caption") or caption_for(clip),
                                  privacy=privacy, disable_comment=bool(acc.get("disable_comment")),
                                  disable_duet=bool(acc.get("disable_duet")),
                                  disable_stitch=bool(acc.get("disable_stitch")), is_aigc=bool(acc.get("is_aigc")))
        db.update("posts", post["id"], {"publish_id": init.get("publish_id")})
        client.upload_file(init["upload_url"], Path(clip["path"]), init["chunk"], init["count"],
                           progress=lambda p: ctx.progress(0.05 + 0.75 * p, f"{name}: загрузка {int(p * 100)}%"),
                           cancel=ctx.cancel)
        db.update("posts", post["id"], {"status": "processing"})
        ctx.progress(0.82, f"{name}: TikTok обрабатывает видео…")
        deadline = time.monotonic() + 15 * 60
        while time.monotonic() < deadline:
            ctx.check()
            st = client.fetch_status(init["publish_id"])
            s = st.get("status")
            if s == "PUBLISH_COMPLETE":
                ids = st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or []
                db.update("posts", post["id"], {"status": "published", "published_at": now_iso(),
                                                "post_id": str(ids[0]) if ids else None})
                _archive(clip, acc)
                db.notify("success", f"{name}: ролик «{clip['title'][:50]}» опубликован")
                return
            if s == "SEND_TO_USER_INBOX":
                db.update("posts", post["id"], {"status": "inbox", "published_at": now_iso()})
                _archive(clip, acc)
                db.notify("info", f"{name}: ролик отправлен в черновики TikTok — откройте приложение TikTok "
                                  f"и завершите публикацию")
                return
            if s == "FAILED":
                raise TikTokError(st.get("fail_reason") or "failed", f"TikTok отклонил видео: {st.get('fail_reason')}")
            time.sleep(5)
        raise TikTokError("timeout", "TikTok слишком долго обрабатывает видео — проверьте статус позже")
    except TikTokError as e:
        db.update("posts", post["id"], {"status": "failed", "error": str(e)})
        db.notify("error", f"{name}: {e}")
        if e.code in ("access_token_invalid", "not_connected"):
            db.update("accounts", acc["id"], {"connected": 0})
        if e.code in ("rate_limit_exceeded",):
            db.update("posts", post["id"], {"status": "queued",
                                            "scheduled_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()})
    except Exception as e:
        db.update("posts", post["id"], {"status": "failed", "error": str(e)[:500]})
        raise


def _archive(clip: dict, acc: dict) -> None:
    """Копия опубликованного ролика в videos/published/<аккаунт>/."""
    try:
        dst_dir = PUBLISHED_DIR / f"account_{acc['id']}"
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / Path(clip["path"]).name
        if not dst.exists():
            try:
                os.link(clip["path"], dst)
            except OSError:
                shutil.copy2(clip["path"], dst)
    except Exception:
        log.warning("Не удалось скопировать в published", exc_info=True)


def job_refresh_account(ctx: JobContext) -> None:
    ctx.progress(0.1, "Проверка аккаунта…")
    try:
        refresh_account(ctx.ref_id)
    except TikTokError as e:
        db.update("accounts", ctx.ref_id, {"status": json.dumps({"state": "error", "message": str(e)}, ensure_ascii=False),
                                           "last_check": now_iso()})
        if e.code in ("access_token_invalid", "not_connected"):
            db.update("accounts", ctx.ref_id, {"connected": 0})
        raise


def job_fetch_stats(ctx: JobContext) -> None:
    rows = db.query("SELECT * FROM posts WHERE status='published' AND post_id IS NOT NULL")
    by_acc: dict[int, list[dict]] = {}
    for r in rows:
        by_acc.setdefault(r["account_id"], []).append(r)
    for i, (acc_id, posts) in enumerate(by_acc.items()):
        ctx.progress(i / max(1, len(by_acc)), "Загрузка статистики TikTok…")
        try:
            client = TikTokClient(acc_id)
            vids = {str(v["id"]): v for v in client.video_stats([p["post_id"] for p in posts])}
            for p in posts:
                v = vids.get(str(p["post_id"]))
                if v:
                    db.insert("stats", {"post_id": p["id"], "views": v.get("view_count", 0),
                                        "likes": v.get("like_count", 0), "comments": v.get("comment_count", 0),
                                        "shares": v.get("share_count", 0), "fetched_at": now_iso()})
            refresh_account(acc_id)
        except TikTokError as e:
            log.warning("Статистика аккаунта %s: %s", acc_id, e)


def connect_account(account_id: int, on_done) -> None:
    """Подключение аккаунта (в отдельном потоке, т.к. ждёт входа в браузере)."""
    from tiktok.api import exchange_code  # noqa: WPS433
    from tiktok.oauth import authorize  # noqa: WPS433

    def run():
        try:
            acc = db.get("accounts", account_id)
            code, verifier = authorize()
            exchange_code(account_id, code, verifier, acc.get("proxy") or "")
            res = refresh_account(account_id)
            open_id = res["info"].get("open_id")
            dup = db.one("SELECT id FROM accounts WHERE open_id=? AND id!=? AND connected=1", (open_id, account_id))
            if dup:
                on_done(False, f"Этот TikTok-аккаунт уже подключён в слоте {dup['id']}. "
                               f"При входе выберите другой аккаунт.")
                from tiktok.api import save_tokens  # noqa: WPS433
                save_tokens(account_id, None)
                db.update("accounts", account_id, {"connected": 0, "open_id": None})
                return
            on_done(True, res["info"].get("display_name") or "Аккаунт подключён")
        except Exception as e:
            log.exception("Подключение аккаунта")
            on_done(False, str(e))

    threading.Thread(target=run, daemon=True).start()


def disconnect_account(account_id: int) -> None:
    try:
        TikTokClient(account_id).revoke()
    finally:
        db.update("accounts", account_id, {"connected": 0, "open_id": None, "display_name": None, "username": None,
                                           "avatar_url": None, "autopost": 0, "status": None})


jobs.register("publish_post", job_publish_post)
jobs.register("refresh_account", job_refresh_account)
jobs.register("fetch_stats", job_fetch_stats)
