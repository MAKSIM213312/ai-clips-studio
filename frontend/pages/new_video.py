from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.config import settings
from backend.jobs import jobs
from backend.pipeline import add_video, delete_video
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, button, fmt_duration, fmt_size, h2, muted
from video_processing.presets import PRESETS
from video_processing.source import SUPPORTED_EXT, is_url

STATUS_RU = {
    "new": "Новое", "queued": "В очереди", "downloading": "Скачивание", "importing": "Копирование",
    "checking": "Проверка", "transcribing": "Распознавание речи", "analyzing": "AI-анализ",
    "rendering": "Монтаж клипов", "done": "Готово", "error": "Ошибка", "cancelled": "Остановлено",
}


class DropZone(QFrame):
    def __init__(self, on_files):
        super().__init__()
        self.on_files = on_files
        self.setAcceptDrops(True)
        self.setMinimumHeight(120)
        self._style(False)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        t = QLabel("Перетащите видеофайл сюда")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size: 12pt; font-weight: 600; background: transparent; border: none;")
        s = muted("MP4, MOV, MKV, WEBM")
        s.setAlignment(Qt.AlignCenter)
        s.setStyleSheet("background: transparent; border: none;")
        b = button("Выбрать файл…", "", "upload", self.pick)
        lay.addWidget(t)
        lay.addWidget(s)
        lay.addWidget(b, 0, Qt.AlignCenter)

    def _style(self, active: bool):
        c = theme.ACCENT if active else theme.BORDER
        self.setStyleSheet(f"DropZone {{ border: 2px dashed {c}; border-radius: 16px; background: {theme.BG2}; }}")

    def pick(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите видео", str(Path.home()),
                                                "Видео (*.mp4 *.mov *.mkv *.webm *.m4v *.avi)")
        if files:
            self.on_files(files)

    def dragEnterEvent(self, e):  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._style(True)

    def dragLeaveEvent(self, e):  # noqa: N802
        self._style(False)

    def dropEvent(self, e):  # noqa: N802
        self._style(False)
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            self.on_files(files)


class NewVideoPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.body.addWidget(PageHeader("Новое видео", "Ссылка или файл — программа сама найдёт лучшие моменты"))

        c = Card()
        c.lay.addWidget(h2("Ссылка на видео"))
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setObjectName("bigInput")
        self.url.setPlaceholderText("https://… (YouTube, Vimeo и др. — только открытые видео, на которые у вас есть права)")
        self.url.returnPressed.connect(self.add_url)
        row.addWidget(self.url, 1)
        row.addWidget(button("Создать клипы", "primary", "link", self.add_url))
        c.lay.addLayout(row)
        c.lay.addWidget(muted("Защищённые (DRM), закрытые и платные видео не скачиваются. "
                              "Используйте свой контент или видео с разрешением автора."))
        c.lay.addSpacing(6)
        c.lay.addWidget(h2("Или файл с компьютера"))
        c.lay.addWidget(DropZone(self.add_files))
        self.body.addWidget(c)

        o = Card()
        o.lay.addWidget(h2("Параметры нарезки"))
        orow = QGridLayout()
        orow.setHorizontalSpacing(18)
        orow.setVerticalSpacing(10)
        self.dur = QComboBox()
        for d in (15, 30, 42, 60):
            self.dur.addItem(f"до {d} сек" + (" (основной)" if d == 42 else ""), d)
        self.max_clips = QSpinBox()
        self.max_clips.setRange(1, 30)
        self.lang = QComboBox()
        for code, name in (("auto", "Авто"), ("ru", "Русский"), ("uk", "Українська"), ("en", "English")):
            self.lang.addItem(name, code)
        self.preset = QComboBox()
        for k, p in PRESETS.items():
            self.preset.addItem(p["name"], k)
            self.preset.setItemData(self.preset.count() - 1, p["description"], Qt.ToolTipRole)
        self.dub = QComboBox()
        self.dub.addItem("Оригинал", "off")
        self.dub.addItem("English: озвучка + субтитры", "voice")
        self.dub.addItem("English: только субтитры", "subs")
        self.dub.setToolTip("Для YouTube США: перевод на английский. Озвучка — через ElevenLabs (ключ в Настройках)")
        self.auto_queue = QCheckBox("Сразу в очередь автопубликации")
        fields = (("Длительность", self.dur), ("Макс. клипов", self.max_clips), ("Язык речи", self.lang),
                  ("Пресет монтажа", self.preset), ("Язык ролика", self.dub))
        for n, (label, w) in enumerate(fields):
            col = QVBoxLayout()
            col.addWidget(muted(label, False))
            col.addWidget(w)
            orow.addLayout(col, n // 3, n % 3)
        n = len(fields)
        orow.addWidget(self.auto_queue, n // 3, n % 3, Qt.AlignBottom)
        for i in range(3):
            orow.setColumnStretch(i, 1)
        o.lay.addLayout(orow)
        self.body.addWidget(o)

        t = Card()
        t.lay.addWidget(h2("Видео"))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Название", "Длительность", "Разрешение", "Размер", "Статус",
                                              "Прогресс", ""])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in (1, 2, 3, 4):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(5, 140)
        hh.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setMinimumHeight(280)
        self.table.cellClicked.connect(self._cell_clicked)
        t.lay.addWidget(self.table)
        self.body.addWidget(t)
        self._sig = None
        self._load_defaults()

    def _load_defaults(self):
        d = int(settings.get("clips", "target_duration"))
        self.dur.setCurrentIndex(max(0, self.dur.findData(d)))
        self.max_clips.setValue(int(settings.get("ai", "max_clips")))
        self.lang.setCurrentIndex(max(0, self.lang.findData(settings.get("whisper", "language"))))
        self.preset.setCurrentIndex(max(0, self.preset.findData(settings.get("clips", "preset"))))
        self.auto_queue.setChecked(bool(settings.get("clips", "auto_queue")))

    def _options(self) -> dict:
        return {"duration": self.dur.currentData(), "max_clips": self.max_clips.value(),
                "language": self.lang.currentData(), "preset": self.preset.currentData(),
                "auto_queue": self.auto_queue.isChecked(), "auto_render": True, "dub": self.dub.currentData()}

    def _check_dub(self) -> bool:
        from app.config import get_secret  # noqa: WPS433
        if self.dub.currentData() == "voice" and not get_secret("elevenlabs_api_key"):
            self.app.toast("Для английской озвучки добавьте ключ ElevenLabs: Настройки → Озвучка", "warning")
            return False
        if self.dub.currentData() != "off" and not get_secret("anthropic_api_key"):
            self.app.toast("Для перевода нужен ключ Claude: Настройки → AI", "warning")
            return False
        return True

    def add_url(self):
        if not self._check_dub():
            return
        url = self.url.text().strip()
        if not is_url(url):
            self.app.toast("Вставьте ссылку, начинающуюся с http:// или https://", "warning")
            return
        add_video(url, self._options())
        self.url.clear()
        self.app.toast("Видео добавлено в обработку", "success")
        self.refresh(force=True)

    def add_files(self, files):
        if not self._check_dub():
            return
        added = 0
        for f in files:
            if Path(f).suffix.lower() not in SUPPORTED_EXT:
                self.app.toast(f"{Path(f).name}: формат не поддерживается", "warning")
                continue
            add_video(f, self._options())
            added += 1
        if added:
            self.app.toast(f"Добавлено видео: {added}", "success")
        self.refresh(force=True)

    def refresh(self, force: bool = False):
        rows = db.query("SELECT * FROM videos ORDER BY id DESC LIMIT 200")
        sig = [(r["id"], r["status"], r["title"], r["duration"]) for r in rows]
        if sig != self._sig or force:
            self._sig = sig
            self._rebuild(rows)
        else:
            for i, r in enumerate(rows):
                bar = self.table.cellWidget(i, 5)
                if isinstance(bar, QProgressBar):
                    bar.setValue(int((r["progress"] or 0) * 1000))

    def _rebuild(self, rows):
        self.table.setRowCount(len(rows))
        for i, v in enumerate(rows):
            n_clips = db.scalar("SELECT COUNT(*) FROM clips WHERE video_id=?", (v["id"],))
            title = QTableWidgetItem(v["title"] or "")
            title.setToolTip(v.get("source_url") or "")
            self.table.setItem(i, 0, title)
            self.table.setItem(i, 1, QTableWidgetItem(fmt_duration(v["duration"]) if v["duration"] else "—"))
            self.table.setItem(i, 2, QTableWidgetItem(f"{v['width']}×{v['height']}" if v["width"] else "—"))
            self.table.setItem(i, 3, QTableWidgetItem(fmt_size(v["size"]) if v["size"] else "—"))
            st = STATUS_RU.get(v["status"], v["status"])
            if v["status"] == "done":
                st += f" · клипов: {n_clips}"
            if v["status"] == "error":
                st += " (нажмите — подробности)"
            it = QTableWidgetItem(st)
            color = {"done": theme.OK, "error": theme.ERR, "cancelled": theme.MUTED}.get(v["status"], theme.ACCENT2)
            it.setForeground(QColor(color))
            if v.get("error"):
                it.setToolTip(v["error"])
            self.table.setItem(i, 4, it)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(int((v["progress"] or 0) * 1000))
            bar.setFixedHeight(8)
            self.table.setCellWidget(i, 5, bar)
            acts = QWidget()
            al = QHBoxLayout(acts)
            al.setContentsMargins(4, 0, 4, 0)
            al.setSpacing(4)
            vid = v["id"]
            if v["status"] in ("done",):
                al.addWidget(button("Моменты", "", "ai", lambda _=False, x=vid: self.app.go("analysis", video_id=x)))
            if v["status"] in ("error", "cancelled", "done"):
                b = button("", "ghost", "refresh", lambda _=False, x=vid: self._retry(x))
                b.setToolTip("Обработать заново (готовые этапы не повторяются)")
                al.addWidget(b)
            if v["status"] not in ("done", "error", "cancelled"):
                b = button("", "ghost", "stop", lambda _=False, x=vid: jobs.cancel_for("process_video", x))
                b.setToolTip("Остановить")
                al.addWidget(b)
            d = button("", "ghost", "trash", lambda _=False, x=vid: self._delete(x))
            d.setToolTip("Удалить видео и его клипы")
            al.addWidget(d)
            self.table.setCellWidget(i, 6, acts)
            self.table.setRowHeight(i, 46)
            if v.get("error"):
                self.table.item(i, 0).setToolTip(v["error"])

    def _cell_clicked(self, row: int, col: int):
        rows = db.query("SELECT id, error, title, status FROM videos ORDER BY id DESC LIMIT 200")
        if row < len(rows) and rows[row]["status"] == "error" and rows[row].get("error"):
            box = QMessageBox(self)
            box.setWindowTitle("Ошибка обработки")
            box.setIcon(QMessageBox.Warning)
            box.setText(rows[row]["error"])
            box.setTextInteractionFlags(Qt.TextSelectableByMouse)
            box.setInformativeText("Текст можно выделить и скопировать. Подробный журнал: Настройки → Логи.")
            box.exec()

    def _retry(self, vid: int):
        db.update_video(vid, status="queued", error=None)
        jobs.enqueue("process_video", vid)
        self.refresh(force=True)

    def _delete(self, vid: int):
        if QMessageBox.question(self, "Удалить видео",
                                "Удалить видео, расшифровку и все его клипы с диска?") == QMessageBox.Yes:
            delete_video(vid)
            self.refresh(force=True)
