# AI Clips Studio

Отвечай владельцу на русском, просто и коротко: он не программист.

Личное desktop-приложение для Windows 10 (Python 3.11 + PySide6, FFmpeg, faster-whisper, SQLite, Claude API,
TikTok Content Posting API). Длинное видео → AI-поиск моментов → клипы 9:16 с субтитрами → автопубликация
в 4 TikTok-аккаунта. Подробности для пользователя — README.md.

- Запуск для разработки: `python main.py`. Данные пишутся в папку репозитория (или в `AICS_DATA_DIR`);
  у собранного EXE — в `Документы\AI_Clips_Studio`.
- Конвейер: `backend/pipeline.py` (этапы с сохранением на диск → продолжение после перезапуска),
  очередь задач `backend/jobs.py`, публикация и расписание `backend/publisher.py`.
- Монтаж — одна команда FFmpeg в `video_processing/render.py`; субтитры ASS — `subtitles/ass.py`.
- AI-анализ: `ai/analyzer.py` (модель из настроек, по умолчанию claude-opus-5-5, structured outputs).
- Секреты — только через keyring (`app/config.py: get_secret/set_secret`).
- .bat-файлы: UTF-8 + CRLF, скобки в echo внутри блоков экранировать `^( ^)`.
- Не добавлять: обход DRM, ротацию IP/прокси, обход антибот-защиты TikTok, фиктивные кнопки.
