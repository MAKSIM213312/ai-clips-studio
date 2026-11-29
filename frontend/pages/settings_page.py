from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit,
                               QSizePolicy, QSpinBox)

from app.config import get_secret, secure_storage_available, set_secret, settings
from app.paths import DATA_DIR, LOGS_DIR
from backend.maintenance import cleanup_temp, disk_free_gb
from frontend.pages.base import Page
from frontend.widgets import Card, PageHeader, button, fmt_size, h2, muted, open_path, run_bg
from video_processing.presets import PRESETS

MODELS = [("claude-opus-5-5", "Claude Opus 5.5 — лучшее качество"),
          ("claude-sonnet-5-5", "Claude Sonnet 5.5 — дешевле"),
          ("claude-haiku-5-5", "Claude Haiku 5.5 — самый дешёвый")]


def combo(items, current):
    c = QComboBox()
    for val, text in items:
        c.addItem(text, val)
    c.setCurrentIndex(max(0, c.findData(current)))
    return c


def spin(lo, hi, val, suffix=""):
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(int(val))
    if suffix:
        s.setSuffix(suffix)
    return s


class SettingsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        head = PageHeader("Настройки", "Ключи API, качество, хранение")
        head.actions.addWidget(button("Сохранить всё", "primary", "check", self.save))
        self.body.addWidget(head)
        grid = QGridLayout()
        grid.setSpacing(14)
        s = settings

        # ---------- AI ----------
        ai = Card()
        ai.lay.addWidget(h2("AI (Claude)"))
        f = QFormLayout()
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("sk-ant-… (сохранено)" if get_secret("anthropic_api_key") else "sk-ant-…")
        krow = QHBoxLayout()
        krow.addWidget(self.api_key, 1)
        krow.addWidget(button("Проверить", "", None, self.test_key))
        self.provider = combo([("claude", "Claude AI"), ("heuristic", "Быстрый режим без AI")], s.get("ai", "provider"))
        self.model = combo(MODELS, s.get("ai", "model"))
        self.effort = combo([("low", "Низкая (быстрее, дешевле)"), ("medium", "Средняя"), ("high", "Высокая")],
                            s.get("ai", "effort"))
        self.max_clips = spin(1, 30, s.get("ai", "max_clips"))
        self.min_score = spin(0, 100, s.get("ai", "min_score"))
        self.content_lang = combo([("auto", "Как в видео"), ("ru", "Русский"), ("uk", "Українська"), ("en", "English")],
                                  s.get("ai", "content_language"))
        f.addRow("Ключ API", krow)
        f.addRow("Анализ", self.provider)
        f.addRow("Модель", self.model)
        f.addRow("Глубина анализа", self.effort)
        f.addRow("Клипов с видео (макс.)", self.max_clips)
        f.addRow("Мин. оценка клипа", self.min_score)
        f.addRow("Язык заголовков", self.content_lang)
        ai.lay.addLayout(f)
        ai.lay.addWidget(muted("Ключ: console.anthropic.com → API Keys → Create Key. Оплата по факту. Примерно за "
                               "1 час видео: Opus ≈ $0.3–0.6, Sonnet ≈ $0.15–0.3, Haiku ≈ $0.01–0.03. Ключ хранится "
                               "в защищённом хранилище Windows."))
        grid.addWidget(ai, 0, 0)

        # ---------- Whisper ----------
        wh = Card()
        wh.lay.addWidget(h2("Распознавание речи (Whisper)"))
        f = QFormLayout()
        self.w_model = combo([("tiny", "tiny — очень быстро, низкая точность"), ("base", "base"),
                              ("small", "small — баланс (рекомендуется)"), ("medium", "medium — точнее, медленнее"),
                              ("large-v3", "large-v3 — максимум (нужна видеокарта NVIDIA)")], s.get("whisper", "model"))
        self.w_device = combo([("auto", "Авто"), ("cpu", "Процессор"), ("cuda", "Видеокарта NVIDIA (CUDA)")],
                              s.get("whisper", "device"))
        self.w_lang = combo([("auto", "Определять автоматически"), ("ru", "Русский"), ("uk", "Українська"),
                             ("en", "English")], s.get("whisper", "language"))
        f.addRow("Модель", self.w_model)
        f.addRow("Устройство", self.w_device)
        f.addRow("Язык по умолчанию", self.w_lang)
        wh.lay.addLayout(f)
        wh.lay.addWidget(muted("Модель скачивается один раз при первой обработке (small ≈ 480 МБ)."))
        grid.addWidget(wh, 0, 1)

        # ---------- Клипы и монтаж ----------
        ed = Card()
        ed.lay.addWidget(h2("Клипы и монтаж по умолчанию"))
        f = QFormLayout()
        self.duration = combo([(15, "15 сек"), (30, "30 сек"), (42, "42 сек"), (60, "60 сек")],
                              s.get("clips", "target_duration"))
        self.preset = combo([(k, p["name"]) for k, p in PRESETS.items()], s.get("clips", "preset"))
        self.auto_render = QCheckBox("Монтировать клипы сразу после анализа")
        self.auto_render.setChecked(bool(s.get("clips", "auto_render")))
        self.auto_queue = QCheckBox("Сразу ставить готовые клипы в автопубликацию")
        self.auto_queue.setChecked(bool(s.get("clips", "auto_queue")))
        self.ed_checks = {}
        for key, label in (("face_tracking", "Слежение за лицом"), ("dynamic_zoom", "Динамический зум"),
                           ("remove_silence", "Удаление пауз"), ("enhance_audio", "Улучшение звука"),
                           ("color_grade", "Цветокоррекция"), ("transitions", "Затухания"),
                           ("music", "Фоновая музыка")):
            cb = QCheckBox(label)
            cb.setChecked(bool(s.get("editor", key)))
            self.ed_checks[key] = cb
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0.2, 3.0)
        self.gap.setSingleStep(0.05)
        self.gap.setValue(float(s.get("editor", "silence_gap")))
        self.gap.setSuffix(" с")
        self.crf = spin(14, 30, s.get("editor", "crf"))
        self.enc = combo([("veryfast", "Быстро"), ("medium", "Баланс"), ("slow", "Качество (медленно)")],
                         s.get("editor", "encoder_preset"))
        f.addRow("Длительность", self.duration)
        f.addRow("Пресет", self.preset)
        f.addRow(self.auto_render)
        f.addRow(self.auto_queue)
        for cb in self.ed_checks.values():
            f.addRow(cb)
        f.addRow("Вырезать паузы длиннее", self.gap)
        f.addRow("Качество (CRF, меньше — лучше)", self.crf)
        f.addRow("Скорость кодирования", self.enc)
        ed.lay.addLayout(f)
        ed.lay.addWidget(button("Баннер на видео…", "", "editor", self.edit_banner))
        ed.lay.addWidget(muted("Пресет задаёт свой стиль зума, цвета и анимации; галочки — общие значения."))
        grid.addWidget(ed, 1, 0)

        # ---------- TikTok ----------
        tt = Card()
        tt.lay.addWidget(h2("TikTok-приложение (developers.tiktok.com)"))
        f = QFormLayout()
        self.ck = QLineEdit(s.get("tiktok", "client_key"))
        self.cs = QLineEdit()
        self.cs.setEchoMode(QLineEdit.Password)
        self.cs.setPlaceholderText("(сохранено)" if get_secret("tiktok_client_secret") else "Client Secret")
        self.port = spin(1024, 65535, s.get("tiktok", "redirect_port"))
        self.path = QLineEdit(s.get("tiktok", "redirect_path"))
        self.pkce = combo([("hex", "hex (по документации TikTok для desktop)"), ("base64url", "base64url (стандарт)")],
                          s.get("tiktok", "pkce"))
        f.addRow("Client Key", self.ck)
        f.addRow("Client Secret", self.cs)
        f.addRow("Порт перенаправления", self.port)
        f.addRow("Путь перенаправления", self.path)
        f.addRow("PKCE", self.pkce)
        tt.lay.addLayout(f)
        tt.lay.addWidget(muted("Пошаговая инструкция создания приложения — в README.md, раздел «TikTok». "
                               "Redirect URI в кабинете TikTok должен совпадать с портом и путём выше."))
        grid.addWidget(tt, 1, 1)

        # ---------- Хранилище ----------
        st = Card()
        st.lay.addWidget(h2("Хранение и очистка"))
        f = QFormLayout()
        self.min_free = spin(1, 500, s.get("storage", "min_free_gb"), " ГБ")
        self.temp_h = spin(1, 720, s.get("storage", "keep_temp_hours"), " ч")
        self.orig_days = spin(0, 3650, s.get("storage", "delete_original_after_days"), " дн.")
        f.addRow("Минимум свободного места", self.min_free)
        f.addRow("Хранить временные файлы", self.temp_h)
        f.addRow("Удалять исходники через (0 — никогда)", self.orig_days)
        st.lay.addLayout(f)
        self.disk = muted("")
        self.disk.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        st.lay.addWidget(self.disk)
        r = QHBoxLayout()
        r.addWidget(button("Очистить временные файлы", "", "trash", self.clean))
        r.addWidget(button("Папка данных", "", "folder", lambda: open_path(DATA_DIR)))
        r.addWidget(button("Логи", "", "folder", lambda: open_path(LOGS_DIR)))
        st.lay.addLayout(r)
        grid.addWidget(st, 2, 0)

        # ---------- Компоненты ----------
        cm = Card()
        cm.lay.addWidget(h2("Компоненты"))
        self.comp = muted("")
        self.comp.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # длинный путь не растягивает страницу
        cm.lay.addWidget(self.comp)
        cm.lay.addWidget(button("Проверить FFmpeg", "", "refresh", self.check_ffmpeg))
        grid.addWidget(cm, 2, 1)

        # ---------- Озвучка ----------
        dbc = Card()
        dbc.lay.addWidget(h2("Озвучка на английском (ElevenLabs)"))
        f = QFormLayout()
        self.el_key = QLineEdit()
        self.el_key.setEchoMode(QLineEdit.Password)
        self.el_key.setPlaceholderText("(сохранён)" if get_secret("elevenlabs_api_key") else "ключ ElevenLabs")
        krow2 = QHBoxLayout()
        krow2.addWidget(self.el_key, 1)
        krow2.addWidget(button("Загрузить голоса", "", None, self.load_voices))
        self.voice = QComboBox()
        self.voice.addItem(s.get("dub", "voice_name") or "Adam", s.get("dub", "voice_id"))
        self.tts_model = combo([("eleven_multilingual_v2", "Multilingual v2 — лучшее качество"),
                                ("eleven_flash_v2_5", "Flash v2.5 — быстрее и дешевле")], s.get("dub", "tts_model"))
        self.orig_vol = spin(0, 60, int(float(s.get("dub", "original_volume")) * 100), " %")
        f.addRow("Ключ API", krow2)
        f.addRow("Голос", self.voice)
        f.addRow("Модель", self.tts_model)
        f.addRow("Оригинальный звук под озвучкой", self.orig_vol)
        dbc.lay.addLayout(f)
        dbc.lay.addWidget(muted("Ключ: elevenlabs.io → регистрация → тариф (Starter ≈ $5/мес) → внизу слева профиль → "
                                "API Keys → Create. Один клип ≈ 400–600 символов. Используются стандартные голоса "
                                "из библиотеки ElevenLabs — голос автора видео не копируется."))
        dbc.lay.addStretch(1)
        grid.addWidget(dbc, 3, 0, 1, 2)

        # ---------- Обновления ----------
        up = Card()
        up.lay.addWidget(h2("Обновления программы"))
        self.upd_label = muted("")
        up.lay.addWidget(self.upd_label)
        urow = QHBoxLayout()
        self.gh_token = QLineEdit()
        self.gh_token.setEchoMode(QLineEdit.Password)
        self.gh_token.setPlaceholderText("(сохранён)" if get_secret("github_token") else
                                         "ключ GitHub — нужен, если репозиторий закрытый")
        urow.addWidget(self.gh_token, 1)
        urow.addWidget(button("Проверить и обновить", "primary", "refresh", self.check_update))
        up.lay.addLayout(urow)
        up.lay.addWidget(muted("Ключ GitHub: github.com → аватар → Settings → Developer settings → Personal access "
                               "tokens → Fine-grained tokens → Generate new token → Repository access: Only select "
                               "repositories → ai-clips-studio → Permissions: Contents — Read-only → Generate. "
                               "Если репозиторий открытый (public), ключ не нужен."))
        up.lay.addStretch(1)
        grid.addWidget(up, 4, 0, 1, 2)
        for card in (ai, wh, ed, tt, st, cm):
            card.lay.addStretch(1)
        self.body.addLayout(grid)
        self.body.addStretch(1)
        # длинные пункты выпадающих списков не должны растягивать страницу на узком экране
        for cb in self.findChildren(QComboBox):
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(12)

    def on_show(self):
        from app.updater import local_version  # noqa: WPS433
        v = local_version()
        self.upd_label.setText(f"Установленная версия: {v[:7]}" if v else
                               "Нажмите «Проверить и обновить», чтобы получить свежую версию.")
        self.disk.setText(f"Свободно: {disk_free_gb():.1f} ГБ · данные: {DATA_DIR}")
        self.check_ffmpeg()

    def check_ffmpeg(self):
        from video_processing.ffmpeg import ffmpeg_capabilities  # noqa: WPS433

        def done(cap, err):
            if err or not cap or not cap.get("found"):
                self.comp.setText("❌ FFmpeg не найден — запустите install.bat")
                return
            miss = [k for k, v in (cap.get("filters") or {}).items() if not v]
            self.comp.setText(f"✅ FFmpeg: {cap['path']}" + (f"\n⚠ Нет фильтров: {', '.join(miss)} — установите "
                                                            f"полную сборку FFmpeg (install.bat)" if miss else "") +
                              f"\n{'✅' if secure_storage_available() else '⚠'} Защищённое хранилище ключей")
        run_bg(ffmpeg_capabilities, done)

    def load_voices(self):
        if self.el_key.text().strip():
            set_secret("elevenlabs_api_key", self.el_key.text().strip())
            self.el_key.clear()
            self.el_key.setPlaceholderText("(сохранён)")
        from video_processing.dub import list_voices  # noqa: WPS433

        def done(voices, err):
            if err:
                self.app.toast(f"ElevenLabs: {err}", "error")
                return
            cur = self.voice.currentData()
            self.voice.clear()
            for v in voices:
                self.voice.addItem(f"{v['name']}" + (f" — {v['desc']}" if v["desc"] else ""), v["id"])
            self.voice.setCurrentIndex(max(0, self.voice.findData(cur)))
            self.app.toast(f"Ключ работает, голосов: {len(voices)}. Выберите голос и нажмите «Сохранить всё»",
                           "success")
        run_bg(list_voices, done)

    def check_update(self):
        from app.updater import can_self_update, latest, local_version  # noqa: WPS433
        if self.gh_token.text().strip():
            set_secret("github_token", self.gh_token.text().strip())
            self.gh_token.clear()
            self.gh_token.setPlaceholderText("(сохранён)")
        if not can_self_update():
            self.app.toast("Версия из установщика: скачайте новый установщик", "warning")
            return
        self.upd_label.setText("Проверяю…")

        def done(info, err):
            if err:
                self.upd_label.setText(f"⚠ {err}")
                return
            if info["sha"] == local_version():
                self.upd_label.setText(f"✅ У вас последняя версия ({info['date']})")
                return
            self.upd_label.setText(f"Есть новая версия от {info['date']}: {info['message']}")
            self.app.run_update(info["sha"])
        run_bg(latest, done)

    def test_key(self):
        key = self.api_key.text().strip() or get_secret("anthropic_api_key")
        if not key:
            self.app.toast("Введите ключ", "warning")
            return
        model = self.model.currentData()

        def check():
            import anthropic  # noqa: WPS433
            return anthropic.Anthropic(api_key=key, max_retries=1, timeout=30).models.retrieve(model).display_name

        def done(name, err):
            if err:
                self.app.toast(f"Ключ не работает: {str(err)[:200]}", "error")
            else:
                self.app.toast(f"Ключ работает, модель доступна: {name}", "success")
        run_bg(check, done)

    def edit_banner(self):
        from frontend.banner_dialog import BannerDialog  # noqa: WPS433
        if BannerDialog(self).exec():
            self.app.toast("Баннер сохранён", "success")

    def clean(self):
        freed = cleanup_temp(force=True)
        self.app.toast(f"Очищено: {fmt_size(freed)}", "success")

    def save(self):
        s = settings
        if self.api_key.text().strip():
            if not set_secret("anthropic_api_key", self.api_key.text().strip()):
                self.app.toast("Хранилище Windows недоступно — добавьте ANTHROPIC_API_KEY в файл .env", "warning")
            self.api_key.clear()
            self.api_key.setPlaceholderText("sk-ant-… (сохранено)")
        if self.cs.text().strip():
            set_secret("tiktok_client_secret", self.cs.text().strip())
            self.cs.clear()
            self.cs.setPlaceholderText("(сохранено)")
        vals = {
            ("ai", "provider"): self.provider.currentData(), ("ai", "model"): self.model.currentData(),
            ("ai", "effort"): self.effort.currentData(), ("ai", "max_clips"): self.max_clips.value(),
            ("ai", "min_score"): self.min_score.value(), ("ai", "content_language"): self.content_lang.currentData(),
            ("whisper", "model"): self.w_model.currentData(), ("whisper", "device"): self.w_device.currentData(),
            ("whisper", "language"): self.w_lang.currentData(),
            ("clips", "target_duration"): self.duration.currentData(), ("clips", "preset"): self.preset.currentData(),
            ("clips", "auto_render"): self.auto_render.isChecked(), ("clips", "auto_queue"): self.auto_queue.isChecked(),
            ("editor", "silence_gap"): self.gap.value(), ("editor", "crf"): self.crf.value(),
            ("editor", "encoder_preset"): self.enc.currentData(),
            ("tiktok", "client_key"): self.ck.text().strip(), ("tiktok", "redirect_port"): self.port.value(),
            ("tiktok", "redirect_path"): (self.path.text().strip() or "/callback/"),
            ("tiktok", "pkce"): self.pkce.currentData(),
            ("storage", "min_free_gb"): self.min_free.value(), ("storage", "keep_temp_hours"): self.temp_h.value(),
            ("storage", "delete_original_after_days"): self.orig_days.value(),
        }
        for key, cb in self.ed_checks.items():
            vals[("editor", key)] = cb.isChecked()
        if self.el_key.text().strip():
            set_secret("elevenlabs_api_key", self.el_key.text().strip())
            self.el_key.clear()
            self.el_key.setPlaceholderText("(сохранён)")
        vals[("dub", "voice_id")] = self.voice.currentData()
        vals[("dub", "voice_name")] = self.voice.currentText().split(" — ")[0]
        vals[("dub", "tts_model")] = self.tts_model.currentData()
        vals[("dub", "original_volume")] = self.orig_vol.value() / 100
        for (sec, k), v in vals.items():
            s.set(sec, k, v)
        s.save()
        self.app.toast("Настройки сохранены", "success")
