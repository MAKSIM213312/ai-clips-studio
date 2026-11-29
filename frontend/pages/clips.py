from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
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
        self.setFixedWidth(272)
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
        if (c.get("options") or {}).get("manual_posted"):
            ml = muted("✅ Выложен", False)
            ml.setStyleSheet(f"color: {theme.OK};")
            side.addWidget(ml)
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
        b_copy = button("", "", "copy", lambda: page.copy_caption(c))
        b_copy.setToolTip("Копировать подпись (заголовок, описание, хештеги)")
        b_copy.setEnabled(bool(ready))
        b_q = button("", "", "upload")
        b_q.setToolTip("TikTok: подпись, TikTok Studio, отметка «выложен»")
        b_q.setEnabled(bool(ready))
        b_q.clicked.connect(lambda: page.queue_menu(c, b_q))
        b_del = button("", "danger", "trash", lambda: page.delete(c))
        b_del.setToolTip("Удалить")
        for b in (b_play, b_edit, b_copy, b_dir, b_q, b_del):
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
        head.actions.addWidget(button("TikTok Studio", "primary", "upload", self.open_studio))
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
        cols = max(1, (self.width() - 64) // 286)
        if cols != self._cols:
            self._cols = cols
            self.reload()

    def _rows(self):
        f = self.filter.currentData()
        where = {"all": "1=1", "ready": "c.status='rendered'", "failed": "c.status='failed'",
                 "unposted": "c.status='rendered' AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.clip_id=c.id "
                             "AND p.status IN ('published','inbox')) AND COALESCE(c.options,'') NOT LIKE "
                             "'%\"manual_posted\": true%'",
                 "posted": "(EXISTS (SELECT 1 FROM posts p WHERE p.clip_id=c.id AND p.status IN ('published','inbox'))"
                           " OR COALESCE(c.options,'') LIKE '%\"manual_posted\": true%')"}[f]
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

    STUDIO_URL = "https://www.tiktok.com/tiktokstudio/upload"

    def open_studio(self):
        QDesktopServices.openUrl(QUrl(self.STUDIO_URL))

    def copy_caption(self, c: dict):
        from backend.publisher import caption_for  # noqa: WPS433
        QGuiApplication.clipboard().setText(caption_for(db.get("clips", c["id"]) or c))
        self.app.toast("Подпись скопирована — вставьте её в TikTok Studio сочетанием Ctrl+V", "success")

    def set_manual(self, c: dict, value: bool):
        fresh = db.get("clips", c["id"]) or c
        opts = dict(fresh.get("options") or {})
        opts["manual_posted"] = value
        db.update_clip(c["id"], options=opts)
        self.app.toast("Отмечено: выложен в TikTok" if value else "Отметка снята", "success")
        self.reload()

    def copy_youtube(self, c: dict, part: str):
        fresh = db.get("clips", c["id"]) or c
        if part == "title":
            text = (fresh.get("title") or "").strip()[:95]
            if "#shorts" not in text.lower() and len(text) < 88:
                text += " #shorts"
        else:
            tags = " ".join("#" + t for t in (fresh.get("hashtags") or []))
            text = f"{fresh.get('description') or ''}\n\n{tags} #shorts".strip()
        QGuiApplication.clipboard().setText(text)
        self.app.toast("Скопировано — вставьте в YouTube Studio сочетанием Ctrl+V", "success")

    def queue_menu(self, c: dict, anchor):
        m = QMenu(self)
        yt = m.addMenu("▶  YouTube")
        yt.addAction("Копировать название").triggered.connect(lambda: self.copy_youtube(c, "title"))
        yt.addAction("Копировать описание").triggered.connect(lambda: self.copy_youtube(c, "desc"))
        yt.addAction("Открыть YouTube Studio").triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://studio.youtube.com")))
        m.addSeparator()
        m.addAction("📋  Копировать подпись (TikTok)").triggered.connect(lambda: self.copy_caption(c))
        m.addAction("📁  Показать файл в папке").triggered.connect(lambda: reveal(c["path"]))
        m.addAction("🌐  Открыть TikTok Studio").triggered.connect(self.open_studio)
        m.addSeparator()
        if (c.get("options") or {}).get("manual_posted"):
            m.addAction("↩  Снять отметку «выложен»").triggered.connect(lambda: self.set_manual(c, False))
        else:
            m.addAction("✅  Отметить: выложен в TikTok").triggered.connect(lambda: self.set_manual(c, True))
        accs = db.query("SELECT * FROM accounts WHERE connected=1 ORDER BY id")
        if accs:
            m.addSeparator()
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
