"""Главное окно: левое меню, страницы, уведомления, таймеры планировщика."""
from __future__ import annotations

import logging

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from app import APP_NAME, __version__
from backend.jobs import jobs
from database.db import db
from frontend import theme
from frontend.widgets import ToastHost, fade_in

log = logging.getLogger(__name__)

NAV = [
    ("dashboard", "Dashboard", "dashboard"),
    ("new", "Новое видео", "new"),
    ("analysis", "AI Analysis", "ai"),
    ("clips", "Мои клипы", "clips"),
    ("editor", "Video Editor", "editor"),
    ("subtitles", "Субтитры", "subs"),
    ("accounts", "TikTok Accounts", "accounts"),
    ("autopublish", "Автопубликация", "auto"),
    ("analytics", "Аналитика", "analytics"),
    ("settings", "Настройки", "settings"),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME}")
        self.setWindowIcon(theme.app_icon())
        self.resize(1360, 860)
        self.setMinimumSize(1024, 640)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ----- левое меню -----
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(230)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 20, 14, 16)
        sl.setSpacing(4)
        logo = QLabel(f"<span style='color:{theme.ACCENT}'>●</span> AI Clips Studio")
        logo.setObjectName("logo")
        sub = QLabel(f"версия {__version__}")
        sub.setObjectName("logoSub")
        sl.addWidget(logo)
        sl.addWidget(sub)
        sl.addSpacing(18)
        self.group = QButtonGroup(self)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, label, ic in NAV:
            b = QPushButton(f"  {label}")
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setIcon(theme.icon(ic, theme.MUTED))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.group.addButton(b)
            self.nav_buttons[key] = b
            sl.addWidget(b)
        sl.addStretch(1)
        self.jobs_label = QLabel("")
        self.jobs_label.setObjectName("logoSub")
        self.jobs_label.setWordWrap(True)
        sl.addWidget(self.jobs_label)
        lay.addWidget(side)

        # ----- страницы -----
        from frontend.pages.accounts import AccountsPage  # noqa: WPS433
        from frontend.pages.analysis import AnalysisPage  # noqa: WPS433
        from frontend.pages.analytics import AnalyticsPage  # noqa: WPS433
        from frontend.pages.autopublish import AutopublishPage  # noqa: WPS433
        from frontend.pages.clips import ClipsPage  # noqa: WPS433
        from frontend.pages.dashboard import DashboardPage  # noqa: WPS433
        from frontend.pages.editor import EditorPage  # noqa: WPS433
        from frontend.pages.new_video import NewVideoPage  # noqa: WPS433
        from frontend.pages.settings_page import SettingsPage  # noqa: WPS433
        from frontend.pages.subtitles_page import SubtitlesPage  # noqa: WPS433

        self.stack = QStackedWidget()
        self.pages = {
            "dashboard": DashboardPage(self), "new": NewVideoPage(self), "analysis": AnalysisPage(self),
            "clips": ClipsPage(self), "editor": EditorPage(self), "subtitles": SubtitlesPage(self),
            "accounts": AccountsPage(self), "autopublish": AutopublishPage(self),
            "analytics": AnalyticsPage(self), "settings": SettingsPage(self),
        }
        for p in self.pages.values():
            self.stack.addWidget(p)
        lay.addWidget(self.stack, 1)
        self.toasts = ToastHost(self)
        self.current = ""

        # ----- таймеры -----
        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self._tick_ui)
        self.ui_timer.start(1000)
        self.sched_timer = QTimer(self)
        self.sched_timer.timeout.connect(self._tick_scheduler)
        self.sched_timer.start(30_000)
        QTimer.singleShot(3000, self._tick_scheduler)
        self._last_notif = db.scalar("SELECT MAX(id) FROM notifications") or 0
        self.go("dashboard")

    # ---- навигация ----
    def go(self, key: str, **kwargs) -> None:
        page = self.pages[key]
        for k, b in self.nav_buttons.items():
            b.setChecked(k == key)
            ic = dict((n[0], n[2]) for n in NAV)[k]
            b.setIcon(theme.icon(ic, theme.TEXT if k == key else theme.MUTED))
        if kwargs and hasattr(page, "open_with"):
            page.open_with(**kwargs)
        if self.current != key:
            old = self.pages.get(self.current)
            if old is not None and hasattr(old, "on_hide"):
                old.on_hide()
            self.stack.setCurrentWidget(page)
            fade_in(page)
            self.current = key
        page.on_show()

    # ---- обновления ----
    def check_updates_on_start(self) -> None:
        from app.updater import can_self_update, latest, local_version  # noqa: WPS433
        from frontend.widgets import run_bg  # noqa: WPS433
        if not can_self_update():
            return

        def done(info, err):
            if err or not info:
                log.info("Проверка обновлений: %s", err)
                return
            if info["sha"] != local_version():
                from PySide6.QtWidgets import QMessageBox  # noqa: WPS433
                r = QMessageBox.question(self, "Доступно обновление",
                                         f"Есть новая версия программы от {info['date']}:\n«{info['message']}»\n\n"
                                         "Обновить сейчас? Видео, настройки и ключи сохранятся.")
                if r == QMessageBox.Yes:
                    self.run_update(info["sha"])
        QTimer.singleShot(4000, lambda: run_bg(latest, done))

    def run_update(self, sha: str) -> None:
        from PySide6.QtWidgets import QMessageBox, QProgressDialog  # noqa: WPS433

        from app.updater import apply_update, restart  # noqa: WPS433
        from frontend.widgets import Bridge, run_bg  # noqa: WPS433
        if [j for j in jobs.active() if j["status"] == "running"]:
            if QMessageBox.question(self, "Идёт обработка", "Сейчас обрабатывается видео. Обновить всё равно? "
                                    "Обработка продолжится после перезапуска.") != QMessageBox.Yes:
                return
        dlg = QProgressDialog("Обновление…", None, 0, 0, self)
        dlg.setWindowTitle("Обновление программы")
        dlg.setMinimumWidth(380)
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.show()
        bridge = Bridge()
        self._upd_bridge = bridge
        bridge.done.connect(lambda msg, _: dlg.setLabelText(msg))

        def done(_r, err):
            dlg.close()
            if err:
                QMessageBox.warning(self, "Обновление", str(err))
                return
            QMessageBox.information(self, "Обновление", "Программа обновлена и сейчас перезапустится.")
            restart()
            self.close()
        run_bg(lambda: apply_update(sha, lambda m: bridge.done.emit(m, None)), done)

    def toast(self, text: str, level: str = "info") -> None:
        self.toasts.show(text, level)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self.toasts.layout()

    # ---- таймеры ----
    def _tick_ui(self) -> None:
        try:
            page = self.pages.get(self.current)
            if page is not None:
                page.refresh()
            act = jobs.active()
            running = [j for j in act if j["status"] == "running"]
            if act:
                j = running[0] if running else act[0]
                self.jobs_label.setText(f"⏳ Задач: {len(act)}\n{(j.get('message') or '')[:60]} "
                                        f"{int((j.get('progress') or 0) * 100)}%")
            else:
                self.jobs_label.setText("")
            for n in db.query("SELECT * FROM notifications WHERE id>? ORDER BY id", (self._last_notif,)):
                self._last_notif = n["id"]
                self.toast(n["text"], n["level"])
        except Exception:
            log.exception("Ошибка обновления интерфейса")

    def _tick_scheduler(self) -> None:
        from backend.publisher import scheduler_tick  # noqa: WPS433
        try:
            scheduler_tick()
        except Exception:
            log.exception("Ошибка планировщика")

    def closeEvent(self, e):  # noqa: N802
        running = [j for j in jobs.active() if j["status"] == "running"]
        if running:
            from PySide6.QtWidgets import QMessageBox  # noqa: WPS433
            r = QMessageBox.question(self, "Идёт обработка",
                                     "Сейчас выполняются задачи. Закрыть программу?\n"
                                     "Они продолжатся автоматически при следующем запуске.")
            if r != QMessageBox.Yes:
                e.ignore()
                return
        for p in self.pages.values():
            if hasattr(p, "on_hide"):
                p.on_hide()
        jobs.shutdown()
        e.accept()
