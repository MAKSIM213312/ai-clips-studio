from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QMenu, QMessageBox, QVBoxLayout, QWidget

from backend.jobs import jobs
from backend.publisher import create_post, publish_now
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import (Card, PageHeader, button, clear_layout, fmt_duration, muted, open_path, reveal,
                              score_badge, thumb_label)
from app.paths import CLIPS_DIR

STATUS = {"pending": ("Ожидает монтажа", theme.MUTED), "rendering": ("Монтируется…", theme.ACCENT2),
          "rendered": ("Готов", theme.OK), "failed": ("Ошибка", theme.ERR)}


class ClipCard(Card):
    def __init__(self, page: "ClipsPage", c: dict):
        super().__init__()
        self.setFixedWidth(250)
        self.lay.setContentsMargins(12, 12, 12, 12)
        top = QHBoxLayout()
        top.addWidget(thumb_label(c.get("thumb"), 120, 213))
        side = QVBoxLayout()
        side.addWidget(score_badge(c["score"]))
        st, col = STATUS.get(c["status"], (c["status"], theme.MUTED))
        sl = QLabel(st)
        sl.setStyleSheet(f"color: {col}; font-size: 9pt;")
        if c.get("error"):
            sl.setToolTip(c["error"])
        side.addWidget(sl)
        side.addWidget(muted(fmt_duration(c.get("rendered_duration") or (c["end"] - c["start"])), False))
        posts = db.query("""SELECT p.status, a.display_name, a.label FROM posts p JOIN accounts a ON a.id=p.account_id
                            WHERE p.clip_id=? AND p.status!='cancelled'""", (c["id"],))
        for p in posts[:3]:
            name = (p["display_name"] or p["label"])[:12]
            icon = {"published": "✅", "inbox": "📥", "failed": "⚠"}.get(p["status"], "🕒")
            side.addWidget(muted(f"{icon} {name}", False))
        side.addStretch(1)
        top.addLayout(side)
        self.lay.addLayout(top)
        t = QLabel(c["title"] or "Без названия")
        t.setWordWrap(True)
        t.setStyleSheet("font-weight: 600;")
        t.setMinimumHeight(36)
        self.lay.addWidget(t)
        row = QHBoxLayout()
        row.setSpacing(4)
        ready = c["status"] == "rendered" and c.get("path") and Path(c["path"]).exists()
        b_play = button("", "", "play", lambda: open_path(c["path"]))
        b_play.setToolTip("Смотреть")
        b_play.setEnabled(bool(ready))
        b_edit = button("", "", "editor", lambda: page.app.go("editor", clip_id=c["id"]))
        b_edit.setToolTip("Редактировать")
        b_dir = button("", "", "folder", lambda: reveal(c["path"]))
        b_dir.setToolTip("Показать в папке")
        b_dir.setEnabled(bool(ready))
        b_q = button("", "", "upload")
        b_q.setToolTip("В TikTok")
        b_q.setEnabled(bool(ready))
        b_q.clicked.connect(lambda: page.queue_menu(c, b_q))
        b_del = button("", "danger", "trash", lambda: page.delete(c))
        b_del.setToolTip("Удалить")
        for b in (b_play, b_edit, b_dir, b_q, b_del):
            row.addWidget(b)
        self.lay.addLayout(row)


class ClipsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        head = PageHeader("Мои клипы", "Готовые вертикальные ролики 1080×1920")
        self.filter = QComboBox()
        for k, t in (("all", "Все клипы"), ("ready", "Готовые"), ("unposted", "Не опубликованные"),
                     ("posted", "Опубликованные"), ("failed", "С ошибкой")):
            self.filter.addItem(t, k)
        self.sort = QComboBox()
        self.sort.addItem("Сначала лучшие", "score")
        self.sort.addItem("Сначала новые", "new")
        self.filter.currentIndexChanged.connect(lambda *_: self.reload())
        self.sort.currentIndexChanged.connect(lambda *_: self.reload())
        head.actions.addWidget(self.filter)
        head.actions.addWidget(self.sort)
        head.actions.addWidget(button("Открыть папку", "", "folder", lambda: open_path(CLIPS_DIR)))
        self.body.addWidget(head)
        self.count = muted("")
        self.body.addWidget(self.count)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.body.addWidget(self.grid_host)
        self.body.addStretch(1)
        self._sig = None
        self._cols = 0

    def on_show(self):
        self.reload()

    def refresh(self):
        sig = db.query("SELECT id, status, thumb FROM clips ORDER BY id")
        sig = [tuple(r.values()) for r in sig] + [db.scalar("SELECT COUNT(*) FROM posts")]
        if sig != self._sig:
            self.reload()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        cols = max(1, (self.width() - 64) // 264)
        if cols != self._cols:
            self._cols = cols
            self.reload()

    def _rows(self):
        f = self.filter.currentData()
        where = {"all": "1=1", "ready": "c.status='rendered'", "failed": "c.status='failed'",
                 "unposted": "c.status='rendered' AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.clip_id=c.id "
                             "AND p.status IN ('published','inbox'))",
                 "posted": "EXISTS (SELECT 1 FROM posts p WHERE p.clip_id=c.id AND p.status IN ('published','inbox'))"}[f]
        order = "c.score DESC, c.id DESC" if self.sort.currentData() == "score" else "c.id DESC"
        return db.query(f"SELECT c.* FROM clips c WHERE {where} ORDER BY {order} LIMIT 300")

    def reload(self):
        sig = db.query("SELECT id, status, thumb FROM clips ORDER BY id")
        self._sig = [tuple(r.values()) for r in sig] + [db.scalar("SELECT COUNT(*) FROM posts")]
        clear_layout(self.grid)
        rows = self._rows()
        self.count.setText(f"Клипов: {len(rows)}" if rows else
                           "Клипов пока нет. Добавьте видео в разделе «Новое видео».")
        cols = max(1, self._cols or 4)
        for i, c in enumerate(rows):
            self.grid.addWidget(ClipCard(self, c), i // cols, i % cols)

    def queue_menu(self, c: dict, anchor):
        m = QMenu(self)
        accs = db.query("SELECT * FROM accounts WHERE connected=1 ORDER BY id")
        if not accs:
            a = m.addAction("Сначала подключите аккаунт TikTok")
            a.triggered.connect(lambda: self.app.go("accounts"))
        for acc in accs:
            name = acc.get("display_name") or acc["label"]
            sub = m.addMenu(name)
            sub.addAction("В очередь (по расписанию)").triggered.connect(
                lambda _=False, a=acc["id"]: self._queue(c, a, False))
            sub.addAction("Опубликовать сейчас").triggered.connect(lambda _=False, a=acc["id"]: self._queue(c, a, True))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def _queue(self, c: dict, acc_id: int, now: bool):
        dup = db.one("SELECT id FROM posts WHERE clip_id=? AND account_id=? AND status NOT IN ('cancelled','failed')",
                     (c["id"], acc_id))
        if dup:
            self.app.toast("Этот клип уже в очереди или опубликован в этом аккаунте", "warning")
            return
        other = db.one("SELECT id FROM posts WHERE clip_id=? AND status IN ('published','inbox','queued')", (c["id"],))
        if other and QMessageBox.question(self, "Дубликат",
                                          "Этот клип уже публикуется в другом аккаунте. Одинаковые ролики в разных "
                                          "аккаунтах TikTok может посчитать дубликатами. Всё равно добавить?") \
                != QMessageBox.Yes:
            return
        pid = create_post(c["id"], acc_id, approve=True if now else None)
        if now:
            publish_now(pid)
            self.app.toast("Публикация запущена", "success")
        else:
            self.app.toast("Клип добавлен в очередь аккаунта", "success")
        self.reload()

    def delete(self, c: dict):
        if QMessageBox.question(self, "Удалить клип", "Удалить клип с диска?") != QMessageBox.Yes:
            return
        jobs.cancel_for("render_clip", c["id"])
        if c.get("path"):
            Path(c["path"]).unlink(missing_ok=True)
            Path(c["path"]).with_suffix(".jpg").unlink(missing_ok=True)
        db.delete("clips", c["id"])
        self.reload()
