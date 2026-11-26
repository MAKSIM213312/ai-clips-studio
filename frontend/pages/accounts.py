from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QVBoxLayout)

from backend.jobs import jobs
from backend.publisher import account_status, connect_account, disconnect_account
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import Bridge, Card, PageHeader, button, h2, muted, run_bg
from tiktok.oauth import client_key, redirect_uri

PRIVACY_RU = {"PUBLIC_TO_EVERYONE": "Все", "MUTUAL_FOLLOW_FRIENDS": "Друзья", "FOLLOWER_OF_CREATOR": "Подписчики",
              "SELF_ONLY": "Только я"}


class AccountCard(Card):
    def __init__(self, page: "AccountsPage", acc_id: int):
        super().__init__()
        self.page = page
        self.acc_id = acc_id
        head = QHBoxLayout()
        self.avatar = QLabel()
        self.avatar.setFixedSize(56, 56)
        self.avatar.setAlignment(Qt.AlignCenter)
        self.avatar.setStyleSheet(f"background: {theme.CARD2}; border-radius: 28px; font-size: 18pt;")
        col = QVBoxLayout()
        self.name = h2("")
        self.sub = muted("", False)
        col.addWidget(self.name)
        col.addWidget(self.sub)
        head.addWidget(self.avatar)
        head.addLayout(col, 1)
        self.state = QLabel("")
        head.addWidget(self.state, 0, Qt.AlignTop)
        self.lay.addLayout(head)
        self.info = muted("")
        self.lay.addWidget(self.info)

        f = QFormLayout()
        self.label = QLineEdit()
        self.label.setPlaceholderText("Название слота, например «Подкасты»")
        self.autopost = QCheckBox("Автопостинг включён")
        self.mode = QComboBox()
        self.mode.addItem("Сначала предпросмотр и подтверждение", "review")
        self.mode.addItem("Публиковать автоматически", "auto")
        self.post_mode = QComboBox()
        self.post_mode.addItem("Сразу публиковать (Direct Post)", "direct")
        self.post_mode.addItem("Отправлять в черновики TikTok", "inbox")
        self.privacy = QComboBox()
        self.proxy = QLineEdit()
        self.proxy.setPlaceholderText("необязательно: http://host:port")
        self.proxy.setToolTip("Отдельное сетевое подключение для этого аккаунта (например, ваш статический прокси "
                              "или VPN-шлюз). Программа не меняет IP автоматически и не обходит защиту TikTok.")
        self.aigc = QCheckBox("Помечать как AI-контент")
        self.no_comment = QCheckBox("Запретить комментарии")
        self.no_duet = QCheckBox("Запретить дуэты")
        self.no_stitch = QCheckBox("Запретить stitch")
        f.addRow("Название", self.label)
        f.addRow(self.autopost)
        f.addRow("Режим", self.mode)
        f.addRow("Способ", self.post_mode)
        f.addRow("Видимость", self.privacy)
        f.addRow("Сеть", self.proxy)
        f.addRow(self.aigc)
        f.addRow(self.no_comment)
        f.addRow(self.no_duet)
        f.addRow(self.no_stitch)
        self.lay.addLayout(f)
        br = QHBoxLayout()
        self.b_connect = button("Подключить", "primary", "link", self.connect)
        self.b_check = button("Проверить", "", "refresh", lambda: jobs.enqueue("refresh_account", acc_id))
        self.b_save = button("Сохранить", "", "check", self.save)
        self.b_off = button("Отключить", "danger", None, self.disconnect)
        for b in (self.b_connect, self.b_check, self.b_save, self.b_off):
            br.addWidget(b)
        self.lay.addLayout(br)
        self._avatar_url = None
        self.load()

    def load(self):
        a = db.get("accounts", self.acc_id)
        st = account_status(a)
        connected = bool(a["connected"])
        self.name.setText(a.get("display_name") or a["label"])
        uname = f"@{a['username']}" if a.get("username") else ""
        self.sub.setText(f"Слот {self.acc_id} {('· ' + uname) if uname else ''}")
        if connected:
            self.state.setText("● подключён" if st.get("state") != "error" else "● проблема")
            self.state.setStyleSheet(f"color: {theme.OK if st.get('state') != 'error' else theme.WARN};")
            parts = [f"Подписчики: {a.get('followers') or 0}", f"Лайки: {a.get('likes') or 0}",
                     f"Видео: {a.get('video_count') or 0}"]
            if st.get("state") == "error":
                parts.append(f"⚠ {st.get('message')}")
            elif st.get("max_duration"):
                parts.append(f"Макс. длительность: {st['max_duration']} с")
            self.info.setText(" · ".join(parts))
        else:
            self.state.setText("○ не подключён")
            self.state.setStyleSheet(f"color: {theme.MUTED};")
            self.info.setText("Нажмите «Подключить» и войдите в нужный аккаунт TikTok в браузере.")
        if not a.get("avatar_url"):
            self.avatar.setText(str(self.acc_id))
        elif a["avatar_url"] != self._avatar_url:
            self._avatar_url = a["avatar_url"]
            self._load_avatar(a["avatar_url"])
        self.label.setText(a["label"] or "")
        self.autopost.setChecked(bool(a["autopost"]))
        self.mode.setCurrentIndex(max(0, self.mode.findData(a.get("mode") or "review")))
        self.post_mode.setCurrentIndex(max(0, self.post_mode.findData(a.get("post_mode") or "direct")))
        self.privacy.clear()
        opts = st.get("privacy_options") or ["SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR",
                                             "PUBLIC_TO_EVERYONE"]
        self.privacy.addItem("— выберите —", "")
        for o in opts:
            self.privacy.addItem(PRIVACY_RU.get(o, o), o)
        self.privacy.setCurrentIndex(max(0, self.privacy.findData(a.get("privacy") or "")))
        self.proxy.setText(a.get("proxy") or "")
        self.aigc.setChecked(bool(a.get("is_aigc")))
        self.no_comment.setChecked(bool(a.get("disable_comment")))
        self.no_duet.setChecked(bool(a.get("disable_duet")))
        self.no_stitch.setChecked(bool(a.get("disable_stitch")))
        self.b_connect.setText("Переподключить" if connected else "Подключить")
        self.b_check.setEnabled(connected)
        self.b_off.setEnabled(connected)
        self.autopost.setEnabled(connected)

    def _load_avatar(self, url: str):
        import requests  # noqa: WPS433

        def fetch():
            return requests.get(url, timeout=15).content

        def done(data, err):
            if err or not data:
                return
            pm = QPixmap()
            if pm.loadFromData(data):
                self.avatar.setPixmap(pm.scaled(56, 56, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        run_bg(fetch, done)

    def save(self):
        if self.autopost.isChecked() and not self.privacy.currentData() and self.post_mode.currentData() == "direct":
            QMessageBox.warning(self, "Видимость", "Выберите видимость публикаций (TikTok требует явного выбора).")
            return
        db.update("accounts", self.acc_id, {
            "label": self.label.text().strip() or f"Аккаунт {self.acc_id}", "autopost": int(self.autopost.isChecked()),
            "mode": self.mode.currentData(), "post_mode": self.post_mode.currentData(),
            "privacy": self.privacy.currentData() or "", "proxy": self.proxy.text().strip(),
            "is_aigc": int(self.aigc.isChecked()), "disable_comment": int(self.no_comment.isChecked()),
            "disable_duet": int(self.no_duet.isChecked()), "disable_stitch": int(self.no_stitch.isChecked())})
        self.page.app.toast("Настройки аккаунта сохранены", "success")
        self.load()

    def connect(self):
        if not client_key():
            QMessageBox.information(self, "Нужно TikTok-приложение",
                                    "Сначала укажите Client Key и Client Secret вашего TikTok-приложения в "
                                    "Настройках → TikTok. Инструкция — в README.md.")
            self.page.app.go("settings")
            return
        self.b_connect.setEnabled(False)
        self.b_connect.setText("Ждём входа в браузере…")
        bridge = Bridge()
        self._bridge = bridge
        bridge.done.connect(self._connected)
        connect_account(self.acc_id, lambda ok, msg: bridge.done.emit(ok, msg))

    def _connected(self, ok, msg):
        self.b_connect.setEnabled(True)
        self.page.app.toast(f"Подключено: {msg}" if ok else f"Не удалось подключить: {msg}",
                            "success" if ok else "error")
        self.load()

    def disconnect(self):
        if QMessageBox.question(self, "Отключить", "Отключить аккаунт? Очередь публикаций аккаунта остановится.") \
                == QMessageBox.Yes:
            def done(_r, err):
                if err:
                    self.page.app.toast(str(err), "error")
                self.load()
            run_bg(lambda: disconnect_account(self.acc_id), done)


class AccountsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.body.addWidget(PageHeader("TikTok Accounts", "Четыре аккаунта — отдельные очереди, расписания и статистика"))
        info = Card()
        info.lay.addWidget(muted(
            f"Подключение — через официальный вход TikTok (Login Kit) и Content Posting API. "
            f"Адрес перенаправления для кабинета разработчика: <b>{redirect_uri()}</b><br>"
            "Пока приложение не прошло проверку TikTok, ролики публикуются только с видимостью «Только я». "
            "TikTok ограничивает число публикаций через API в день — при превышении появится уведомление. "
            "Программа не подменяет IP, не меняет «отпечатки» устройства и не обходит защиту TikTok, "
            "поэтому не гарантирует отсутствие ограничений охвата."))
        self.body.addWidget(info)
        grid = QGridLayout()
        grid.setSpacing(14)
        self.cards = [AccountCard(self, i) for i in range(1, 5)]
        for i, c in enumerate(self.cards):
            grid.addWidget(c, i // 2, i % 2)
        self.body.addLayout(grid)
        self.body.addStretch(1)
        self._sig = None

    def on_show(self):
        self._sig = None
        self.refresh()

    def refresh(self):
        sig = json.dumps(db.query("SELECT id, connected, status, display_name, avatar_url, followers FROM accounts"))
        if sig != self._sig:
            self._sig = sig
            for c in self.cards:
                c.load()
