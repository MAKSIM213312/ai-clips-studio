"""Обновление программы прямо из интерфейса (без ручного скачивания ZIP).

Берёт свежую версию из GitHub-репозитория, заменяет файлы программы (видео, база,
настройки и ключи не трогаются), при необходимости доустанавливает библиотеки
и перезапускает программу.
"""
from __future__ import annotations

import hashlib
import io
import logging
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Callable

import requests

from app.config import get_secret
from app.paths import CODE_DIR, TEMP_DIR

log = logging.getLogger(__name__)

REPO = "MAKSIM213312/ai-clips-studio"
BRANCH = "main"
API = "https://api.github.com"
VERSION_FILE = CODE_DIR / "VERSION_SHA"
# что никогда не перезаписываем
PROTECTED = {".venv", "venv", "videos", "database", "logs", "tools", "models", "temp", ".env", ".git"}
PROTECTED_FILES = {"config/settings.json", "VERSION_SHA"}
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class UpdateError(RuntimeError):
    pass


def can_self_update() -> bool:
    """Обновление работает для установки через install.bat (не для собранного EXE)."""
    return not getattr(sys, "frozen", False)


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "AIClipsStudio-updater"}
    token = get_secret("github_token")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def local_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def latest() -> dict:
    """{'sha', 'date', 'message'} последней версии в репозитории."""
    try:
        r = requests.get(f"{API}/repos/{REPO}/commits/{BRANCH}", headers=_headers(), timeout=20)
    except requests.RequestException as e:
        raise UpdateError("Нет связи с GitHub — проверьте интернет") from e
    if r.status_code in (401, 403, 404):
        raise UpdateError("Нет доступа к репозиторию. Он закрытый (private): сделайте его открытым или "
                          "добавьте ключ GitHub в Настройках → Обновления (инструкция там же).")
    if r.status_code != 200:
        raise UpdateError(f"GitHub ответил {r.status_code}")
    d = r.json()
    return {"sha": d["sha"], "date": d["commit"]["committer"]["date"][:10],
            "message": d["commit"]["message"].splitlines()[0]}


def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def _venv_python() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


def apply_update(sha: str, progress: Callable[[str], None] = lambda m: None) -> bool:
    """Скачивает и ставит версию sha. Возвращает True, если были установлены новые библиотеки."""
    if not can_self_update():
        raise UpdateError("Эта версия установлена из установщика — для обновления скачайте новый установщик.")
    progress("Скачиваю новую версию…")
    try:
        r = requests.get(f"{API}/repos/{REPO}/zipball/{sha}", headers=_headers(), timeout=120)
    except requests.RequestException as e:
        raise UpdateError("Не удалось скачать обновление — проверьте интернет") from e
    if r.status_code != 200:
        raise UpdateError(f"Не удалось скачать обновление (код {r.status_code})")
    req_before = _hash(CODE_DIR / "requirements.txt")
    progress("Распаковываю…")
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = z.namelist()
        root = names[0].split("/")[0] + "/"
        tmp = TEMP_DIR / "update"
        shutil.rmtree(tmp, ignore_errors=True)
        z.extractall(tmp)
    src_root = tmp / root.rstrip("/")
    if not (src_root / "main.py").exists():
        raise UpdateError("Архив обновления повреждён")
    progress("Заменяю файлы программы…")
    for f in src_root.rglob("*"):
        if f.is_dir():
            continue
        rel = f.relative_to(src_root)
        if rel.parts[0] in PROTECTED or rel.as_posix() in PROTECTED_FILES:
            continue
        dst = CODE_DIR / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    shutil.rmtree(tmp, ignore_errors=True)
    libs = False
    if _hash(CODE_DIR / "requirements.txt") != req_before:
        progress("Устанавливаю новые библиотеки (несколько минут)…")
        res = subprocess.run([_venv_python(), "-m", "pip", "install", "-r", str(CODE_DIR / "requirements.txt")],
                             cwd=CODE_DIR, capture_output=True, text=True, timeout=1800,
                             creationflags=CREATE_NO_WINDOW)
        log.info("pip: %s", res.stdout[-2000:])
        if res.returncode != 0:
            log.error("pip ошибка: %s", res.stderr[-3000:])
            raise UpdateError("Файлы обновлены, но библиотеки не установились. Запустите install.bat.")
        libs = True
    VERSION_FILE.write_text(sha, encoding="utf-8")
    progress("Готово")
    return libs


def restart() -> None:
    """Запускает программу заново (новый процесс дождётся закрытия старого)."""
    flags = 0x00000008 if sys.platform == "win32" else 0  # DETACHED_PROCESS
    subprocess.Popen([sys.executable, str(CODE_DIR / "main.py"), "--after-update"], cwd=CODE_DIR,
                     creationflags=flags, close_fds=True)
