"""Окно настройки баннера: картинка (логотип, реклама) и/или текстовая плашка поверх видео."""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QSlider, QSpinBox, QVBoxLayout, QWidget)

from app.config import settings
from app.paths import DATA_DIR
from frontend import theme
from frontend.pages.subtitles_page import ColorButton
from frontend.widgets import button, h2, muted

BANNERS_DIR = DATA_DIR / "assets" / "banners"


class BannerPreview(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(216, 384)
        self.cfg: dict = {}
        self.pix: QPixmap | None = None

    def set_cfg(self, cfg: dict):
        self.cfg = cfg
        img = cfg.get("image")
        self.pix = QPixmap(img) if img and Path(img).exists() else None
        self.update()

    def paintEvent(self, e):  # noqa: N802
        c = self.cfg
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#2b2f3a"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(self.rect(), 14, 14)
        p.setPen(QColor(theme.MUTED))
        p.drawText(self.rect(), Qt.AlignCenter, "видео")
        scale = self.width() / 1080
        y = self.height() * float(c.get("position", 0.12))
        img_h = 0.0
        if self.pix and not self.pix.isNull():
            w = self.width() * float(c.get("image_width", 0.45))
            img_h = w * self.pix.height() / max(1, self.pix.width())
            p.setOpacity(float(c.get("opacity", 1.0)))
            p.drawPixmap(QRectF((self.width() - w) / 2, y - img_h / 2, w, img_h).toRect(), self.pix)
            p.setOpacity(1.0)
        text = (c.get("text") or "").strip()
        if text:
            f = QFont(settings.get("subtitles", "font") or "Arial")
            f.setPixelSize(max(6, int(int(c.get("text_size", 58)) * scale)))
            f.setBold(True)
            p.setFont(f)
            m = p.fontMetrics()
            tw, th = m.horizontalAdvance(text), m.height()
            ty = y + (img_h / 2 + 70 * scale if img_h else 0)
            box = QColor(c.get("box_color", "#7C5CFF"))
            box.setAlphaF(float(c.get("box_opacity", 0.85)))
            pad = 18 * scale
            p.setPen(Qt.NoPen)
            p.setBrush(box)
            p.drawRect(QRectF((self.width() - tw) / 2 - pad, ty - th / 2 - pad, tw + 2 * pad, th + 2 * pad))
            p.setPen(QColor(c.get("text_color", "#FFFFFF")))
            p.drawText(QRectF(0, ty - th / 2, self.width(), th), Qt.AlignCenter, text)
        p.end()


class BannerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Баннер на видео")
        self.setMinimumWidth(720)
        self.setStyleSheet(f"QDialog {{ background: {theme.CARD}; }}")
        b = settings.section("banner")
        self.image_path = b.get("image") or ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.addWidget(h2("Баннер на видео"))
        lay.addWidget(muted("Картинка (логотип, «Подпишись», реклама) и/или текстовая плашка поверх клипа. "
                            "Лучше всего подходит PNG с прозрачным фоном. Эмодзи в тексте могут не отображаться."))
        row = QHBoxLayout()
        f = QFormLayout()
        self.enabled = QCheckBox("Добавлять баннер во все новые клипы")
        self.enabled.setChecked(bool(b.get("enabled")))
        f.addRow(self.enabled)

        irow = QHBoxLayout()
        self.img_label = QLabel()
        self.img_label.setObjectName("muted")
        irow.addWidget(self.img_label, 1)
        irow.addWidget(button("Выбрать…", "", "folder", self.pick_image))
        irow.addWidget(button("Убрать", "ghost", None, self.clear_image))
        f.addRow("Картинка", irow)
        self.img_w = self._slider(15, 100, int(float(b.get("image_width", 0.45)) * 100))
        f.addRow("Размер картинки", self.img_w)
        self.opacity = self._slider(20, 100, int(float(b.get("opacity", 1.0)) * 100))
        f.addRow("Непрозрачность", self.opacity)

        self.text = QLineEdit(b.get("text") or "")
        self.text.setPlaceholderText("например: Ссылка в профиле")
        self.text.textChanged.connect(self._preview)
        f.addRow("Текст", self.text)
        self.text_size = QSpinBox()
        self.text_size.setRange(24, 140)
        self.text_size.setValue(int(b.get("text_size", 58)))
        self.text_size.valueChanged.connect(self._preview)
        f.addRow("Размер текста", self.text_size)
        crow = QHBoxLayout()
        self.c_text = ColorButton(b.get("text_color", "#FFFFFF"), self._preview)
        self.c_box = ColorButton(b.get("box_color", "#7C5CFF"), self._preview)
        crow.addWidget(muted("текст", False))
        crow.addWidget(self.c_text)
        crow.addWidget(muted("плашка", False))
        crow.addWidget(self.c_box)
        crow.addStretch(1)
        f.addRow("Цвета", crow)
        self.box_op = self._slider(0, 100, int(float(b.get("box_opacity", 0.85)) * 100))
        f.addRow("Плотность плашки", self.box_op)

        self.pos = self._slider(3, 95, int(float(b.get("position", 0.12)) * 100))
        f.addRow("Высота (верх → низ)", self.pos)
        srow = QHBoxLayout()
        self.show_mode = QComboBox()
        for k, t in (("always", "Всё время"), ("start", "Первые N секунд"), ("end", "Последние N секунд")):
            self.show_mode.addItem(t, k)
        self.show_mode.setCurrentIndex(max(0, self.show_mode.findData(b.get("show", "always"))))
        self.seconds = QSpinBox()
        self.seconds.setRange(1, 60)
        self.seconds.setSuffix(" с")
        self.seconds.setValue(int(b.get("seconds", 5)))
        self.show_mode.currentIndexChanged.connect(self._mode)
        srow.addWidget(self.show_mode, 1)
        srow.addWidget(self.seconds)
        f.addRow("Когда показывать", srow)
        row.addLayout(f, 1)
        self.preview = BannerPreview()
        row.addWidget(self.preview, 0, Qt.AlignTop)
        lay.addLayout(row)
        lay.addWidget(muted("Совет: не ставьте баннер в самый низ — там подпись и кнопки TikTok. "
                            "Изменения применяются к новым и перемонтированным клипам."))
        br = QHBoxLayout()
        br.addStretch(1)
        br.addWidget(button("Отмена", "", None, self.reject))
        br.addWidget(button("Сохранить", "primary", "check", self.save))
        lay.addLayout(br)
        self._update_img_label()
        self._mode()
        self._preview()

    def _slider(self, lo, hi, val):
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setValue(val)
        s.valueChanged.connect(self._preview)
        return s

    def _mode(self, *_):
        self.seconds.setEnabled(self.show_mode.currentData() != "always")

    def _update_img_label(self):
        self.img_label.setText(Path(self.image_path).name if self.image_path else "не выбрана")

    def pick_image(self):
        f, _ = QFileDialog.getOpenFileName(self, "Картинка для баннера", str(Path.home()),
                                           "Картинки (*.png *.jpg *.jpeg *.webp)")
        if not f:
            return
        BANNERS_DIR.mkdir(parents=True, exist_ok=True)
        dst = BANNERS_DIR / Path(f).name
        if Path(f).resolve() != dst.resolve():
            shutil.copy2(f, dst)
        self.image_path = str(dst)
        self._update_img_label()
        self._preview()

    def clear_image(self):
        self.image_path = ""
        self._update_img_label()
        self._preview()

    def cfg(self) -> dict:
        return {"enabled": self.enabled.isChecked(), "image": self.image_path,
                "image_width": self.img_w.value() / 100, "opacity": self.opacity.value() / 100,
                "text": self.text.text().strip(), "text_size": self.text_size.value(),
                "text_color": self.c_text.color, "box_color": self.c_box.color,
                "box_opacity": self.box_op.value() / 100, "position": self.pos.value() / 100,
                "show": self.show_mode.currentData(), "seconds": self.seconds.value()}

    def _preview(self, *_):
        if hasattr(self, "preview"):
            self.preview.set_cfg(self.cfg())

    def save(self):
        for k, v in self.cfg().items():
            settings.set("banner", k, v)
        settings.save()
        self.accept()
