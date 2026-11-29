from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QProgressBar, QScrollArea, QSlider, QVBoxLayout, QWidget)

from ai.sentences import fmt_time
from app.config import settings
from app.paths import music_dirs
from backend.jobs import jobs
from database.db import db
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, VideoPlayer, button, h2, muted
from video_processing.presets import PRESETS

TOGGLES = [
    ("face_tracking", "Слежение за лицом / главным объектом"),
    ("dynamic_zoom", "Динамический зум"),
    ("remove_silence", "Удаление пауз"),
    ("enhance_audio", "Улучшение звука (шумодав, громкость)"),
    ("color_grade", "Цветокоррекция"),
    ("transitions", "Плавные затухания"),
    ("music", "Фоновая музыка"),
    ("banner", "Баннер (логотип / надпись)"),
]


class EditorPage(Page):
    def __init__(self, app):
        super().__init__(app, scroll=False)
        head = PageHeader("Video Editor", "Тонкая настройка клипа и перемонтаж")
        self.clip = QComboBox()
        self.clip.setMinimumWidth(360)
        self.clip.currentIndexChanged.connect(lambda *_: self.load())
        head.actions.addWidget(self.clip)
        self.body.addWidget(head)

        row = QHBoxLayout()
        row.setSpacing(16)
        pc = Card()
        self.player = VideoPlayer()
        self.player.setMinimumSize(240, 380)
        pc.lay.addWidget(self.player, 1)
        pr = QHBoxLayout()
        pr.addWidget(button("Готовый клип", "", "play", lambda: self._load_media(False)))
        pr.addWidget(button("Исходный фрагмент", "", "clips", lambda: self._load_media(True)))
        pc.lay.addLayout(pr)
        row.addWidget(pc, 2)

        right = QVBoxLayout()
        tc = Card()
        tc.lay.addWidget(h2("Фрагмент"))
        f = QFormLayout()
        self.start = QDoubleSpinBox()
        self.end = QDoubleSpinBox()
        for s in (self.start, self.end):
            s.setDecimals(2)
            s.setSingleStep(0.25)
            s.setSuffix(" с")
            s.setRange(0, 1e6)
        self.start.valueChanged.connect(self._len)
        self.end.valueChanged.connect(self._len)
        self.len_label = muted("", False)
        f.addRow("Начало", self.start)
        f.addRow("Конец", self.end)
        f.addRow("", self.len_label)
        self.preset = QComboBox()
        for k, p in PRESETS.items():
            self.preset.addItem(p["name"], k)
        f.addRow("Пресет", self.preset)
        self.dub = QComboBox()
        self.dub.addItem("Оригинал", "off")
        self.dub.addItem("English: озвучка + субтитры", "voice")
        self.dub.addItem("English: только субтитры", "subs")
        f.addRow("Язык ролика", self.dub)
        tc.lay.addLayout(f)
        right.addWidget(tc)

        ec = Card()
        ec.lay.addWidget(h2("Эффекты"))
        self.toggles: dict[str, QCheckBox] = {}
        for key, label in TOGGLES:
            cb = QCheckBox(label)
            self.toggles[key] = cb
            ec.lay.addWidget(cb)
        ec.lay.addWidget(button("Настроить баннер…", "", "editor", self.edit_banner))
        mrow = QHBoxLayout()
        mrow.addWidget(muted("Громкость музыки", False))
        self.music_vol = QSlider(Qt.Horizontal)
        self.music_vol.setRange(2, 40)
        mrow.addWidget(self.music_vol)
        ec.lay.addLayout(mrow)
        n_music = sum(1 for d in music_dirs() for p in d.iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg"))
        ec.lay.addWidget(muted(f"Треков в папке музыки: {n_music}. Кладите только музыку с разрешением на "
                               f"использование (YouTube Audio Library, Pixabay Music и т.п.) в assets/music."))
        right.addWidget(ec)

        mc = Card()
        mc.lay.addWidget(h2("Текст для TikTok"))
        self.title = QLineEdit()
        self.title.setPlaceholderText("Заголовок")
        self.desc = QPlainTextEdit()
        self.desc.setPlaceholderText("Описание")
        self.desc.setFixedHeight(70)
        self.tags = QLineEdit()
        self.tags.setPlaceholderText("хештеги через пробел")
        mc.lay.addWidget(self.title)
        mc.lay.addWidget(self.desc)
        mc.lay.addWidget(self.tags)
        right.addWidget(mc)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        self.status = muted("")
        right.addWidget(self.progress)
        right.addWidget(self.status)
        br = QHBoxLayout()
        br.addWidget(button("Сохранить", "", "check", lambda: self.save(False)))
        br.addWidget(button("Сохранить и перемонтировать", "primary", "refresh", lambda: self.save(True)))
        right.addLayout(br)
        right.addStretch(1)
        rw = QWidget()
        rw.setObjectName("content")
        rw.setLayout(right)
        right.setContentsMargins(0, 0, 8, 0)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(rw)
        sa.setMinimumWidth(380)
        sa.setMaximumWidth(480)
        row.addWidget(sa, 1)
        self.body.addLayout(row, 1)
        self.current: dict | None = None

    def open_with(self, clip_id: int | None = None, **_):
        self._fill(select=clip_id)

    def on_show(self):
        self._fill(select=self.clip.currentData())

    def on_hide(self):
        self.player.stop()

    def _fill(self, select=None):
        self.clip.blockSignals(True)
        self.clip.clear()
        for c in db.query("SELECT id, title, score FROM clips ORDER BY id DESC LIMIT 500"):
            self.clip.addItem(f"[{c['score']}] {c['title'][:60]}", c["id"])
        if select is not None and self.clip.findData(select) >= 0:
            self.clip.setCurrentIndex(self.clip.findData(select))
        self.clip.blockSignals(False)
        self.load()

    def edit_banner(self):
        from frontend.banner_dialog import BannerDialog  # noqa: WPS433
        if BannerDialog(self).exec():
            self.app.toast("Баннер сохранён. Отметьте «Баннер» и нажмите «Сохранить и перемонтировать»", "success")
            if self.current and "banner" not in (self.current.get("options") or {}):
                self.toggles["banner"].setChecked(bool(settings.get("banner", "enabled")))

    def _len(self):
        self.len_label.setText(f"Длительность: {self.end.value() - self.start.value():.1f} с "
                               f"({fmt_time(self.start.value())}–{fmt_time(self.end.value())})")

    def load(self):
        cid = self.clip.currentData()
        self.current = db.get("clips", cid) if cid else None
        c = self.current
        if not c:
            self.status.setText("Клипов пока нет")
            self.player.load(None)
            return
        v = db.get("videos", c["video_id"]) or {}
        self.start.setMaximum(v.get("duration") or 1e6)
        self.end.setMaximum(v.get("duration") or 1e6)
        self.start.setValue(c["start"])
        self.end.setValue(c["end"])
        self.preset.setCurrentIndex(max(0, self.preset.findData(c.get("preset") or settings.get("clips", "preset"))))
        opts = c.get("options") or {}
        from backend.pipeline import dub_mode_for  # noqa: WPS433
        self.dub.setCurrentIndex(max(0, self.dub.findData(dub_mode_for(c, v))))
        ed = settings.section("editor")
        pr = PRESETS.get(c.get("preset") or "dynamic", {})
        for key, cb in self.toggles.items():
            default = settings.get("banner", "enabled") if key == "banner" else pr.get(key, ed.get(key, False))
            cb.setChecked(bool(opts.get(key, default)))
        self.music_vol.setValue(int(float(opts.get("music_volume", ed.get("music_volume", 0.1))) * 100))
        self.title.setText(c.get("title") or "")
        self.desc.setPlainText(c.get("description") or "")
        self.tags.setText(" ".join(c.get("hashtags") or []))
        self._load_media(False)
        self.refresh()

    def _load_media(self, source: bool):
        c = self.current
        if not c:
            return
        if source:
            v = db.get("videos", c["video_id"]) or {}
            self.player.load(v.get("path"))
            self.player.player.setPosition(int(self.start.value() * 1000))
        else:
            self.player.load(c.get("path"))

    def refresh(self):
        c = self.current
        if not c:
            return
        j = db.one("SELECT * FROM jobs WHERE kind='render_clip' AND ref_id=? AND status IN ('queued','running')",
                   (c["id"],))
        if j:
            self.progress.setVisible(True)
            self.progress.setValue(int((j["progress"] or 0) * 1000))
            self.status.setText(j.get("message") or "В очереди на монтаж")
            self._was_rendering = True
        else:
            self.progress.setVisible(False)
            if getattr(self, "_was_rendering", False):
                self._was_rendering = False
                self.current = db.get("clips", c["id"])
                self._load_media(False)
            fresh = db.get("clips", c["id"]) or {}
            self.status.setText({"rendered": "Клип смонтирован", "failed": f"Ошибка: {fresh.get('error')}",
                                 "pending": "Клип ещё не смонтирован"}.get(fresh.get("status"), ""))

    def save(self, rerender: bool):
        c = self.current
        if not c:
            return
        if self.end.value() - self.start.value() < 2:
            self.app.toast("Клип слишком короткий", "warning")
            return
        opts = dict(c.get("options") or {})
        for key, cb in self.toggles.items():
            opts[key] = cb.isChecked()
        opts["music_volume"] = self.music_vol.value() / 100
        opts["dub"] = self.dub.currentData()
        tags = [t.lstrip("#") for t in self.tags.text().split() if t.strip("#")]
        changed_range = abs(self.start.value() - c["start"]) > 0.01 or abs(self.end.value() - c["end"]) > 0.01
        upd = {"start": self.start.value(), "end": self.end.value(), "preset": self.preset.currentData(),
               "options": opts, "title": self.title.text().strip(), "description": self.desc.toPlainText().strip(),
               "hashtags": tags}
        if changed_range:
            upd["words_override"] = None  # ручные правки субтитров относятся к старому фрагменту
        db.update_clip(c["id"], **upd)
        # обновляем подпись в очереди публикаций
        from backend.publisher import caption_for  # noqa: WPS433
        cap = caption_for(db.get("clips", c["id"]))
        db.execute("UPDATE posts SET caption=? WHERE clip_id=? AND status IN ('queued','awaiting_approval')",
                   (cap, c["id"]))
        if rerender:
            self.player.load(None)
            jobs.enqueue("render_clip", c["id"])
            self.app.toast("Клип отправлен на перемонтаж", "info")
        else:
            self.app.toast("Сохранено", "success")
        self.current = db.get("clips", c["id"])
        self.refresh()
