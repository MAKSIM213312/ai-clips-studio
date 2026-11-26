from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QLabel, QPlainTextEdit, QSplitter,
                               QTableWidget, QTableWidgetItem)

from ai.analyzer import CATEGORY_RU, claude_available
from ai.sentences import fmt_time
from backend.jobs import jobs
from backend.pipeline import transcript_path
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, button, h2, muted
from subtitles.transcribe import load_transcript


class AnalysisPage(Page):
    def __init__(self, app):
        super().__init__(app, scroll=False)
        head = PageHeader("AI Analysis", "Найденные моменты с оценкой интересности 0–100")
        self.video = QComboBox()
        self.video.setMinimumWidth(320)
        self.video.currentIndexChanged.connect(lambda *_: self.load())
        head.actions.addWidget(self.video)
        head.actions.addWidget(button("Найти заново", "", "refresh", self.reanalyze))
        head.actions.addWidget(button("Смонтировать отмеченные", "primary", "clips", self.render_selected))
        self.body.addWidget(head)
        self.mode = muted("")
        self.body.addWidget(self.mode)

        split = QSplitter(Qt.Horizontal)
        left = Card()
        left.lay.addWidget(h2("Моменты"))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["✓", "Оценка", "Время", "Длит.", "Тип", "Заголовок"])
        hh = self.table.horizontalHeader()
        for i in range(5):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.table.itemChanged.connect(self._check_changed)
        left.lay.addWidget(self.table, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.RichText)
        self.detail.setMinimumHeight(120)
        self.detail.setAlignment(Qt.AlignTop)
        left.lay.addWidget(self.detail)
        split.addWidget(left)
        right = Card()
        right.lay.addWidget(h2("Расшифровка"))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        right.lay.addWidget(self.text, 1)
        split.addWidget(right)
        split.setSizes([700, 420])
        self.body.addWidget(split, 1)
        self.clips: list[dict] = []
        self._loading = False

    def open_with(self, video_id: int | None = None, **_):
        self._fill_videos(select=video_id)

    def on_show(self):
        self._fill_videos(select=self.video.currentData())

    def _fill_videos(self, select=None):
        self.video.blockSignals(True)
        self.video.clear()
        for v in db.query("SELECT id, title FROM videos WHERE stage IN ('analyzed','done') OR status='done' "
                          "ORDER BY id DESC"):
            self.video.addItem(f"#{v['id']} · {v['title'][:60]}", v["id"])
        if select is not None and self.video.findData(select) >= 0:
            self.video.setCurrentIndex(self.video.findData(select))
        self.video.blockSignals(False)
        self.load()

    def load(self):
        vid = self.video.currentData()
        self._loading = True
        self.table.setRowCount(0)
        self.text.clear()
        self.detail.clear()
        if vid is None:
            self.mode.setText("Нет обработанных видео — добавьте видео в разделе «Новое видео».")
            self._loading = False
            return
        self.clips = db.clips_for_video(vid)
        modes = {(c.get("options") or {}).get("analysis") for c in self.clips}
        if "heuristic" in modes:
            self.mode.setText("⚠ Быстрый режим без AI. Для качественного поиска моментов добавьте ключ Claude "
                              "в Настройках и нажмите «Найти заново».")
        else:
            self.mode.setText("Анализ: Claude AI · отметьте моменты, которые нужно смонтировать")
        self.table.setRowCount(len(self.clips))
        for i, c in enumerate(self.clips):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Checked if c["selected"] else Qt.Unchecked)
            chk.setData(Qt.UserRole, c["id"])
            self.table.setItem(i, 0, chk)
            sc = QTableWidgetItem(str(c["score"]))
            sc.setForeground(QColor(theme.OK if c["score"] >= 80 else theme.WARN if c["score"] >= 60 else theme.MUTED))
            self.table.setItem(i, 1, sc)
            self.table.setItem(i, 2, QTableWidgetItem(f"{fmt_time(c['start'])}–{fmt_time(c['end'])}"))
            self.table.setItem(i, 3, QTableWidgetItem(f"{c['end'] - c['start']:.0f} с"))
            self.table.setItem(i, 4, QTableWidgetItem(CATEGORY_RU.get(c.get("category") or "other", "")))
            t = QTableWidgetItem(("✅ " if c["status"] == "rendered" else "") + (c["title"] or ""))
            self.table.setItem(i, 5, t)
            self.table.setRowHeight(i, 38)
        tr = load_transcript(transcript_path(vid))
        if tr:
            self.text.setPlainText("\n".join(f"[{fmt_time(s['start'])}] {s['text']}" for s in tr["segments"]))
        self._loading = False
        if self.clips:
            self.table.selectRow(0)

    def _check_changed(self, item):
        if self._loading or item.column() != 0:
            return
        db.update_clip(item.data(Qt.UserRole), selected=1 if item.checkState() == Qt.Checked else 0)

    def show_detail(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        c = self.clips[rows[0].row()]
        tags = " ".join("#" + t for t in c.get("hashtags") or [])
        kws = ", ".join(c.get("keywords") or [])
        self.detail.setText(
            f"<b style='font-size:11pt'>{c['title']}</b><br>"
            f"<span style='color:{theme.MUTED}'>Крючок:</span> {c.get('hook') or '—'}<br>"
            f"<span style='color:{theme.MUTED}'>Почему:</span> {c.get('reason') or '—'}<br>"
            f"<span style='color:{theme.MUTED}'>Описание:</span> {c.get('description') or ''}<br>"
            f"<span style='color:{theme.ACCENT2}'>{tags}</span><br>"
            f"<span style='color:{theme.MUTED}'>Ключевые слова:</span> {kws}")
        # прокрутка расшифровки к началу момента
        doc = self.text.document()
        stamp = f"[{fmt_time(c['start'])[:-1]}"
        cur = doc.find(stamp)
        if not cur.isNull():
            self.text.setTextCursor(cur)
            self.text.centerCursor()

    def reanalyze(self):
        vid = self.video.currentData()
        if vid is None:
            return
        if not claude_available():
            self.app.toast("Ключ Claude не задан — будет быстрый режим без AI", "warning")
        jobs.enqueue("analyze_video", vid, {"render": True})
        self.app.toast("AI-анализ запущен заново. Прогресс — на Dashboard", "info")

    def render_selected(self):
        n = 0
        for c in db.clips_for_video(self.video.currentData() or -1):
            if c["selected"] and c["status"] != "rendered":
                jobs.enqueue("render_clip", c["id"])
                n += 1
        self.app.toast(f"В монтаж отправлено клипов: {n}" if n else "Все отмеченные клипы уже смонтированы",
                       "success" if n else "info")
