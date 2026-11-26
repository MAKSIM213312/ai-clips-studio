from __future__ import annotations

from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QGridLayout, QHeaderView, QTableWidget, QTableWidgetItem, QWidget)

from backend.jobs import jobs
from database.db import db
from frontend import theme
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, StatCard, button, h2, muted

LATEST = """SELECT s.* FROM stats s JOIN (SELECT post_id, MAX(id) mid FROM stats GROUP BY post_id) m ON m.mid=s.id"""


class BarChart(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(220)
        self.data: list[tuple[str, int]] = []

    def set_data(self, data):
        self.data = data
        self.update()

    def paintEvent(self, e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if not self.data:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, "Нет данных")
            return
        mx = max(v for _, v in self.data) or 1
        n = len(self.data)
        gap = 8
        bw = max(6, (w - gap * (n + 1)) / n)
        f = QFont()
        f.setPointSize(8)
        p.setFont(f)
        for i, (label, v) in enumerate(self.data):
            x = gap + i * (bw + gap)
            bh = (h - 40) * v / mx
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT if v else theme.BORDER))
            p.drawRoundedRect(QRectF(x, h - 22 - max(2, bh), bw, max(2, bh)), 4, 4)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(x - 6, h - 18, bw + 12, 16), Qt.AlignCenter, label)
            if v:
                p.setPen(QColor(theme.TEXT))
                p.drawText(QRectF(x - 10, h - 40 - bh, bw + 20, 16), Qt.AlignCenter, _short(v))
        p.end()


def _short(v: int) -> str:
    return f"{v / 1_000_000:.1f}M" if v >= 1_000_000 else f"{v / 1000:.1f}K" if v >= 1000 else str(v)


class AnalyticsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        head = PageHeader("Аналитика", "Просмотры и реакции опубликованных роликов (TikTok API)")
        head.actions.addWidget(button("Обновить статистику", "primary", "refresh", self.fetch))
        self.body.addWidget(head)
        grid = QGridLayout()
        grid.setSpacing(14)
        self.s_views = StatCard("Просмотры", theme.ACCENT)
        self.s_likes = StatCard("Лайки", theme.ERR)
        self.s_comments = StatCard("Комментарии", theme.ACCENT2)
        self.s_shares = StatCard("Репосты", theme.WARN)
        self.s_posts = StatCard("Опубликовано", theme.OK)
        self.s_score = StatCard("Средняя AI-оценка", theme.TEXT)
        for i, w in enumerate((self.s_views, self.s_likes, self.s_comments, self.s_shares, self.s_posts, self.s_score)):
            grid.addWidget(w, i // 3, i % 3)
        self.body.addLayout(grid)
        cc = Card()
        cc.lay.addWidget(h2("Публикации по дням (14 дней)"))
        self.chart = BarChart()
        cc.lay.addWidget(self.chart)
        self.body.addWidget(cc)
        ac = Card()
        ac.lay.addWidget(h2("По аккаунтам"))
        self.acc_table = self._table(["Аккаунт", "Подписчики", "Публикаций", "Просмотры", "Лайки", "Ошибок"])
        ac.lay.addWidget(self.acc_table)
        self.body.addWidget(ac)
        tc = Card()
        tc.lay.addWidget(h2("Лучшие ролики"))
        self.top = self._table(["Клип", "Аккаунт", "AI-оценка", "Просмотры", "Лайки", "Комм.", "Репосты"])
        tc.lay.addWidget(self.top)
        self.note = muted("")
        tc.lay.addWidget(self.note)
        self.body.addWidget(tc)
        self.body.addStretch(1)

    def _table(self, headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, len(headers)):
            t.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeToContents)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setShowGrid(False)
        t.setMinimumHeight(200)
        return t

    def fetch(self):
        jobs.enqueue("fetch_stats", 0)
        self.app.toast("Загружаем статистику из TikTok…", "info")

    def on_show(self):
        self.reload()

    def refresh(self):
        pass

    def reload(self):
        tot = db.one(f"SELECT SUM(views) v, SUM(likes) l, SUM(comments) c, SUM(shares) s FROM ({LATEST})") or {}
        self.s_views.set(_short(tot.get("v") or 0))
        self.s_likes.set(_short(tot.get("l") or 0))
        self.s_comments.set(_short(tot.get("c") or 0))
        self.s_shares.set(_short(tot.get("s") or 0))
        self.s_posts.set(db.scalar("SELECT COUNT(*) FROM posts WHERE status IN ('published','inbox')") or 0)
        avg = db.scalar("SELECT AVG(score) FROM clips WHERE status='rendered'")
        self.s_score.set(f"{avg:.0f}" if avg else "—")
        today = datetime.now(timezone.utc).date()
        data = []
        for d in range(13, -1, -1):
            day = today - timedelta(days=d)
            n = db.scalar("SELECT COUNT(*) FROM posts WHERE status IN ('published','inbox') AND substr(published_at,1,10)=?",
                          (day.isoformat(),)) or 0
            data.append((day.strftime("%d.%m"), n))
        self.chart.set_data(data)
        accs = db.query("SELECT * FROM accounts ORDER BY id")
        self.acc_table.setRowCount(len(accs))
        for i, a in enumerate(accs):
            st = db.one(f"""SELECT SUM(l.views) v, SUM(l.likes) k FROM ({LATEST}) l JOIN posts p ON p.id=l.post_id
                            WHERE p.account_id=?""", (a["id"],)) or {}
            vals = [a.get("display_name") or a["label"], a.get("followers") or 0,
                    db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status IN ('published','inbox')",
                              (a["id"],)),
                    st.get("v") or 0, st.get("k") or 0,
                    db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='failed'", (a["id"],))]
            for j, v in enumerate(vals):
                self.acc_table.setItem(i, j, QTableWidgetItem(str(v)))
        rows = db.query(f"""SELECT c.title, c.score, a.display_name, a.label, l.views, l.likes, l.comments, l.shares
                            FROM ({LATEST}) l JOIN posts p ON p.id=l.post_id JOIN clips c ON c.id=p.clip_id
                            JOIN accounts a ON a.id=p.account_id ORDER BY l.views DESC LIMIT 30""")
        self.top.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate([r["title"], r.get("display_name") or r["label"], r["score"], r["views"], r["likes"],
                                   r["comments"], r["shares"]]):
                self.top.setItem(i, j, QTableWidgetItem(str(v)))
        self.note.setText("" if rows else "Статистика появится после публикаций. Для неё аккаунт должен разрешить "
                                          "доступ «video.list» при подключении. Ролики «Только я» TikTok может не "
                                          "отдавать в статистику.")
