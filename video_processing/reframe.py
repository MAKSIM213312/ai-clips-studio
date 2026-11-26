"""Умное кадрирование 16:9 → 9:16: следим за лицом, а если лиц нет — за движением (главный объект)."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from video_processing.ffmpeg import CancelledError

log = logging.getLogger(__name__)

_cascade = None


def _face_detector():
    global _cascade
    if _cascade is None:
        import cv2  # noqa: WPS433
        path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        _cascade = cv2.CascadeClassifier(str(path))
    return _cascade


def track_subject(src: str | Path, start: float, end: float, sample_every: float = 0.25,
                  cancel: threading.Event | None = None) -> dict:
    """Возвращает {"points": [(t, cx_norm)], "faces": доля кадров с лицом}.

    t — время от начала клипа, cx_norm — центр объекта по горизонтали (0..1).
    """
    import cv2  # noqa: WPS433
    import numpy as np  # noqa: WPS433

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return {"points": [], "faces": 0.0}
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    step = max(1, int(round(fps * sample_every)))
    det = _face_detector()
    raw: list[tuple[float, float | None, float]] = []
    prev_gray = None
    frame_i = 0
    face_hits = 0
    samples = 0
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            ok = cap.grab()
            if not ok:
                break
            t_abs = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if t_abs > end:
                break
            if frame_i % step:
                frame_i += 1
                continue
            frame_i += 1
            ok, frame = cap.retrieve()
            if not ok:
                continue
            h, w = frame.shape[:2]
            scale = 480.0 / w
            small = cv2.resize(frame, (480, int(h * scale)))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            gray = cv2.equalizeHist(gray)
            faces = det.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5,
                                         minSize=(int(small.shape[0] * 0.08),) * 2)
            samples += 1
            cx = None
            weight = 0.0
            if len(faces):
                face_hits += 1
                # самое крупное лицо — обычно это говорящий
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                cx = (x + fw / 2) / small.shape[1]
                weight = 1.0
            elif prev_gray is not None:
                diff = cv2.absdiff(gray, prev_gray)
                _, th = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)
                m = cv2.moments(th)
                if m["m00"] > 255 * small.shape[0] * small.shape[1] * 0.004:
                    cx = m["m10"] / m["m00"] / small.shape[1]
                    weight = 0.5
            prev_gray = gray
            raw.append((max(0.0, t_abs - start), cx, weight))
    finally:
        cap.release()

    # заполняем пропуски и сглаживаем: камера не дёргается за каждым движением
    pts: list[tuple[float, float]] = []
    last = 0.5
    for t, cx, _ in raw:
        if cx is not None:
            last = cx
        pts.append((t, last))
    if not pts:
        return {"points": [], "faces": 0.0}
    xs = np.array([p[1] for p in pts])
    k = max(1, int(1.0 / sample_every))  # окно ~1 секунда
    kernel = np.ones(k * 2 + 1) / (k * 2 + 1)
    padded = np.pad(xs, (k, k), mode="edge")
    smooth = np.convolve(padded, kernel, mode="valid")
    # «мёртвая зона»: двигаем кадр, только если объект ушёл заметно
    out: list[tuple[float, float]] = []
    cur = float(smooth[0])
    for (t, _), v in zip(pts, smooth):
        if abs(v - cur) > 0.06:
            cur = cur + (v - cur) * 0.6
        out.append((round(t, 2), round(cur, 4)))
    # прореживаем до ключевых точек
    keys = [out[0]]
    for p in out[1:]:
        if abs(p[1] - keys[-1][1]) > 0.01 or p[0] - keys[-1][0] > 4:
            keys.append(p)
    if keys[-1] != out[-1]:
        keys.append(out[-1])
    return {"points": keys[:120], "faces": face_hits / max(1, samples)}


def crop_x_expr(points: list[tuple[float, float]], src_w: int, crop_w: int, time_map=None) -> str:
    """Выражение FFmpeg для x-координаты окна кадрирования (плавная линейная интерполяция)."""
    max_x = max(0, src_w - crop_w)

    def x_of(cx: float) -> int:
        return int(max(0, min(max_x, cx * src_w - crop_w / 2)))

    if not points:
        return str(max_x // 2)
    if time_map:
        points = [(time_map(t), c) for t, c in points]
    pts = [(t, x_of(c)) for t, c in points]
    # схлопываем одинаковые соседние значения
    dedup = [pts[0]]
    for p in pts[1:]:
        if p[1] != dedup[-1][1] or p is pts[-1]:
            dedup.append(p)
    pts = dedup
    if len(pts) == 1:
        return str(pts[0][1])
    expr = str(pts[-1][1])
    for i in range(len(pts) - 2, -1, -1):
        t0, x0 = pts[i]
        t1, x1 = pts[i + 1]
        if t1 - t0 < 0.01:
            continue
        seg = f"{x0}+({x1 - x0})*(t-{t0:.2f})/{t1 - t0:.2f}" if x1 != x0 else f"{x0}"
        expr = f"if(lt(t,{t1:.2f}),{seg},{expr})"
    expr = f"if(lt(t,{pts[0][0]:.2f}),{pts[0][1]},{expr})"
    return expr
