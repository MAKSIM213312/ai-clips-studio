"""Разбиение расшифровки на законченные фразы — чтобы клип не обрывался на полуслове."""
from __future__ import annotations

END_PUNCT = (".", "!", "?", "…", "。", "！", "？")


def build_sentences(transcript: dict, energy: list[float] | None = None, energy_step: float = 0.5,
                    max_len: float = 14.0, gap_split: float = 0.9) -> list[dict]:
    words = [w for seg in transcript.get("segments", []) for w in seg.get("words", [])]
    sents: list[dict] = []
    cur: list[dict] = []

    def flush():
        if not cur:
            return
        s, e = cur[0]["s"], cur[-1]["e"]
        text = " ".join(w["w"] for w in cur).replace(" ,", ",").replace(" .", ".")
        item = {"i": len(sents), "start": s, "end": e, "text": text, "n_words": len(cur)}
        if energy:
            a, b = int(s / energy_step), max(int(s / energy_step) + 1, int(e / energy_step) + 1)
            chunk = energy[a:b] or [0.0]
            item["energy"] = sum(chunk) / len(chunk)
            item["peak"] = max(chunk)
        sents.append(item)
        cur.clear()

    for i, w in enumerate(words):
        if cur and (w["s"] - cur[-1]["e"] > gap_split or w["e"] - cur[0]["s"] > max_len):
            flush()
        cur.append(w)
        if w["w"].endswith(END_PUNCT):
            flush()
    flush()

    if energy and sents:
        # нормируем громкость относительно всего видео: 0 — тихо, 1 — самые громкие места
        vals = sorted(s.get("peak", 0) for s in sents)
        lo, hi = vals[len(vals) // 10], vals[-1] or 1
        for s in sents:
            s["energy_n"] = round(max(0.0, min(1.0, (s.get("peak", 0) - lo) / ((hi - lo) or 1))), 2)
    return sents


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"
