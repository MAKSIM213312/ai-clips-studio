"""AI-поиск самых интересных моментов.

Основной режим — Claude (Anthropic API): модель читает расшифровку с таймингом
и отметками громкости и выбирает законченные, цепляющие фрагменты.
Без ключа — быстрый локальный режим (эвристика), точность у него ниже, это честно
показывается в интерфейсе.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from ai.sentences import build_sentences, fmt_time
from app.config import get_secret, settings
from video_processing.ffmpeg import CancelledError

log = logging.getLogger(__name__)

CATEGORIES = ["funny", "emotional", "story", "controversy", "insight", "surprise", "strong_quote", "intrigue", "other"]
CATEGORY_RU = {
    "funny": "Смешной момент", "emotional": "Эмоции", "story": "История", "controversy": "Спор",
    "insight": "Полезная мысль", "surprise": "Неожиданно", "strong_quote": "Сильная фраза",
    "intrigue": "Интрига", "other": "Другое",
}


@dataclass
class ClipIdea:
    start: float
    end: float
    score: int
    title: str
    description: str
    hashtags: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    reason: str = ""
    category: str = "other"
    hook: str = ""


class AnalysisError(RuntimeError):
    pass


SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "first_sentence": {"type": "integer"},
                    "last_sentence": {"type": "integer"},
                    "score": {"type": "integer"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "hook": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["first_sentence", "last_sentence", "score", "category", "title", "description",
                             "hashtags", "keywords", "hook", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clips"],
    "additionalProperties": False,
}

LANG_NAME = {"ru": "русском", "uk": "украинском", "en": "английском"}

SYSTEM_PROMPT = """Ты — опытный редактор коротких вертикальных видео (TikTok, Reels, Shorts).
Тебе дают расшифровку длинного видео, разбитую на пронумерованные фразы с таймингом.
У каждой фразы есть отметка громкости звука (0–1): высокие значения часто означают смех,
крик, аплодисменты, эмоциональный всплеск.

Задача — выбрать самые сильные моменты, которые сами по себе станут отдельными роликами:
смешные ситуации, эмоции и реакции, неожиданные повороты, законченные короткие истории,
споры, сильные и спорные высказывания, полезные мысли, интригующие моменты.

Правила:
- Клип — это непрерывный диапазон фраз first_sentence..last_sentence (номера из расшифровки).
- Клип должен быть понятен без остального видео: начинается с начала мысли, заканчивается
  её завершением (панчлайн, вывод, реакция). Не обрывай на полуслове.
- Хороший клип — это мини-история: крючок в первые 2–3 секунды → развитие → развязка
  (панчлайн, неожиданный вывод, сильная реакция, полезный результат). Без развязки — не клип.
- Длительность — в указанном диапазоне. Слишком короткий обрывок (5–15 секунд) почти всегда
  скучный: зритель не успевает понять контекст. Включай подводку и реакцию после развязки,
  чтобы момент «раскрылся», но не добавляй пустую болтовню.
- Будь строгим редактором: проходные объяснения, перечисления, технические паузы, приветствия
  и прощания — не клипы. Ищи места, где зритель удивится, засмеётся, узнает что-то ценное,
  захочет поспорить или пересмотреть. Если видео обучающее — выбирай самые неожиданные и
  полезные советы с наглядным результатом, а не рядовые инструкции.
- Клипы не должны повторяться и пересекаться по смыслу.
- Не выдумывай содержание, которого нет в расшифровке. Лучше меньше клипов, но сильных.
- score от 0 до 100 — честная оценка вирусного потенциала (90+ только для исключительных).
- title — короткий цепляющий заголовок (до 70 символов), без кликбейта, искажающего смысл.
- description — 1–2 предложения для подписи к ролику.
- hashtags — 4–7 релевантных хештегов без символа #, латиницей или на языке ролика.
- keywords — 2–6 ключевых слов ИМЕННО в той форме, как они звучат в расшифровке этого
  фрагмента: их выделим цветом в субтитрах.
