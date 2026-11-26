from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, available_timezones

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QHeaderView,
                               QLineEdit, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from backend.jobs import jobs
from backend.publisher import publish_now, schedule_slots
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, button, h2, muted

DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
POST_STATUS = {"awaiting_approval": ("Ждёт подтверждения", theme.WARN), "queued": ("В очереди", theme.ACCENT2),
               "uploading": ("Загрузка…", theme.ACCENT), "processing": ("TikTok обрабатывает…", theme.ACCENT),
               "published": ("Опубликовано", theme.OK), "inbox": ("В черновиках TikTok", theme.OK),
               "failed": ("Ошибка", theme.ERR), "cancelled": ("Отменено", theme.MUTED)}
COMMON_TZ = ["Europe/Kyiv", "Europe/Warsaw", "Europe/Berlin", "Europe/London", "Europe/Moscow", "America/New_York",
             "America/Los_Angeles", "Asia/Dubai", "UTC"]


def _local(iso: str | None, tz: str = "Europe/Kyiv") -> str:
    if not iso:
        return "по слоту"
    try:
        return datetime.fromisoformat(iso).astimezone(ZoneInfo(tz)).strftime("%d.%m %H:%M")
    except Exception:
        return iso


class ScheduleEditor(QWidget):
    def __init__(self, page, acc_id: int):
        super().__init__()
        self.page = page
        self.acc_id = acc_id
        lay = QHBoxLayout(self)
        f = QFormLayout()
        self.per_day = QSpinBox()
        self.per_day.setRange(0, 15)
        self.times = QLineEdit()
        self.times.setPlaceholderText("12:00, 19:00")
        self.interval = QSpinBox()
        self.interval.setRange(10, 1440)
        self.interval.setSuffix(" мин")
        self.tz = QComboBox()
        self.tz.setEditable(True)
        self.tz.addItems(COMMON_TZ + sorted(available_timezones() - set(COMMON_TZ)))
        days = QHBoxLayout()
        self.days = []
        for i, d in enumerate(DAYS):
            cb = QCheckBox(d)
            self.days.append(cb)
            days.addWidget(cb)
        f.addRow("Роликов в день", self.per_day)
        f.addRow("Время публикаций", self.times)
        f.addRow("Интервал (если времени меньше, чем роликов)", self.interval)
        f.addRow("Дни недели", days)
        f.addRow("Часовой пояс", self.tz)
        f.addRow(button("Сохранить расписание", "primary", "check", self.save))
        lay.addLayout(f, 2)
        col = QVBoxLayout()
        col.addWidget(muted("Ближайшие публикации:", False))
        self.preview = muted("")
        col.addWidget(self.preview)
        col.addStretch(1)
        lay.addLayout(col, 1)
        self.load()

    def load(self):
        a = db.get("accounts", self.acc_id)
        self.per_day.setValue(int(a.get("per_day") or 0))
        self.times.setText(", ".join(a.get("times") or []))
        self.interval.setValue(int(a.get("min_interval") or 120))
        for i, cb in enumerate(self.days):
            cb.setChecked(i in (a.get("days") or []))
        self.tz.setCurrentText(a.get("timezone") or "Europe/Kyiv")
        self._preview(a)

    def _preview(self, a):
        try:
            tz = ZoneInfo(a.get("timezone") or "Europe/Kyiv")
        except Exception:
            self.preview.setText("Неизвестный часовой пояс")
            return
        now = datetime.now(tz)
        out = []
        for d in range(7):
            day = now + timedelta(days=d)
            if day.weekday() not in (a.get("days") or []):
                continue
            for s in schedule_slots(a, day.replace(tzinfo=None)):
                if s > now:
                    out.append(f"{DAYS[s.weekday()]} {s.strftime('%d.%m %H:%M')}")
            if len(out) >= 6:
                break
        state = "" if a.get("autopost") else "\n(автопостинг выключен — включите в TikTok Accounts)"
        self.preview.setText("\n".join(out[:6]) + state if out else "Нет слотов" + state)

    def save(self):
        times = []
        for t in self.times.text().replace(";", ",").split(","):
            t = t.strip()
            try:
                h, m = (int(x) for x in t.split(":"))
                assert 0 <= h < 24 and 0 <= m < 60
                times.append(f"{h:02d}:{m:02d}")
            except Exception:
                if t:
                    self.page.app.toast(f"Неверное время «{t}» — формат ЧЧ:ММ", "warning")
                    return
        tz = self.tz.currentText().strip()
        try:
            ZoneInfo(tz)
        except Exception:
            self.page.app.toast("Неизвестный часовой пояс", "warning")
            return
        db.update("accounts", self.acc_id, {"per_day": self.per_day.value(), "times": sorted(set(times)),
                                            "min_interval": self.interval.value(),
                                            "days": [i for i, cb in enumerate(self.days) if cb.isChecked()],
                                            "timezone": tz})
        self.page.app.toast("Расписание сохранено", "success")
        self.load()


class AutopublishPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.body.addWidget(PageHeader("Автопубликация", "Расписание каждого аккаунта и очередь роликов"))
        sc = Card()
        sc.lay.addWidget(h2("Расписание"))
        sc.lay.addWidget(muted("В назначенное время программа берёт следующий ролик из очереди аккаунта, а если "
                               "очередь пуста — лучший ещё не опубликованный клип. Компьютер и программа должны быть "
                               "включены; пропущенный слот публикуется, если программу открыть в течение 2 часов."))
        self.tabs = QTabWidget()
        self.editors = []
        for i in range(1, 5):
            ed = ScheduleEditor(self, i)
            self.editors.append(ed)
            self.tabs.addTab(ed, f"Аккаунт {i}")
        sc.lay.addWidget(self.tabs)
        self.body.addWidget(sc)

        qc = Card()
        qh = QHBoxLayout()
        qh.addWidget(h2("Очередь"), 1)
        self.acc_filter = QComboBox()
        self.acc_filter.currentIndexChanged.connect(lambda *_: self.reload())
        qh.addWidget(self.acc_filter)
        qc.lay.addLayout(qh)
        self.queue = self._table(["Клип", "Аккаунт", "Когда", "Статус", ""])
        qc.lay.addWidget(self.queue)
        self.body.addWidget(qc)

        hc = Card()
        hc.lay.addWidget(h2("История публикаций"))
        self.history = self._table(["Клип", "Аккаунт", "Дата", "Статус", ""])
        hc.lay.addWidget(self.history)
        self.body.addWidget(hc)
        self._sig = None

    def _table(self, headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, len(headers)):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setShowGrid(False)
        t.setMinimumHeight(240)
        return t

    def on_show(self):
        accs = db.query("SELECT * FROM accounts ORDER BY id")
        for i, a in enumerate(accs):
            self.tabs.setTabText(i, (a.get("display_name") or a["label"])[:18])
            self.editors[i].load()
        cur = self.acc_filter.currentData()
        self.acc_filter.blockSignals(True)
        self.acc_filter.clear()
        self.acc_filter.addItem("Все аккаунты", 0)
        for a in accs:
            self.acc_filter.addItem(a.get("display_name") or a["label"], a["id"])
        self.acc_filter.setCurrentIndex(max(0, self.acc_filter.findData(cur)))
        self.acc_filter.blockSignals(False)
        self.reload()

    def refresh(self):
        sig = json.dumps(db.query("SELECT id, status, scheduled_at FROM posts ORDER BY id"))
        if sig != self._sig:
            self.reload()

    def reload(self):
        self._sig = json.dumps(db.query("SELECT id, status, scheduled_at FROM posts ORDER BY id"))
        acc = self.acc_filter.currentData() or 0
        cond = "AND p.account_id=?" if acc else ""
        params = (acc,) if acc else ()
        base = """SELECT p.*, c.title, a.display_name, a.label, a.username, a.timezone FROM posts p
                  JOIN clips c ON c.id=p.clip_id JOIN accounts a ON a.id=p.account_id WHERE """
        q = db.query(base + f"p.status IN ('awaiting_approval','queued','uploading','processing') {cond} "
                            "ORDER BY COALESCE(p.scheduled_at,'9999'), p.id", params)
        h = db.query(base + f"p.status IN ('published','inbox','failed','cancelled') {cond} "
                            "ORDER BY p.id DESC LIMIT 200", params)
        self._fill(self.queue, q, True)
        self._fill(self.history, h, False)

    def _fill(self, t: QTableWidget, rows, queue: bool):
        t.setRowCount(len(rows))
        for i, p in enumerate(rows):
            t.setItem(i, 0, QTableWidgetItem(p["title"] or ""))
            t.setItem(i, 1, QTableWidgetItem(p.get("display_name") or p["label"]))
            when = p["scheduled_at"] if queue else (p.get("published_at") or p.get("created_at"))
            t.setItem(i, 2, QTableWidgetItem(_local(when, p.get("timezone") or "Europe/Kyiv")))
            text, color = POST_STATUS.get(p["status"], (p["status"], theme.MUTED))
            it = QTableWidgetItem(text)
            it.setForeground(QColor(color))
            if p.get("error"):
                it.setToolTip(p["error"])
                it.setText(f"{text}: {p['error'][:60]}")
            t.setItem(i, 3, it)
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(4, 0, 4, 0)
            lay.setSpacing(4)
            pid = p["id"]
            if queue:
                if p["status"] == "awaiting_approval":
                    lay.addWidget(button("Одобрить", "", "check", lambda _=False, x=pid: self._approve(x)))
                if p["status"] in ("awaiting_approval", "queued"):
                    lay.addWidget(button("Сейчас", "primary", None, lambda _=False, x=pid: self._now(x)))
                    lay.addWidget(button("Предпросмотр", "", "play",
                                         lambda _=False, c=p["clip_id"]: self.app.go("editor", clip_id=c)))
                    lay.addWidget(button("", "danger", "trash", lambda _=False, x=pid: self._cancel(x)))
                else:
                    lay.addWidget(button("", "ghost", "stop",
                                         lambda _=False, x=pid: jobs.cancel_for("publish_post", x)))
            else:
                if p["status"] == "failed":
                    lay.addWidget(button("Повторить", "", "refresh", lambda _=False, x=pid: self._now(x)))
                if p.get("post_id") and p.get("username"):
                    url = f"https://www.tiktok.com/@{p['username']}/video/{p['post_id']}"
                    lay.addWidget(button("Открыть", "", "link",
                                         lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u))))
            t.setCellWidget(i, 4, w)
            t.setRowHeight(i, 44)

    def _approve(self, pid):
        db.update("posts", pid, {"status": "queued"})
        self.app.toast("Одобрено — опубликуется по расписанию", "success")
        self.reload()

    def _now(self, pid):
        publish_now(pid)
        self.app.toast("Публикация запущена", "info")
        self.reload()

    def _cancel(self, pid):
        db.update("posts", pid, {"status": "cancelled"})
        self.reload()


_ = Qt
