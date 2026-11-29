"""Настройки программы.

* Обычные настройки — config/settings.json.
* Секреты (ключ Claude, секрет TikTok-приложения, токены аккаунтов) —
  в защищённом хранилище Windows (Credential Manager) через библиотеку keyring.
  Если keyring недоступен — переменные окружения / файл .env.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from typing import Any

from app.paths import ENV_PATH, SETTINGS_PATH, CODE_DIR

log = logging.getLogger(__name__)

KEYRING_SERVICE = "AI_Clips_Studio"

DEFAULTS: dict[str, Any] = {
    "settings_version": 2,
    "ai": {
        "provider": "claude",          # claude | heuristic
        "model": "claude-opus-5-5",
        "effort": "high",
        "max_clips": 8,
        "min_score": 55,
        "content_language": "auto",    # язык заголовков: auto | ru | uk | en
    },
    "whisper": {
        "model": "small",              # tiny | base | small | medium | large-v3
        "device": "auto",              # auto | cpu | cuda
        "language": "auto",            # auto | ru | uk | en
    },
    "clips": {
        "target_duration": 42,         # 15 | 30 | 42 | 60
        "preset": "dynamic",
        "auto_render": True,
        "auto_queue": False,           # сразу ставить в очередь автопубликации
    },
    "editor": {
        "remove_silence": True,
        "silence_gap": 0.7,            # паузы длиннее (сек) вырезаются
        "face_tracking": True,
        "dynamic_zoom": True,
        "enhance_audio": True,
        "color_grade": True,
        "music": False,
        "music_volume": 0.10,
        "transitions": True,
        "crf": 20,
        "encoder_preset": "medium",
    },
    "subtitles": {
        "enabled": True,
        "font": "Arial",
        "font_size": 84,
        "bold": True,
        "uppercase": True,
        "primary_color": "#FFFFFF",
        "outline_color": "#000000",
        "highlight_color": "#FFD400",
        "keyword_color": "#39FF88",
        "outline": 6,
        "words_per_line": 3,
        "position": 0.68,              # доля высоты кадра (0 — верх, 1 — низ)
        "animation": "pop",            # pop | fade | none
    },
    "banner": {
        "enabled": False,
        "image": "",                   # путь к картинке (PNG с прозрачностью — лучше всего)
        "image_width": 0.45,           # ширина картинки — доля ширины кадра
        "text": "",                    # текстовая плашка
        "text_size": 58,
        "text_color": "#FFFFFF",
        "box_color": "#7C5CFF",
        "box_opacity": 0.85,
        "position": 0.12,              # высота: 0 — верх, 1 — низ
        "opacity": 1.0,
        "show": "always",              # always | start | end
        "seconds": 5,
    },
    "dub": {
        "target": "en",                # язык перевода
        "voice_id": "pNInz6obpgDQGcFmaJgB",   # голос ElevenLabs (по умолчанию «Adam»)
        "voice_name": "Adam",
        "tts_model": "eleven_multilingual_v2",
        "original_volume": 0.12,       # громкость оригинального звука под озвучкой
        "max_speedup": 1.3,            # насколько можно ускорять фразу, чтобы влезла по времени
    },
    "tiktok": {
        "client_key": "",
        "redirect_port": 8765,
        "redirect_path": "/callback/",
        "pkce": "hex",                 # hex (требование TikTok для desktop) | base64url
        "default_privacy": "SELF_ONLY",
        "mode": "direct",              # direct (сразу пост) | inbox (в черновики TikTok)
    },
    "storage": {
        "min_free_gb": 5,
        "keep_temp_hours": 24,
        "delete_original_after_days": 0,   # 0 — не удалять
    },
    "ui": {
        "accent": "#7C5CFF",
    },
}


def _load_env_file() -> None:
    for p in (ENV_PATH, CODE_DIR / ".env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        _load_env_file()
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        if SETTINGS_PATH.exists():
            try:
                self.data = _merge(DEFAULTS, json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
            except Exception:
                log.exception("settings.json повреждён — использую настройки по умолчанию")
        self._migrate()

    def _migrate(self) -> None:
        """Обновление старых сохранённых настроек под новые значения по умолчанию."""
        ver = int(self.data.get("settings_version", 1))
        if ver < 2:
            if self.data["ai"].get("effort") == "medium":
                self.data["ai"]["effort"] = "high"          # точнее выбор моментов
            if float(self.data["editor"].get("silence_gap", 0.45)) <= 0.45:
                self.data["editor"]["silence_gap"] = 0.7    # меньше «рваных» склеек
            self.data["settings_version"] = 2
            if SETTINGS_PATH.exists():
                try:
                    self.save()
                except Exception:
                    log.exception("Не удалось сохранить обновлённые настройки")

    def save(self) -> None:
        with self._lock:
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = SETTINGS_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(SETTINGS_PATH)

    def get(self, section: str, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.data.get(section, {}).get(key, DEFAULTS.get(section, {}).get(key, default))

    def set(self, section: str, key: str, value: Any) -> None:
        with self._lock:
            self.data.setdefault(section, {})[key] = value

    def section(self, section: str) -> dict:
        with self._lock:
            return copy.deepcopy(self.data.get(section, {}))


# ---------- секреты ----------

def _keyring():
    try:
        import keyring  # noqa: WPS433
        keyring.get_keyring()
        return keyring
    except Exception:
        return None


_ENV_MAP = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "tiktok_client_secret": "TIKTOK_CLIENT_SECRET",
    "tiktok_client_key": "TIKTOK_CLIENT_KEY",
    "elevenlabs_api_key": "ELEVENLABS_API_KEY",
}


def get_secret(name: str) -> str:
    kr = _keyring()
    if kr is not None:
        try:
            v = kr.get_password(KEYRING_SERVICE, name)
            if v:
                return v
        except Exception:
            log.debug("keyring недоступен при чтении %s", name)
    env = _ENV_MAP.get(name)
    return os.environ.get(env, "") if env else ""


def set_secret(name: str, value: str) -> bool:
    """Сохраняет секрет. Возвращает False, если защищённое хранилище недоступно."""
    kr = _keyring()
    if kr is None:
        return False
    try:
        if value:
            kr.set_password(KEYRING_SERVICE, name, value)
        else:
            try:
                kr.delete_password(KEYRING_SERVICE, name)
            except Exception:
                pass
        return True
    except Exception:
        log.exception("Не удалось сохранить секрет %s", name)
        return False


def secure_storage_available() -> bool:
    kr = _keyring()
    if kr is None:
        return False
    try:
        from keyring.backends import fail  # noqa: WPS433
        return not isinstance(kr.get_keyring(), fail.Keyring)
    except Exception:
        return True


settings = Settings()
