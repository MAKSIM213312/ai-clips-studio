from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget


class Page(QWidget):
    """Базовая страница: прокручиваемая область с отступами."""
    title = ""

    def __init__(self, app, scroll: bool = True):
        super().__init__()
        self.app = app  # главное окно: навигация, уведомления
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        inner.setObjectName("content")
        self.body = QVBoxLayout(inner)
        self.body.setContentsMargins(32, 28, 32, 28)
        self.body.setSpacing(16)
        if scroll:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setWidget(inner)
            outer.addWidget(sa)
        else:
            outer.addWidget(inner)

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:  # вызывается таймером, пока страница открыта
        pass
