"""Клиент TikTok API: токены, профиль, Content Posting API (Direct Post и черновики), статистика.

Важные ограничения TikTok (честно):
* Пока ваше приложение не прошло проверку (audit) TikTok, Direct Post публикует ролики
  только с видимостью «Только я» (SELF_ONLY). После одобрения доступны публичные посты.
* У TikTok есть лимиты: около 6 запросов на публикацию в минуту на аккаунт и дневной лимит
  постов через API на одного автора (точное число TikTok возвращает в ошибке).
* Режим «Черновик» (inbox) отправляет видео в уведомления TikTok — завершить публикацию
  нужно вручную в приложении TikTok.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import requests

from app.config import get_secret, set_secret
from database.db import db, now_iso
from tiktok.oauth import client_key, redirect_uri
from video_processing.ffmpeg import CancelledError

log = logging.getLogger(__name__)

API = "https://open.tiktokapis.com"
MB = 1024 * 1024

ERRORS_RU = {
    "access_token_invalid": "Токен недействителен — переподключите аккаунт",
    "scope_not_authorized": "Аккаунт не дал нужных разрешений — переподключите и разрешите публикацию",
    "rate_limit_exceeded": "Слишком много запросов к TikTok — попробуем позже",
    "spam_risk_too_many_posts": "TikTok: достигнут дневной лимит публикаций для аккаунта",
    "spam_risk_user_banned_from_posting": "TikTok запретил этому аккаунту публикации",
    "reached_active_user_cap": "Достигнут дневной лимит активных пользователей приложения",
    "unaudited_client_can_only_post_to_private_accounts":
        "Приложение не прошло проверку TikTok: можно публиковать только как «Только я». "
        "Поставьте приватность SELF_ONLY или пройдите audit в кабинете разработчика",
    "url_ownership_unverified": "Домен не подтверждён",
    "privacy_level_option_mismatch": "Выбранная приватность недоступна для этого аккаунта",
    "spam_risk": "TikTok посчитал публикацию подозрительной — попробуйте позже",
    "invalid_params": "Неверные параметры запроса",
}


class TikTokError(RuntimeError):
    def __init__(self, code: str, message: str = "", http_status: int = 0):
        self.code = code
        self.http_status = http_status
        super().__init__(ERRORS_RU.get(code) or message or code)


def _secret_name(account_id: int) -> str:
    return f"tiktok_tokens_{account_id}"


def load_tokens(account_id: int) -> dict | None:
    raw = get_secret(_secret_name(account_id))
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def save_tokens(account_id: int, tokens: dict | None) -> None:
    if not set_secret(_secret_name(account_id), json.dumps(tokens) if tokens else ""):
        raise TikTokError("storage", "Защищённое хранилище Windows недоступно — токены не сохранены")


def _session(proxy: str = "") -> requests.Session:
    s = requests.Session()
    if proxy:
        # статический прокси/интерфейс, заданный пользователем для этого аккаунта (без ротации)
        s.proxies = {"http": proxy, "https": proxy}
    s.headers["User-Agent"] = "AIClipsStudio/1.0"
    return s


def _check(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        raise TikTokError("http", f"TikTok ответил {resp.status_code}: {resp.text[:200]}", resp.status_code)
    err = data.get("error")
    if isinstance(err, dict) and err.get("code") not in (None, "ok"):
        raise TikTokError(err.get("code", "error"), err.get("message", ""), resp.status_code)
    if "error" in data and isinstance(err, str):  # формат ответа oauth
        raise TikTokError(err, data.get("error_description", ""), resp.status_code)
    if resp.status_code >= 400:
        raise TikTokError("http", f"HTTP {resp.status_code}", resp.status_code)
    return data


def _token_request(payload: dict, proxy: str = "") -> dict:
    secret = get_secret("tiktok_client_secret")
    if not secret:
        raise TikTokError("config", "Не указан Client Secret TikTok-приложения (Настройки → TikTok)")
    payload = {"client_key": client_key(), "client_secret": secret, **payload}
    r = _session(proxy).post(f"{API}/v2/oauth/token/", data=payload, timeout=30,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
    data = _check(r)
    now = datetime.now(timezone.utc)
    data["expires_at"] = (now + timedelta(seconds=int(data.get("expires_in", 86400)) - 120)).isoformat()
    data["refresh_expires_at"] = (now + timedelta(seconds=int(data.get("refresh_expires_in", 31536000)))).isoformat()
    return data


def exchange_code(account_id: int, code: str, verifier: str, proxy: str = "") -> dict:
    tokens = _token_request({"code": code, "grant_type": "authorization_code",
                             "redirect_uri": redirect_uri(), "code_verifier": verifier}, proxy)
    save_tokens(account_id, tokens)
    return tokens


class TikTokClient:
    _locks: dict[int, threading.Lock] = {}

    def __init__(self, account_id: int):
        self.account_id = account_id
        acc = db.get("accounts", account_id) or {}
        self.proxy = acc.get("proxy") or ""
        self.s = _session(self.proxy)
        self._lock = self._locks.setdefault(account_id, threading.Lock())

    # ---- токены ----
    def access_token(self) -> str:
        with self._lock:
            t = load_tokens(self.account_id)
            if not t:
                raise TikTokError("not_connected", "Аккаунт не подключён")
            if datetime.fromisoformat(t["expires_at"]) <= datetime.now(timezone.utc):
                if datetime.fromisoformat(t.get("refresh_expires_at", "2000-01-01T00:00:00+00:00")) <= datetime.now(timezone.utc):
                    raise TikTokError("access_token_invalid")
                log.info("Обновляю токен аккаунта %s", self.account_id)
                new = _token_request({"grant_type": "refresh_token", "refresh_token": t["refresh_token"]}, self.proxy)
                save_tokens(self.account_id, new)
                t = new
            return t["access_token"]

    def _h(self, json_body: bool = True) -> dict:
        h = {"Authorization": f"Bearer {self.access_token()}"}
        if json_body:
            h["Content-Type"] = "application/json; charset=UTF-8"
        return h

    def revoke(self) -> None:
        t = load_tokens(self.account_id)
        if t:
            try:
                self.s.post(f"{API}/v2/oauth/revoke/", timeout=20, data={
                    "client_key": client_key(), "client_secret": get_secret("tiktok_client_secret"),
                    "token": t["access_token"]})
            except Exception:
                log.warning("Не удалось отозвать токен", exc_info=True)
        save_tokens(self.account_id, None)

    # ---- профиль ----
    def user_info(self) -> dict:
        fields = "open_id,union_id,avatar_url,display_name,username,follower_count,likes_count,video_count"
        r = self.s.get(f"{API}/v2/user/info/", params={"fields": fields}, headers=self._h(False), timeout=30)
        try:
            return _check(r).get("data", {}).get("user", {})
        except TikTokError as e:
            if e.code == "scope_not_authorized":  # нет stats/profile — берём базовые поля
                r = self.s.get(f"{API}/v2/user/info/", params={"fields": "open_id,avatar_url,display_name"},
                               headers=self._h(False), timeout=30)
                return _check(r).get("data", {}).get("user", {})
            raise

    def creator_info(self) -> dict:
        r = self.s.post(f"{API}/v2/post/publish/creator_info/query/", headers=self._h(), json={}, timeout=30)
        return _check(r).get("data", {})

    # ---- публикация ----
    @staticmethod
    def _chunks(size: int) -> tuple[int, int]:
        if size <= 64 * MB:
            return size, 1
        chunk = 10 * MB
        return chunk, max(1, math.floor(size / chunk))

    def init_upload(self, video: Path, *, mode: str, caption: str, privacy: str,
                    disable_comment: bool, disable_duet: bool, disable_stitch: bool, is_aigc: bool) -> dict:
        size = video.stat().st_size
        chunk, count = self._chunks(size)
        source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
        if mode == "inbox":
            url = f"{API}/v2/post/publish/inbox/video/init/"
            body = {"source_info": source}
        else:
            url = f"{API}/v2/post/publish/video/init/"
            body = {"post_info": {
                "title": caption[:2200], "privacy_level": privacy,
                "disable_comment": disable_comment, "disable_duet": disable_duet, "disable_stitch": disable_stitch,
                "video_cover_timestamp_ms": 1000, "brand_content_toggle": False, "brand_organic_toggle": False,
                "is_aigc": is_aigc,
            }, "source_info": source}
        r = self.s.post(url, headers=self._h(), json=body, timeout=60)
        data = _check(r).get("data", {})
        data.update({"chunk": chunk, "count": count, "size": size})
        return data

    def upload_file(self, upload_url: str, video: Path, chunk: int, count: int,
                    progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> None:
        size = video.stat().st_size
        with video.open("rb") as f:
            for i in range(count):
                if cancel is not None and cancel.is_set():
                    raise CancelledError()
                start = i * chunk
                end = size - 1 if i == count - 1 else start + chunk - 1
                f.seek(start)
                data = f.read(end - start + 1)
                for attempt in range(4):
                    try:
                        r = self.s.put(upload_url, data=data, timeout=300, headers={
                            "Content-Type": "video/mp4", "Content-Length": str(len(data)),
                            "Content-Range": f"bytes {start}-{end}/{size}"})
                        if r.status_code in (200, 201, 206):
                            break
                        raise TikTokError("upload", f"Загрузка части {i + 1}: HTTP {r.status_code}", r.status_code)
                    except (requests.RequestException, TikTokError):
                        if attempt == 3:
                            raise
                        time.sleep(3 * (attempt + 1))
                if progress:
                    progress((i + 1) / count)

    def fetch_status(self, publish_id: str) -> dict:
        r = self.s.post(f"{API}/v2/post/publish/status/fetch/", headers=self._h(), json={"publish_id": publish_id},
                        timeout=30)
        return _check(r).get("data", {})

    def video_stats(self, video_ids: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(video_ids), 20):
            r = self.s.post(f"{API}/v2/video/query/",
                            params={"fields": "id,title,view_count,like_count,comment_count,share_count,create_time"},
                            headers=self._h(), json={"filters": {"video_ids": video_ids[i:i + 20]}}, timeout=30)
            out += _check(r).get("data", {}).get("videos", [])
        return out


def refresh_account(account_id: int) -> dict:
    """Проверка аккаунта: токен, профиль, доступность публикации."""
    c = TikTokClient(account_id)
    info = c.user_info()
    upd = {"open_id": info.get("open_id"), "display_name": info.get("display_name"),
           "username": info.get("username", ""), "avatar_url": info.get("avatar_url", ""),
           "followers": info.get("follower_count", 0) or 0, "likes": info.get("likes_count", 0) or 0,
           "video_count": info.get("video_count", 0) or 0, "connected": 1, "last_check": now_iso()}
    status = "ok"
    try:
        ci = c.creator_info()
        upd["status"] = json.dumps({"privacy_options": ci.get("privacy_level_options", []),
                                    "max_duration": ci.get("max_video_post_duration_sec"),
                                    "comment_disabled": ci.get("comment_disabled"),
                                    "nickname": ci.get("creator_nickname"), "state": "ok"}, ensure_ascii=False)
    except TikTokError as e:
        status = str(e)
        upd["status"] = json.dumps({"state": "error", "message": status}, ensure_ascii=False)
    db.update("accounts", account_id, upd)
    return {"info": info, "status": status}
