"""Тёмная премиальная тема (QSS) и SVG-иконки меню."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

BG = "#0B0B0F"
BG2 = "#121218"
CARD = "#17171F"
CARD2 = "#1E1E28"
BORDER = "#2A2A36"
TEXT = "#ECECF1"
MUTED = "#8B8B9A"
ACCENT = "#7C5CFF"
ACCENT2 = "#00D4C8"
OK = "#2BD576"
WARN = "#FFB020"
ERR = "#FF4D67"


def qss(accent: str = ACCENT) -> str:
    from app.paths import ASSETS_DIR  # noqa: WPS433
    up = (ASSETS_DIR / "icons" / "up.svg").as_posix()
    down = (ASSETS_DIR / "icons" / "down.svg").as_posix()
    check = (ASSETS_DIR / "icons" / "check.svg").as_posix()
    return f"""
* {{ font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', Arial; font-size: 10pt; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QWidget#content {{ background: {BG}; }}
QFrame#sidebar {{ background: {BG2}; border-right: 1px solid {BORDER}; }}
QLabel#logo {{ font-size: 15pt; font-weight: 700; padding: 6px 4px; }}
QLabel#logoSub {{ color: {MUTED}; font-size: 8.5pt; padding-left: 4px; }}
QPushButton#nav {{ text-align: left; padding: 10px 14px; border: none; border-radius: 10px;
    color: {MUTED}; background: transparent; font-size: 10.5pt; }}
QPushButton#nav:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: {CARD2}; color: {TEXT}; font-weight: 600; }}
QLabel#h1 {{ font-size: 20pt; font-weight: 700; }}
QLabel#h2 {{ font-size: 13pt; font-weight: 600; }}
QLabel#muted, QLabel.muted {{ color: {MUTED}; }}
QLabel#statValue {{ font-size: 22pt; font-weight: 700; }}
QLabel#statLabel {{ color: {MUTED}; font-size: 9pt; }}
QLabel#badge {{ background: {CARD2}; border-radius: 8px; padding: 2px 8px; font-size: 8.5pt; }}
QFrame#card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 16px; }}
QFrame#card:hover {{ border-color: #3A3A4A; }}
QFrame#hero {{ border-radius: 18px; border: 1px solid {BORDER};
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #241a4d, stop:0.55 #15151d, stop:1 #0e2a2a); }}
QPushButton {{ background: {CARD2}; border: 1px solid {BORDER}; border-radius: 10px; padding: 8px 16px; }}
QPushButton:hover {{ border-color: {accent}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: #55555f; border-color: #22222b; }}
QPushButton#primary {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent}, stop:1 #9B7BFF);
    border: none; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8C70FF, stop:1 #ae94ff); }}
QPushButton#primary:disabled {{ background: #3a3360; color: #9a96b0; }}
QPushButton#danger {{ border-color: #4a2030; color: {ERR}; }}
QPushButton#danger:hover {{ border-color: {ERR}; }}
QPushButton#ghost {{ background: transparent; border: none; color: {MUTED}; padding: 4px 8px; }}
QPushButton#ghost:hover {{ color: {TEXT}; }}
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTimeEdit {{
    background: {BG2}; border: 1px solid {BORDER}; border-radius: 10px; padding: 7px 10px;
    selection-background-color: {accent}; }}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {accent}; }}
QLineEdit#bigInput {{ font-size: 12pt; padding: 12px 14px; border-radius: 12px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({down}); width: 10px; height: 6px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; background: transparent; width: 20px; }}
QAbstractSpinBox::up-arrow {{ image: url({up}); width: 10px; height: 6px; }}
QAbstractSpinBox::down-arrow {{ image: url({down}); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER}; selection-background-color: {CARD2}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {BORDER}; background: {BG2}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; image: url({check}); }}
QTableView::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {BORDER}; background: {BG2}; }}
QTableView::indicator:checked {{ background: {accent}; border-color: {accent}; image: url({check}); }}
QProgressBar {{ background: {BG2}; border: none; border-radius: 4px; height: 8px; text-align: center; font-size: 1px; color: transparent; }}
QProgressBar::chunk {{ border-radius: 4px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent}, stop:1 {ACCENT2}); }}
QTableWidget, QListWidget, QTreeWidget {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px;
    gridline-color: {BORDER}; alternate-background-color: #1a1a22; }}
QTableWidget::item, QListWidget::item {{ padding: 6px; }}
QTableWidget::item:selected, QListWidget::item:selected {{ background: {CARD2}; color: {TEXT}; }}
QHeaderView::section {{ background: {CARD}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 8px; font-weight: 600; }}
QTableCornerButton::section {{ background: {CARD}; border: none; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #33333f; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #4a4a5a; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #33333f; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 16px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {accent}; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 7px; background: {accent}; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QToolTip {{ background: {CARD2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px; border-radius: 6px; }}
QMessageBox {{ background: {CARD}; }}
QMenu {{ background: {CARD}; border: 1px solid {BORDER}; padding: 4px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {CARD2}; }}
"""


_ICONS = {
    "dashboard": '<rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/>',
    "new": '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
    "ai": '<path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M18 15l.8 2.2L21 18l-2.2.8L18 21l-.8-2.2L15 18l2.2-.8z"/>',
    "clips": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M10 9l5 3-5 3z"/>',
    "editor": '<circle cx="6" cy="7" r="3"/><circle cx="6" cy="17" r="3"/><path d="M8.5 8.5L20 18M8.5 15.5L20 6"/>',
    "subs": '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M7 15h4M13 15h4M7 11h10"/>',
    "accounts": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.5 3.4-5.5 6.5-5.5s5.7 2 6.5 5.5"/><path d="M16 4.5a3.5 3.5 0 010 7M18 14.6c2 .7 3.2 2.6 3.6 5.4"/>',
    "auto": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "analytics": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"/>',
    "play": '<path d="M7 4l13 8-13 8z"/>',
    "folder": '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    "upload": '<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',
    "link": '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "refresh": '<path d="M20 11a8 8 0 10-2.3 5.7M20 4v7h-7"/>',
    "check": '<path d="M5 12l5 5L20 7"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/>',
    "bell": '<path d="M6 8a6 6 0 0112 0c0 7 3 8 3 8H3s3-1 3-8M10 20a2 2 0 004 0"/>',
}


def icon(name: str, color: str = TEXT, size: int = 20) -> QIcon:
    body = _ICONS.get(name, _ICONS["dashboard"])
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    ren = QSvgRenderer(QByteArray(svg.encode()))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    ren.render(p)
    p.end()
    ic = QIcon(pm)
    return ic


def app_icon() -> QIcon:
    size = 256
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    from PySide6.QtGui import QLinearGradient, QBrush, QPainterPath  # noqa: WPS433
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor(ACCENT))
    g.setColorAt(1, QColor(ACCENT2))
    p.setBrush(QBrush(g))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(8, 8, size - 16, size - 16, 56, 56)
    path = QPainterPath()
    path.moveTo(98, 70)
    path.lineTo(190, 128)
    path.lineTo(98, 186)
    path.closeSubpath()
    p.setBrush(QColor("white"))
    p.drawPath(path)
    p.end()
    return QIcon(pm)
