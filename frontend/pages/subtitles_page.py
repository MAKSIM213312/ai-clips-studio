from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QFontComboBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QPushButton, QSlider, QSpinBox, QTableWidget,
                               QTableWidgetItem, QWidget)

from app.config import settings
from backend.jobs import jobs
from backend.pipeline import transcript_path
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, button, h2, muted
from subtitles.transcribe import load_transcript, words_between


class StylePreview(QWidget):
    """Живой предпросмотр стиля субтитров в кадре 9:16."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(216, 384)
        self.style_data: dict = {}

    def set_style(self, s: dict):
        self.style_data = s
        self.update()

    def paintEvent(self, e):  # noqa: N802
        s = self.style_data
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#2b2f3a"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(self.rect(), 14, 14)
        scale = self.width() / 1080
        words = ["ЭТО", "ВАЖНЫЙ", "МОМЕНТ"] if s.get("uppercase", True) else ["Это", "важный", "момент"]
        font = QFont(s.get("font", "Arial"))
        font.setPixelSize(max(6, int(s.get("font_size", 84) * scale)))
        font.setBold(bool(s.get("bold", True)))
        p.setFont(font)
        metrics = p.fontMetrics()
        space = metrics.horizontalAdvance(" ")
        total = sum(metrics.horizontalAdvance(w) for w in words) + space * (len(words) - 1)
        x = (self.width() - total) / 2
        y = self.height() * float(s.get("position", 0.68)) + metrics.ascent() / 2
        colors = [s.get("primary_color", "#FFFFFF"), s.get("highlight_color", "#FFD400"), s.get("keyword_color", "#39FF88")]
        for i, w in enumerate(words):
            path = QPainterPath()
            path.addText(x, y, font, w)
            pen = QPen(QColor(s.get("outline_color", "#000000")), max(1.0, float(s.get("outline", 6)) * scale * 2))
            pen.setJoinStyle(Qt.RoundJoin)
            p.strokePath(path, pen)
            p.fillPath(path, QColor(colors[i]))
            x += metrics.horizontalAdvance(w) + space
        p.end()


class ColorButton(QPushButton):
    def __init__(self, color: str, on_change):
        super().__init__()
        self.color = color
        self.on_change = on_change
        self.setFixedSize(60, 30)
        self.clicked.connect(self.pick)
        self._paint()

    def _paint(self):
        self.setStyleSheet(f"background: {self.color}; border: 1px solid {theme.BORDER}; border-radius: 8px;")

    def pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Цвет")
        if c.isValid():
            self.color = c.name().upper()
            self._paint()
            self.on_change()


class SubtitlesPage(Page):
    def __init__(self, app):
        super().__init__(app, scroll=True)
        self.body.addWidget(PageHeader("Субтитры", "Стиль динамических субтитров и ручная правка текста"))
        row = QHBoxLayout()
        row.setSpacing(16)

        sc = Card()
        sc.lay.addWidget(h2("Стиль (для всех клипов)"))
        top = QHBoxLayout()
        f = QFormLayout()
        s = settings.section("subtitles")
        self.enabled = QCheckBox("Добавлять субтитры")
        self.enabled.setChecked(s["enabled"])
        self.font = QFontComboBox()
        self.font.setCurrentFont(QFont(s["font"]))
        self.size = QSpinBox()
        self.size.setRange(36, 160)
        self.size.setValue(int(s["font_size"]))
        self.outline = QSpinBox()
        self.outline.setRange(0, 16)
        self.outline.setValue(int(s["outline"]))
        self.bold = QCheckBox("Жирный")
        self.bold.setChecked(s["bold"])
        self.upper = QCheckBox("ЗАГЛАВНЫЕ БУКВЫ")
        self.upper.setChecked(s["uppercase"])
        self.per_line = QSpinBox()
        self.per_line.setRange(1, 6)
        self.per_line.setValue(int(s["words_per_line"]))
        self.pos = QSlider(Qt.Horizontal)
        self.pos.setRange(15, 90)
        self.pos.setValue(int(float(s["position"]) * 100))
        self.anim = QComboBox()
        for k, t in (("pop", "Пружинка (pop)"), ("fade", "Плавное появление"), ("none", "Без анимации")):
            self.anim.addItem(t, k)
        self.anim.setCurrentIndex(max(0, self.anim.findData(s["animation"])))
        self.c_primary = ColorButton(s["primary_color"], self._preview)
        self.c_outline = ColorButton(s["outline_color"], self._preview)
        self.c_hl = ColorButton(s["highlight_color"], self._preview)
        self.c_kw = ColorButton(s["keyword_color"], self._preview)
        f.addRow(self.enabled)
        f.addRow("Шрифт", self.font)
        f.addRow("Размер", self.size)
        f.addRow("Обводка", self.outline)
        f.addRow(self.bold)
        f.addRow(self.upper)
        f.addRow("Слов на экране", self.per_line)
        f.addRow("Высота", self.pos)
        f.addRow("Анимация", self.anim)
        f.addRow("Цвет текста", self.c_primary)
        f.addRow("Цвет обводки", self.c_outline)
        f.addRow("Текущее слово", self.c_hl)
        f.addRow("Ключевые слова", self.c_kw)
        top.addLayout(f, 1)
        self.preview = StylePreview()
        top.addWidget(self.preview, 0, Qt.AlignTop)
        sc.lay.addLayout(top)
        sc.lay.addWidget(muted("Стиль клипа в пресете может менять только анимацию. "
                               "Изменения применяются к новым и перемонтированным клипам."))
        sc.lay.addStretch(1)
        sc.lay.addWidget(button("Сохранить стиль", "primary", "check", self.save_style))
        for w in (self.size, self.outline, self.per_line):
            w.valueChanged.connect(self._preview)
        for w in (self.bold, self.upper, self.enabled):
            w.toggled.connect(self._preview)
        self.pos.valueChanged.connect(self._preview)
        self.font.currentFontChanged.connect(self._preview)
        row.addWidget(sc, 1)

        ec = Card()
        ec.lay.addWidget(h2("Текст субтитров клипа"))
        self.clip = QComboBox()
        self.clip.currentIndexChanged.connect(lambda *_: self.load_words())
        ec.lay.addWidget(self.clip)
        ec.lay.addWidget(muted("Исправьте ошибки распознавания прямо в таблице. Пустое слово — удалить."))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Начало", "Конец", "Слово"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setMinimumHeight(420)
        ec.lay.addWidget(self.table, 1)
        br = QHBoxLayout()
        br.addWidget(button("Сбросить", "", "refresh", self.reset_words))
        br.addWidget(button("Сохранить", "", "check", lambda: self.save_words(False)))
        br.addWidget(button("Сохранить и перемонтировать", "primary", "refresh", lambda: self.save_words(True)))
        ec.lay.addLayout(br)
        row.addWidget(ec, 1)
        self.body.addLayout(row)
        self._preview()

    def _style(self) -> dict:
        return {"enabled": self.enabled.isChecked(), "font": self.font.currentFont().family(),
                "font_size": self.size.value(), "bold": self.bold.isChecked(), "uppercase": self.upper.isChecked(),
                "primary_color": self.c_primary.color, "outline_color": self.c_outline.color,
                "highlight_color": self.c_hl.color, "keyword_color": self.c_kw.color, "outline": self.outline.value(),
                "words_per_line": self.per_line.value(), "position": self.pos.value() / 100,
                "animation": self.anim.currentData()}

    def _preview(self, *_):
        self.preview.set_style(self._style())

    def save_style(self):
        for k, v in self._style().items():
            settings.set("subtitles", k, v)
        settings.save()
        self.app.toast("Стиль субтитров сохранён", "success")

    def open_with(self, clip_id: int | None = None, **_):
        self._fill(clip_id)

    def on_show(self):
        self._fill(self.clip.currentData())

    def _fill(self, select=None):
        self.clip.blockSignals(True)
        self.clip.clear()
        for c in db.query("SELECT id, title, score FROM clips ORDER BY id DESC LIMIT 500"):
            self.clip.addItem(f"[{c['score']}] {c['title'][:60]}", c["id"])
        if select is not None and self.clip.findData(select) >= 0:
            self.clip.setCurrentIndex(self.clip.findData(select))
        self.clip.blockSignals(False)
        self.load_words()

    def _words(self, c: dict, original: bool = False) -> list[dict]:
        if c.get("words_override") and not original:
            return c["words_override"]
        tr = load_transcript(transcript_path(c["video_id"])) or {"segments": []}
        return words_between(tr, c["start"], c["end"])

    def load_words(self, original: bool = False):
        cid = self.clip.currentData()
        self.table.setRowCount(0)
        if cid is None:
            return
        c = db.get("clips", cid)
        words = self._words(c, original)
        self.table.setRowCount(len(words))
        for i, w in enumerate(words):
            for col, val in enumerate((f"{w['s'] - c['start']:.2f}", f"{w['e'] - c['start']:.2f}")):
                it = QTableWidgetItem(val)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setData(Qt.UserRole, w["s"] if col == 0 else w["e"])
                self.table.setItem(i, col, it)
            self.table.setItem(i, 2, QTableWidgetItem(w["w"]))

    def reset_words(self):
        self.load_words(original=True)

    def save_words(self, rerender: bool):
        cid = self.clip.currentData()
        if cid is None:
            return
        words = []
        for i in range(self.table.rowCount()):
            text = (self.table.item(i, 2).text() if self.table.item(i, 2) else "").strip()
            if not text:
                continue
            words.append({"w": text, "s": float(self.table.item(i, 0).data(Qt.UserRole)),
                          "e": float(self.table.item(i, 1).data(Qt.UserRole))})
        db.update_clip(cid, words_override=words)
        if rerender:
            jobs.enqueue("render_clip", cid)
            self.app.toast("Субтитры сохранены, клип перемонтируется", "info")
        else:
            self.app.toast("Субтитры сохранены", "success")


_ = QFontDatabase
