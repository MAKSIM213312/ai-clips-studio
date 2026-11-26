from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from backend.jobs import KIND_RU, jobs
from backend.maintenance import system_status
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import (Card, JobRow, PageHeader, StatCard, button, clear_layout, fmt_duration, h2, muted,
                              score_badge, thumb_label)


class DashboardPage(Page):
    def __init__(self, app):
        super().__init__(app)
        head = PageHeader("Dashboard", "Обзор работы студии")
        head.actions.addWidget(button("Новое видео", "primary", "new", lambda: app.go("new")))
        self.body.addWidget(head)

        hero = Card(name="hero")
        hero.lay.setContentsMargins(26, 22, 26, 22)
        t = QLabel("Вставьте ссылку или файл — остальное сделает AI")
        t.setStyleSheet("font-size: 15pt; font-weight: 700; background: transparent;")
        s = muted("Распознавание речи → поиск лучших моментов → монтаж 9:16 с субтитрами → публикация в TikTok")
        s.setStyleSheet("background: transparent;")
        hero.lay.addWidget(t)
        hero.lay.addWidget(s)
        self.body.addWidget(hero)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.s_videos = StatCard("Видео обработано", theme.ACCENT)
        self.s_clips = StatCard("Готовых клипов", theme.ACCENT2)
        self.s_queue = StatCard("В очереди публикации", theme.WARN)
        self.s_pub = StatCard("Опубликовано", theme.OK)
        for i, w in enumerate((self.s_videos, self.s_clips, self.s_queue, self.s_pub)):
            grid.addWidget(w, 0, i)
        self.body.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(14)
        left = QVBoxLayout()
        jc = Card()
        jc.lay.addWidget(h2("Активные задачи"))
        self.jobs_box = QVBoxLayout()
        self.jobs_box.setSpacing(8)
        jc.lay.addLayout(self.jobs_box)
        self.no_jobs = muted("Сейчас ничего не обрабатывается")
        jc.lay.addWidget(self.no_jobs)
        left.addWidget(jc)
        rc = Card()
        rc.lay.addWidget(h2("Лучшие свежие клипы"))
        self.recent = QVBoxLayout()
        rc.lay.addLayout(self.recent)
        left.addWidget(rc)
        left.addStretch(1)
        row.addLayout(left, 3)

        sc = Card()
        sc.lay.addWidget(h2("Состояние системы"))
        self.status_box = QVBoxLayout()
        sc.lay.addLayout(self.status_box)
        sc.lay.addStretch(1)
        sc.setMinimumWidth(300)
        row.addWidget(sc, 2, Qt.AlignTop)
        self.body.addLayout(row)
        self.body.addStretch(1)
        self.job_rows: dict[int, JobRow] = {}
        self._status_cache = None
        self._tick = 0

    def on_show(self) -> None:
        self._status_cache = None
        self._fill_recent()
        self.refresh()

    def refresh(self) -> None:
        self.s_videos.set(db.scalar("SELECT COUNT(*) FROM videos WHERE status='done'") or 0)
        self.s_clips.set(db.scalar("SELECT COUNT(*) FROM clips WHERE status='rendered'") or 0)
        self.s_queue.set(db.scalar("SELECT COUNT(*) FROM posts WHERE status IN ('queued','awaiting_approval')") or 0)
        self.s_pub.set(db.scalar("SELECT COUNT(*) FROM posts WHERE status IN ('published','inbox')") or 0)
        # задачи
        act = jobs.active()
        ids = {j["id"] for j in act}
        for jid in list(self.job_rows):
            if jid not in ids:
                self.job_rows.pop(jid).deleteLater()
                self._fill_recent()
        for j in act:
            if j["id"] not in self.job_rows:
                title = KIND_RU.get(j["kind"], j["kind"])
                if j["kind"] == "process_video":
                    v = db.get("videos", j["ref_id"])
                    title += f": {(v or {}).get('title', '')[:50]}"
                row = JobRow(j, title)
                row.cancel_requested.connect(jobs.cancel)
                self.job_rows[j["id"]] = row
                self.jobs_box.addWidget(row)
            self.job_rows[j["id"]].update_job(j)
        self.no_jobs.setVisible(not act)
        self._tick += 1
        if self._status_cache is None or self._tick % 10 == 0:
            self._status()

    def _status(self) -> None:
        st = system_status()
        self._status_cache = st
        clear_layout(self.status_box)

        def line(ok: bool, text: str, hint: str = ""):
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 2, 0, 2)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {theme.OK if ok else theme.WARN};")
            lab = QLabel(text)
            lab.setWordWrap(True)
            lay.addWidget(dot, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.addWidget(lab)
            if hint and not ok:
                col.addWidget(muted(hint))
            lay.addLayout(col, 1)
            self.status_box.addWidget(w)

        line(st["ffmpeg"], "FFmpeg (монтаж видео)", "Запустите install.bat — он скачает FFmpeg")
        line(st["whisper"], "Whisper (распознавание речи)", "Запустите install.bat")
        line(st["claude"], "Claude AI (поиск моментов)", "Добавьте ключ в Настройках — без него работает быстрый режим")
        line(st["tiktok_app"], "TikTok-приложение", "Укажите Client Key и Secret в Настройках")
        line(st["accounts"] > 0, f"TikTok-аккаунтов подключено: {st['accounts']} из 4", "Раздел TikTok Accounts")
        line(st["disk_gb"] > st["min_free_gb"], f"Свободно на диске: {st['disk_gb']:.1f} ГБ",
             f"Нужно минимум {st['min_free_gb']:.0f} ГБ — освободите место")
        line(st["secure_storage"], "Защищённое хранилище ключей", "Ключи будут браться из файла .env")

    def _fill_recent(self) -> None:
        clear_layout(self.recent)
        rows = db.query("SELECT * FROM clips WHERE status='rendered' ORDER BY id DESC, score DESC LIMIT 5")
        if not rows:
            self.recent.addWidget(muted("Пока нет готовых клипов"))
            return
        for c in rows:
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 4, 0, 4)
            lay.addWidget(thumb_label(c.get("thumb"), 54, 96))
            col = QVBoxLayout()
            t = QLabel(c["title"] or "Без названия")
            t.setStyleSheet("font-weight: 600;")
            t.setWordWrap(True)
            col.addWidget(t)
            col.addWidget(muted(f"{fmt_duration(c['rendered_duration'])} · {c.get('reason') or ''}"))
            lay.addLayout(col, 1)
            lay.addWidget(score_badge(c["score"]))
            b = button("Открыть", "", None, lambda _=False, cid=c["id"]: self.app.go("editor", clip_id=cid))
            lay.addWidget(b)
            self.recent.addWidget(w)
