"""Перевод фраз клипа (Claude) — для субтитров и озвучки на другом языке."""
from __future__ import annotations

import json
import logging

from ai.analyzer import AnalysisError, _client
from app.config import settings

log = logging.getLogger(__name__)

LANG_EN = {"en": "English (US)", "ru": "Russian", "uk": "Ukrainian", "es": "Spanish", "de": "German"}

SYSTEM = """You are a professional subtitle translator and dubbing script writer for short-form video
(YouTube Shorts / TikTok). Translate each numbered line into natural, casual spoken {lang}, the way a
native speaker would say it on camera. Rules:
- Keep the meaning, tone, jokes and emotion. Adapt idioms and slang instead of translating literally.
- Gaming and internet terms stay as gamers really say them (e.g. map and position names in CS2,
  "clutch", "eco", "smoke", "flash").
- Each line will be spoken in the same time slot as the original, so keep it SHORT: no longer than
  the word limit given for the line. Shorter is better than longer.
- Do not add anything that is not in the original. Do not merge or split lines; return exactly one
  translation per input line with the same number.
- Fix obvious speech-recognition errors if the intended meaning is clear from context."""

SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {
        "type": "object",
        "properties": {"i": {"type": "integer"}, "text": {"type": "string"}},
        "required": ["i", "text"], "additionalProperties": False}}},
    "required": ["lines"], "additionalProperties": False,
}


def translate_lines(lines: list[dict], target: str = "en", context: str = "") -> list[str]:
    """lines: [{"text", "start", "end"}] → переводы в том же порядке."""
    client = _client()
    if client is None:
        raise AnalysisError("Для перевода нужен ключ Claude (Настройки → AI)")
    import anthropic  # noqa: WPS433
    lang = LANG_EN.get(target, target)
    body = "\n".join(f"#{i} [{max(1.0, l['end'] - l['start']):.1f}s, max {max(2, int((l['end'] - l['start']) * 2.6))} words] "
                     f"{l['text']}" for i, l in enumerate(lines))
    try:
        msg = client.messages.create(
            model=settings.get("ai", "model"), max_tokens=16000,
            system=SYSTEM.format(lang=lang),
            messages=[{"role": "user", "content": f"Video context: {context}\n\nLines:\n{body}"}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
    except anthropic.APIStatusError as e:
        raise AnalysisError(f"Ошибка перевода (Claude {e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AnalysisError("Нет связи с Claude API — проверьте интернет") from e
    if msg.stop_reason == "refusal":
        raise AnalysisError("Claude отказался переводить этот фрагмент")
    text = next((b.text for b in reversed(msg.content) if getattr(b, "type", "") == "text"), "")
    try:
        data = {int(x["i"]): x["text"].strip() for x in json.loads(text)["lines"]}
    except Exception as e:
        raise AnalysisError("Claude вернул перевод в неверном формате") from e
    return [data.get(i, "") for i in range(len(lines))]