- hook — первая фраза-крючок; reason — почему момент сильный (одно предложение).
"""


def _client():
    key = get_secret("anthropic_api_key")
    if not key:
        return None
    import anthropic  # noqa: WPS433
    return anthropic.Anthropic(api_key=key, max_retries=3, timeout=600)


def claude_available() -> bool:
    return bool(get_secret("anthropic_api_key"))


def _transcript_block(sents: list[dict]) -> str:
    lines = []
    for s in sents:
        e = s.get("energy_n")
        tag = f" громк:{e:.1f}" if e is not None else ""
        lines.append(f"#{s['i']} [{fmt_time(s['start'])}–{fmt_time(s['end'])}, {s['end'] - s['start']:.1f}с{tag}] {s['text']}")
    return "\n".join(lines)


def _call_claude(sents: list[dict], target: int, max_clips: int, lang: str, title: str) -> list[dict]:
    client = _client()
    if client is None:
        raise AnalysisError("Не задан ключ Claude API")
    import anthropic  # noqa: WPS433
    lang_line = f"Заголовки, описания и хештеги пиши на {LANG_NAME.get(lang, 'том же языке, что и речь в видео')} языке."
    user = (f"Название видео: {title}\n"
            f"Длительность клипа: от {min_len(target)} до {target} секунд.\n"
            f"Найди до {max_clips} лучших моментов (меньше, если сильных моментов меньше).\n"
            f"{lang_line}\n\nРасшифровка:\n{_transcript_block(sents)}")
    params = dict(
        model=settings.get("ai", "model"),
        max_tokens=32000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": settings.get("ai", "effort") or "medium",
                       "format": {"type": "json_schema", "schema": SCHEMA}},
    )
    try:
        try:
            # серверный запасной вариант на случай отказа модели
            with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                                             **params) as stream:
                msg = stream.get_final_message()
        except (anthropic.BadRequestError, TypeError) as e:
            log.warning("Запрос с fallbacks не прошёл (%s) — повторяю без него", e)
            with client.messages.stream(**params) as stream:
                msg = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise AnalysisError("Неверный ключ Claude API — проверьте его в Настройках") from e
    except anthropic.PermissionDeniedError as e:
        raise AnalysisError("Ключ Claude API не имеет доступа к модели") from e
    except anthropic.RateLimitError as e:
        raise AnalysisError("Лимит запросов Claude API — повторите позже") from e
    except anthropic.APIConnectionError as e:
        raise AnalysisError("Нет связи с Claude API — проверьте интернет") from e
    except anthropic.APIStatusError as e:
        raise AnalysisError(f"Ошибка Claude API ({e.status_code}): {e.message}") from e
    if msg.stop_reason == "refusal":
        raise AnalysisError("Claude отказался анализировать это видео")
    texts = [b.text for b in msg.content if getattr(b, "type", "") == "text"]
    if not texts:
        raise AnalysisError("Claude вернул пустой ответ")
    try:
        data = json.loads(texts[-1])
    except json.JSONDecodeError as e:
        raise AnalysisError("Claude вернул ответ в неверном формате") from e
    log.info("Claude: найдено %d кандидатов, токены in=%s out=%s", len(data.get("clips", [])),
             msg.usage.input_tokens, msg.usage.output_tokens)
    return data.get("clips", [])


def min_len(target: int) -> int:
    """Минимальная длительность клипа: короткие обрывки скучные."""
    return max(10, int(round(target * 0.65)))


def _extend(sents: list[dict], a: int, b: int, target: float) -> tuple[int, int]:
    """Слишком короткий момент дополняем соседними фразами (сначала продолжение/реакция, потом подводка)."""
    need = min_len(int(target))

    def dur(x, y):
        return sents[y]["end"] - sents[x]["start"]

    while dur(a, b) < need:
        grew = False
        if b + 1 < len(sents) and sents[b + 1]["start"] - sents[b]["end"] < 2.5 and dur(a, b + 1) <= target + 0.6:
            b += 1
            grew = True
        if dur(a, b) >= need:
            break
        if a > 0 and sents[a]["start"] - sents[a - 1]["end"] < 2.5 and dur(a - 1, b) <= target + 0.6:
            a -= 1
            grew = True
        if not grew:
            break
    return a, b


def _fit(sents: list[dict], a: int, b: int, target: float) -> tuple[int, int] | None:
    """Подгоняет диапазон фраз под лимит длительности, сохраняя целые фразы."""
    n = len(sents)
    a, b = max(0, min(a, n - 1)), max(0, min(b, n - 1))
    if b < a:
        a, b = b, a
    while b > a and sents[b]["end"] - sents[a]["start"] > target + 0.6:
        b -= 1
    if sents[b]["end"] - sents[a]["start"] > target + 0.6:
        return None  # одна фраза длиннее лимита — пропускаем
    return a, b


def _overlap(x: tuple[float, float], y: tuple[float, float]) -> float:
    inter = max(0.0, min(x[1], y[1]) - max(x[0], y[0]))
    return inter / max(0.1, min(x[1] - x[0], y[1] - y[0]))


def _dedupe(ideas: list[ClipIdea], max_clips: int) -> list[ClipIdea]:
    chosen: list[ClipIdea] = []
    for idea in sorted(ideas, key=lambda c: c.score, reverse=True):
        if all(_overlap((idea.start, idea.end), (c.start, c.end)) < 0.25 for c in chosen):
            chosen.append(idea)
        if len(chosen) >= max_clips:
            break
    return sorted(chosen, key=lambda c: c.score, reverse=True)


def _clean_tags(tags: list[str]) -> list[str]:
    out = []
    for t in tags:
        t = re.sub(r"[^\w]", "", t.replace("#", "").strip(), flags=re.U)
        if t and t.lower() not in (x.lower() for x in out):
            out.append(t)
    return out[:8]


def analyze(transcript: dict, *, title: str, target: int, max_clips: int, min_score: int,
            energy: list[float] | None, use_ai: bool, video_duration: float, lang_override: str | None = None,
            progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> tuple[list[ClipIdea], str]:
    """Возвращает (список клипов, режим: 'claude' | 'heuristic')."""
    sents = build_sentences(transcript, energy)
    if not sents:
        raise AnalysisError("В видео не найдено речи — нечего анализировать. "
                            "Проверьте звук или выберите другой язык распознавания.")
    lang = lang_override or settings.get("ai", "content_language")
    if lang in ("", "auto"):
        lang = transcript.get("language", "ru")
    if progress:
        progress(0.1)
    mode = "heuristic"
    raw: list[dict] = []
    if use_ai and claude_available():
        raw = _call_claude(sents, target, max_clips * 2, lang, title)
        mode = "claude"
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    ideas: list[ClipIdea] = []
    if mode == "claude":
        for r in raw:
            fit = _fit(sents, int(r["first_sentence"]), int(r["last_sentence"]), target)
            if not fit:
                continue
            a, b = _extend(sents, *fit, target)
            start = max(0.0, sents[a]["start"] - 0.15)
            end = min(video_duration or 1e9, sents[b]["end"] + 0.35)
            ideas.append(ClipIdea(start, end, max(0, min(100, int(r["score"]))), r["title"].strip(),
                                  r["description"].strip(), _clean_tags(r["hashtags"]),
                                  [k.strip() for k in r["keywords"] if k.strip()][:8], r["reason"].strip(),
                                  r["category"] if r["category"] in CATEGORIES else "other", r["hook"].strip()))
    else:
        ideas = heuristic(sents, target, video_duration)
    if progress:
        progress(0.9)
    ideas = [i for i in ideas if i.score >= min_score] or ideas[: max(1, max_clips // 2)]
    return _dedupe(ideas, max_clips), mode


# ---------------- запасной режим без AI ----------------

HOOK_WORDS = {
    "ru": ["никогда", "представь", "секрет", "правда", "ужас", "шок", "серьёзно", "почему", "как", "самый", "лучший",
           "худший", "ошибка", "внимание", "запомни", "смешно", "история", "оказалось", "вдруг", "невероятно", "деньги"],
    "uk": ["ніколи", "уяви", "секрет", "правда", "жах", "шок", "серйозно", "чому", "як", "найкращий", "найгірший",
           "помилка", "увага", "запамʼятай", "смішно", "історія", "виявилося", "раптом", "неймовірно", "гроші"],
    "en": ["never", "imagine", "secret", "truth", "crazy", "shock", "seriously", "why", "how", "best", "worst",
           "mistake", "listen", "remember", "funny", "story", "turns", "suddenly", "incredible", "money"],
}
STOP = set("и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от "
           "меня еще нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж "
           "вам ведь там потом себя ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтоб без "
           "будто чего раз тоже себе под будет ж тогда кто этот того потому этого какой совсем ним здесь этом один "
           "почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при наконец два об другой хоть после "
           "над больше тот через эти нас про всего них какая много разве три эту моя впрочем хорошо свою этой перед "
           "иногда лучше чуть том нельзя такой им более всегда конечно всю между это і й та що не на з як в у до за "
           "так але це ти ми ви він вона вони the a an and or to of in on is are was it that this you i we they he "
           "she for with be not have do".split())


def heuristic(sents: list[dict], target: int, duration: float) -> list[ClipIdea]:
    hooks = {w for ws in HOOK_WORDS.values() for w in ws}
    words_all = [re.sub(r"[^\w]", "", w.lower()) for s in sents for w in s["text"].split()]
    freq = Counter(w for w in words_all if len(w) > 3 and w not in STOP)
    rate_all = sum(s["n_words"] for s in sents) / max(1.0, sum(s["end"] - s["start"] for s in sents))
    ideas = []
    for a in range(len(sents)):
        b = a
        while b + 1 < len(sents) and sents[b + 1]["end"] - sents[a]["start"] <= target and \
                sents[b + 1]["start"] - sents[b]["end"] < 2.5:
            b += 1
        span = sents[a:b + 1]
        dur = span[-1]["end"] - span[0]["start"]
        if dur < min_len(target):
            continue
        text = " ".join(s["text"] for s in span)
        toks = [re.sub(r"[^\w]", "", t.lower()) for t in text.split()]
        rate = sum(s["n_words"] for s in span) / max(1.0, dur)
        energy = max((s.get("energy_n", 0) for s in span), default=0)
        first = span[0]["text"]
        score = 35
        score += 20 * energy
        score += min(12, 4 * text.count("?")) + min(10, 4 * text.count("!"))
        score += min(15, 5 * sum(1 for t in toks if t in hooks))
        score += 8 if any(t in hooks for t in re.findall(r"\w+", first.lower())) else 0
        score += max(-8, min(8, (rate - rate_all) * 6))
        score += 5 if span[-1]["text"].endswith((".", "!", "?")) else -5
        kw = [w for w, _ in Counter(t for t in toks if len(t) > 4 and t not in STOP).most_common(4)]
        title = first if len(first) <= 70 else first[:67].rsplit(" ", 1)[0] + "…"
        tags = [w for w, _ in freq.most_common(40) if w in kw][:3] + ["fyp", "рекомендации", "shorts"]
        ideas.append(ClipIdea(max(0.0, span[0]["start"] - 0.15), min(duration or 1e9, span[-1]["end"] + 0.35),
                              int(max(0, min(95, score))), title, text[:150] + ("…" if len(text) > 150 else ""),
                              _clean_tags(tags), kw, "Локальная оценка: громкость, вопросы/восклицания, темп речи",
                              "other", first))
    return ideas
