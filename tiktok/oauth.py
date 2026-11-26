"""Официальная авторизация TikTok (Login Kit for Desktop, OAuth 2.0 + PKCE).

Как это работает:
1. Программа открывает в браузере страницу входа TikTok.
2. Вы входите в нужный аккаунт и разрешаете доступ.
3. TikTok перенаправляет на http://localhost:<порт>/callback/ — программа ловит код
   и меняет его на токены. Токены хранятся в защищённом хранилище Windows.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import logging
import secrets
import threading
import urllib.parse
import webbrowser

from app.config import get_secret, settings

log = logging.getLogger(__name__)

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
SCOPES = ["user.info.basic", "user.info.profile", "user.info.stats", "video.publish", "video.upload", "video.list"]


class OAuthError(RuntimeError):
    pass


def redirect_uri() -> str:
    port = int(settings.get("tiktok", "redirect_port"))
    path = settings.get("tiktok", "redirect_path") or "/callback/"
    return f"http://localhost:{port}{path}"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode()).digest()
    if settings.get("tiktok", "pkce") == "base64url":
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    else:  # TikTok desktop: SHA256 в шестнадцатеричном виде
        challenge = digest.hex()
    return verifier, challenge


def client_key() -> str:
    return (settings.get("tiktok", "client_key") or get_secret("tiktok_client_key") or "").strip()


def authorize(timeout: int = 300, scopes: list[str] | None = None) -> tuple[str, str]:
    """Открывает браузер и ждёт код. Возвращает (code, code_verifier)."""
    key = client_key()
    if not key:
        raise OAuthError("Не указан Client Key TikTok-приложения (Настройки → TikTok)")
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    params = {
        "client_key": key,
        "scope": ",".join(scopes or SCOPES),
        "response_type": "code",
        "redirect_uri": redirect_uri(),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "disable_auto_auth": "1",   # всегда показывать выбор аккаунта — важно для 4 аккаунтов
    }
    result: dict = {}
    done = threading.Event()
    expected_path = urllib.parse.urlparse(redirect_uri()).path

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.rstrip("/") != expected_path.rstrip("/"):
                self.send_response(404)
                self.end_headers()
                return
            q = dict(urllib.parse.parse_qsl(parsed.query))
            result.update(q)
            ok = "code" in q and q.get("state") == state
            body = ("<h2>Готово! Аккаунт подключён — вернитесь в AI Clips Studio.</h2>" if ok else
                    f"<h2>Ошибка авторизации: {q.get('error_description') or q.get('error') or 'нет кода'}</h2>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<html><body style='font-family:sans-serif;background:#0d0d10;color:#eee;"
                             f"padding:40px'>{body}</body></html>".encode())
            done.set()

        def log_message(self, *a):  # тишина в консоли
            pass

    port = int(settings.get("tiktok", "redirect_port"))
    try:
        server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        raise OAuthError(f"Порт {port} занят. Укажите другой порт в Настройках → TikTok "
                         f"(и тот же адрес в кабинете разработчика TikTok)") from e
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        webbrowser.open(AUTH_URL + "?" + urllib.parse.urlencode(params))
        if not done.wait(timeout):
            raise OAuthError("Время ожидания входа в TikTok истекло")
    finally:
        server.shutdown()
        server.server_close()
    if result.get("state") != state:
        raise OAuthError("Неверный параметр state — попробуйте ещё раз")
    if "code" not in result:
        raise OAuthError(result.get("error_description") or result.get("error") or "TikTok не вернул код")
    return urllib.parse.unquote(result["code"]), verifier
