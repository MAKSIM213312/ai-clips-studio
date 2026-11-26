"""Очередь фоновых задач.

* Задачи хранятся в SQLite — после перезапуска программы незавершённые задачи
  продолжаются (каждый этап обработки сохраняет результат и не повторяется).
* Две очереди: «media» (тяжёлая обработка видео, по одной задаче) и «net» (TikTok).
* Любую задачу можно остановить. Интерфейс не зависает — всё в фоновых потоках.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from database.db import db, now_iso
from video_processing.ffmpeg import CancelledError

log = logging.getLogger(__name__)

NET_KINDS = {"publish_post", "refresh_account", "fetch_stats"}

KIND_RU = {
    "process_video": "Обработка видео",
    "render_clip": "Рендер клипа",
    "analyze_video": "AI-анализ",
    "publish_post": "Публикация в TikTok",
    "refresh_account": "Проверка аккаунта",
    "fetch_stats": "Обновление статистики",
}


@dataclass
class JobContext:
    job_id: int
    kind: str
    ref_id: int
    params: dict
    cancel: threading.Event = field(default_factory=threading.Event)
    _last: float = 0.0

    def progress(self, p: float, message: str | None = None) -> None:
        now = time.monotonic()
        if message is None and now - self._last < 0.4 and p < 1.0:
            return
        self._last = now
        vals = {"progress": round(max(0.0, min(1.0, p)), 4), "updated_at": now_iso()}
        if message is not None:
            vals["message"] = message
        db.update("jobs", self.job_id, vals)

    def check(self) -> None:
        if self.cancel.is_set():
            raise CancelledError()


class JobManager:
    def __init__(self) -> None:
        self.handlers: dict[str, Callable[[JobContext], None]] = {}
        self.queues = {"media": queue.Queue(), "net": queue.Queue()}
        self.running: dict[int, JobContext] = {}
        self._lock = threading.Lock()
        self._started = False
        self.shutting_down = False

    def register(self, kind: str, fn: Callable[[JobContext], None]) -> None:
        self.handlers[kind] = fn

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        # задачи, прерванные закрытием программы, возвращаем в очередь
        db.execute("UPDATE jobs SET status='queued', message='Продолжение после перезапуска' WHERE status='running'")
        for j in db.query("SELECT * FROM jobs WHERE status='queued' ORDER BY id"):
            self._put(j["id"], j["kind"])
        for name in self.queues:
            threading.Thread(target=self._worker, args=(name,), daemon=True, name=f"jobs-{name}").start()

    def _put(self, job_id: int, kind: str) -> None:
        self.queues["net" if kind in NET_KINDS else "media"].put(job_id)

    def enqueue(self, kind: str, ref_id: int = 0, params: dict | None = None, dedupe: bool = True) -> int:
        if dedupe:
            existing = db.one("SELECT id FROM jobs WHERE kind=? AND ref_id=? AND status IN ('queued','running')",
                              (kind, ref_id))
            if existing:
                return existing["id"]
        jid = db.insert("jobs", {"kind": kind, "ref_id": ref_id, "params": params or {}, "status": "queued",
                                 "message": "В очереди", "created_at": now_iso(), "updated_at": now_iso()})
        self._put(jid, kind)
        return jid

    def cancel(self, job_id: int) -> None:
        with self._lock:
            ctx = self.running.get(job_id)
        if ctx:
            ctx.cancel.set()
        else:
            db.execute("UPDATE jobs SET status='cancelled', message='Остановлено' WHERE id=? AND status='queued'",
                       (job_id,))

    def cancel_for(self, kind: str, ref_id: int) -> None:
        for j in db.query("SELECT id FROM jobs WHERE kind=? AND ref_id=? AND status IN ('queued','running')",
                          (kind, ref_id)):
            self.cancel(j["id"])

    def shutdown(self, wait: float = 5.0) -> None:
        """Закрытие программы: останавливаем процессы FFmpeg, задачи вернутся в очередь."""
        self.shutting_down = True
        with self._lock:
            ctxs = list(self.running.values())
        for c in ctxs:
            c.cancel.set()
        end = time.monotonic() + wait
        while time.monotonic() < end:
            with self._lock:
                if not self.running:
                    break
            time.sleep(0.1)

    def active(self) -> list[dict]:
        return db.query("SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY id")

    def _worker(self, name: str) -> None:
        q = self.queues[name]
        while True:
            job_id = q.get()
            job = db.get("jobs", job_id)
            if not job or job["status"] != "queued":
                continue
            fn = self.handlers.get(job["kind"])
            if fn is None:
                db.update("jobs", job_id, {"status": "failed", "error": "Неизвестный тип задачи"})
                continue
            ctx = JobContext(job_id, job["kind"], job["ref_id"] or 0, job["params"] or {})
            with self._lock:
                self.running[job_id] = ctx
            db.update("jobs", job_id, {"status": "running", "updated_at": now_iso(), "message": "Выполняется"})
            try:
                fn(ctx)
                db.update("jobs", job_id, {"status": "done", "progress": 1.0, "message": "Готово",
                                           "updated_at": now_iso()})
            except CancelledError:
                if self.shutting_down:  # программа закрывается — продолжим при следующем запуске
                    db.update("jobs", job_id, {"status": "queued", "message": "Продолжится после перезапуска"})
                else:
                    db.update("jobs", job_id, {"status": "cancelled", "message": "Остановлено пользователем",
                                               "updated_at": now_iso()})
            except Exception as e:  # ошибка задачи не должна ронять программу
                log.exception("Задача %s #%s упала", job["kind"], job_id)
                db.update("jobs", job_id, {"status": "failed", "error": str(e)[:1000], "message": str(e)[:300],
                                           "updated_at": now_iso()})
            finally:
                with self._lock:
                    self.running.pop(job_id, None)


jobs = JobManager()
