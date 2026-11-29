"""Общие элементы интерфейса: карточки, заголовки, уведомления, плеер, фоновые вызовы."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QObject, QPropertyAnimation, QPoint, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QSizePolicy, QSlider, QVBoxLayout, QWidget)

from frontend import theme


def fmt_duration(sec: float | None) -> str:
    sec = int(round(sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(b: int | None) -> str:
    b = float(b or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if b < 1024:
            return f"{b:.0f} {unit}" if unit in ("Б", "КБ") else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} ТБ"


def open_path(path: str | Path) -> None:
    p = str(path)
    if sys.platform == "win32":
        os.startfile(p)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def reveal(path: str | Path) -> None:
    p = Path(path)
    if sys.platform == "win32" and p.exists() and p.is_file():
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:
        open_path(p.parent if p.is_file() else p)


class Card(QFrame):
    def __init__(self, parent=None, name: str = "card"):
        super().__init__(parent)
        self.setObjectName(name)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(18, 16, 18, 16)
        self.lay.setSpacing(10)


class StatCard(Card):
    def __init__(self, label: str, color: str = theme.ACCENT, parent=None):
        super().__init__(parent)
        self.value = QLabel("0")
        self.value.setObjectName("statValue")
        self.value.setStyleSheet(f"color: {color};")
        lab = QLabel(label)
        lab.setObjectName("statLabel")
        self.lay.addWidget(self.value)
        self.lay.addWidget(lab)
        self.setMinimumHeight(96)

    def set(self, v) -> None:
        self.value.setText(str(v))


def h1(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("h1")
    return lab


def h2(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("h2")
    return lab


def muted(text: str, wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("muted")
    lab.setWordWrap(wrap)
    return lab


def button(text: str, kind: str = "", icon_name: str | None = None, slot: Callable | None = None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    if icon_name:
        b.setIcon(theme.icon(icon_name, "white" if kind == "primary" else theme.TEXT))
    b.setCursor(Qt.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 6)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(h1(title))
        if subtitle:
            col.addWidget(muted(subtitle))
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)


class Bridge(QObject):
    done = Signal(object, object)   # (result, error)


def run_bg(fn: Callable, on_done: Callable[[object, Exception | None], None]) -> None:
    """Выполняет fn в фоне и вызывает on_done(result, error) в потоке интерфейса."""
    bridge = Bridge()
    bridge.done.connect(lambda r, e: on_done(r, e))
    _keep.append(bridge)

    def work():
        try:
            r = fn()
            bridge.done.emit(r, None)
        except Exception as e:  # noqa: BLE001
            bridge.done.emit(None, e)
        finally:
            QTimer.singleShot(0, lambda: _keep.remove(bridge) if bridge in _keep else None)

    threading.Thread(target=work, daemon=True).start()


_keep: list[QObject] = []


class Toast(QFrame):
    """Всплывающее уведомление в правом нижнем углу."""
    COLORS = {"success": theme.OK, "error": theme.ERR, "warning": theme.WARN, "info": theme.ACCENT2}

    def __init__(self, parent: QWidget, text: str, level: str = "info", ms: int = 5000):
        super().__init__(parent)
        c = self.COLORS.get(level, theme.ACCENT2)
        self.setStyleSheet(f"QFrame {{ background: {theme.CARD2}; border: 1px solid {c}; border-radius: 12px; }}"
                           f"QLabel {{ border: none; background: transparent; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {c};")
        lab = QLabel(text)
        lab.setWordWrap(True)
        lab.setMaximumWidth(380)
        lay.addWidget(dot, 0, Qt.AlignTop)
        lay.addWidget(lab, 1)
        self.adjustSize()
        eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(eff)
        self.anim = QPropertyAnimation(eff, b"opacity", self)
        self.anim.setDuration(250)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.start()
        QTimer.singleShot(ms, self._fade)

    def _fade(self):
        self.anim.setDirection(QPropertyAnimation.Backward)
        self.anim.finished.connect(self.deleteLater)
        self.anim.start()


class ToastHost:
    def __init__(self, window: QWidget):
        self.window = window
        self.items: list[Toast] = []

    def show(self, text: str, level: str = "info") -> None:
        t = Toast(self.window, text, level)
        t.destroyed.connect(lambda *_: (self.items.remove(t) if t in self.items else None, self.layout()))
        self.items.append(t)
        t.show()
        t.raise_()
        self.layout()

    def layout(self) -> None:
        try:
            y = self.window.height() - 24
        except RuntimeError:  # окно уже закрыто
            return
        for t in reversed(self.items[-4:]):
            try:
                t.adjustSize()
                y -= t.height() + 10
                t.move(self.window.width() - t.width() - 24, y)
            except RuntimeError:
                pass


class JobRow(QFrame):
    cancel_requested = Signal(int)

    def __init__(self, job: dict, title: str, parent=None):
        super().__init__(parent)
        self.job_id = job["id"]
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        top = QHBoxLayout()
        self.title = QLabel(title)
        self.title.setStyleSheet("font-weight: 600;")
        self.pct = QLabel("")
        self.pct.setObjectName("muted")
        stop = button("", "ghost", "stop", lambda: self.cancel_requested.emit(self.job_id))
        stop.setToolTip("Остановить задачу")
        top.addWidget(self.title, 1)
        top.addWidget(self.pct)
        top.addWidget(stop)
        self.msg = muted("")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(8)
        lay.addLayout(top)
        lay.addWidget(self.bar)
        lay.addWidget(self.msg)
        self.update_job(job)

    def update_job(self, job: dict) -> None:
        p = job.get("progress") or 0
        self.bar.setValue(int(p * 1000))
        self.pct.setText(f"{int(p * 100)}%" if job["status"] == "running" else "в очереди")
        self.msg.setText(job.get("message") or "")


class VideoPlayer(QWidget):
    """Встроенный плеер (Qt Multimedia)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # noqa: WPS433
        from PySide6.QtMultimediaWidgets import QVideoWidget  # noqa: WPS433
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.video = QVideoWidget()
        self.video.setStyleSheet("background: black; border-radius: 12px;")
        self.video.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        ctr = QHBoxLayout()
        self.play_btn = button("", "", "play", self.toggle)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderMoved.connect(lambda v: self.player.setPosition(v))
        self.time = muted("0:00 / 0:00", False)
        ctr.addWidget(self.play_btn)
        ctr.addWidget(self.slider, 1)
        ctr.addWidget(self.time)
        lay.addWidget(self.video, 1)
        lay.addLayout(ctr)
        self.player.positionChanged.connect(self._pos)
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))

    def _pos(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{fmt_duration(ms / 1000)} / {fmt_duration(self.player.duration() / 1000)}")

    def load(self, path: str | None) -> None:
        self.player.stop()
        if path and Path(path).exists():
            self.player.setSource(QUrl.fromLocalFile(str(path)))
        else:
            self.player.setSource(QUrl())

    def toggle(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer  # noqa: WPS433
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def stop(self) -> None:
        self.player.stop()


def thumb_label(path: str | None, w: int, h: int) -> QLabel:
    lab = QLabel()
    lab.setFixedSize(w, h)
    lab.setAlignment(Qt.AlignCenter)
    lab.setStyleSheet(f"background: {theme.BG2}; border-radius: 10px; color: {theme.MUTED};")
    if path and Path(path).exists():
        pm = QPixmap(path).scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        lab.setPixmap(pm.copy(max(0, (pm.width() - w) // 2), max(0, (pm.height() - h) // 2), w, h))
    else:
        lab.setText("нет превью")
    return lab


def score_badge(score: int) -> QLabel:
    c = theme.OK if score >= 80 else theme.WARN if score >= 60 else theme.MUTED
    lab = QLabel(f"{score}")
    lab.setAlignment(Qt.AlignCenter)
    lab.setFixedSize(42, 26)
    lab.setStyleSheet(f"background: {c}22; color: {c}; border: 1px solid {c}66; border-radius: 8px; font-weight: 700;")
    lab.setToolTip("AI-оценка интересности (0–100)")
    return lab


def clear_layout(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


def fade_in(w: QWidget, ms: int = 220) -> None:
    eff = QGraphicsOpacityEffect(w)
    w.setGraphicsEffect(eff)
    a = QPropertyAnimation(eff, b"opacity", w)
    a.setDuration(ms)
    a.setStartValue(0.0)
    a.setEndValue(1.0)
    a.setEasingCurve(QEasingCurve.OutCubic)
    a.finished.connect(lambda: w.setGraphicsEffect(None))
    a.start()
    w._fade_anim = a  # noqa: SLF001
    _ = QPoint
