"""Динамические субтитры в формате ASS (рендерит FFmpeg/libass).

* слова появляются группами по 2–4 слова, синхронно с речью;
* текущее слово подсвечивается цветом и «прыгает» (pop-анимация);
* ключевые слова выделены отдельным цветом;
* белый текст с чёрной обводкой.
"""
from __future__ import annotations

import re
from pathlib import Path

W, H = 1080, 1920


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower(), flags=re.U)


def group_words(words: list[dict], per_line: int, max_chars: int = 22, max_gap: float = 0.6) -> list[list[dict]]:
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        text_len = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
        if cur and (len(cur) >= per_line or text_len > max_chars or w["s"] - cur[-1]["e"] > max_gap
                    or cur[-1]["w"].endswith((".", "!", "?", "…"))):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def banner_window(banner: dict, duration: float) -> tuple[float, float]:
    """Когда показывать баннер: (начало, конец) в секундах клипа."""
    n = max(0.5, float(banner.get("seconds", 5)))
    mode = banner.get("show", "always")
    if mode == "start":
        return 0.0, min(duration, n)
    if mode == "end":
        return max(0.0, duration - n), duration
    return 0.0, duration


def build_ass(words: list[dict], out_path: str | Path, style: dict, keywords: list[str] | None = None,
              clip_duration: float | None = None, banner: dict | None = None,
              banner_y: float | None = None) -> Path:
    """words — слова с таймингом относительно начала клипа: [{w, s, e}]."""
    kw_norm = set()
    for k in keywords or []:
        for part in k.split():
            n = _norm(part)
            if len(n) >= 3:
                kw_norm.add(n)

    font = style.get("font", "Arial")
    size = int(style.get("font_size", 84))
    bold = -1 if style.get("bold", True) else 0
    outline = float(style.get("outline", 6))
    primary = _ass_color(style.get("primary_color", "#FFFFFF"))
    outline_c = _ass_color(style.get("outline_color", "#000000"))
    hl = _ass_color(style.get("highlight_color", "#FFD400"))
    kwc = _ass_color(style.get("keyword_color", "#39FF88"))
    upper = bool(style.get("uppercase", True))
    anim = style.get("animation", "pop")
    per_line = int(style.get("words_per_line", 3))
    pos_y = int(H * float(style.get("position", 0.68)))
    banner_style = ""
    if banner and banner.get("text", "").strip():
        box_alpha = int(round(255 * (1 - float(banner.get("box_opacity", 0.85)))))
        banner_style = (f"Style: Banner,{font},{int(banner.get('text_size', 58))},"
                        f"{_ass_color(banner.get('text_color', '#FFFFFF'))},&H00FFFFFF,"
                        f"{_ass_color(banner.get('box_color', '#7C5CFF'), box_alpha)},&H00000000,"
                        f"-1,0,0,0,100,100,0,0,3,18,0,5,60,60,0,1\n")

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{size},{primary},{primary},{outline_c},&H96000000,{bold},0,0,0,100,100,1,0,1,{outline},2,5,60,60,0,1
{banner_style}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if banner and banner.get("text", "").strip() and clip_duration:
        a, b = banner_window(banner, clip_duration)
        y = int(H * float(banner_y if banner_y is not None else banner.get("position", 0.12)))
        fade = "" if banner.get("show") == "always" else r"\fad(250,250)"
        text = _escape(banner["text"].strip())
        lines.append(f"Dialogue: 1,{_ts(a)},{_ts(b)},Banner,,0,0,0,,{{\\pos({W // 2},{y}){fade}}}{text}")
    groups = group_words(words, per_line) if words else []
    for gi, g in enumerate(groups):
        g_start = g[0]["s"]
        nxt = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else None
        g_end = g[-1]["e"] + 0.25
        if nxt is not None:
            g_end = min(g_end, nxt)
        if clip_duration:
            g_end = min(g_end, clip_duration)
        if g_end <= g_start:
            g_end = g_start + 0.2
        for wi, w in enumerate(g):
            ev_start = g_start if wi == 0 else w["s"]
            ev_end = g[wi + 1]["s"] if wi + 1 < len(g) else g_end
            if ev_end <= ev_start:
                continue
            parts = []
            for j, x in enumerate(g):
                t = _escape(x["w"].upper() if upper else x["w"])
                is_kw = _norm(x["w"]) in kw_norm
                if j == wi:
                    pop = r"\fscx100\fscy100\t(0,70,\fscx114\fscy114)\t(70,160,\fscx106\fscy106)" if anim == "pop" else ""
                    parts.append(f"{{\\c{kwc if is_kw else hl}{pop}}}{t}{{\\r}}")
                elif is_kw:
                    parts.append(f"{{\\c{kwc}}}{t}{{\\r}}")
                else:
                    parts.append(t)
            prefix = f"\\pos({W // 2},{pos_y})"
            if wi == 0:
                if anim == "pop":
                    prefix += r"\fscx82\fscy82\t(0,110,\fscx100\fscy100)"
                elif anim == "fade":
                    prefix += r"\fad(120,0)"
            lines.append(f"Dialogue: 0,{_ts(ev_start)},{_ts(ev_end)},Main,,0,0,0,,{{{prefix}}}" + " ".join(parts))
    out = Path(out_path)
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out
